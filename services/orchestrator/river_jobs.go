package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/riverqueue/river"
)

type RunArgs struct {
	SourceID          int64  `json:"source_id,omitempty"`
	JobID             int64  `json:"job_id,omitempty"`
	IdempotencyKey    string `json:"idempotency_key,omitempty"`
	ReprocessExisting bool   `json:"reprocess_existing,omitempty"`
	ProxySession      string `json:"proxy_session,omitempty"`
}

func (RunArgs) Kind() string { return "run" }

type DeliveryArgs struct {
	Event map[string]any `json:"event"`
}

func (DeliveryArgs) Kind() string { return "delivery" }

type RelayArgs struct{}

func (RelayArgs) Kind() string { return "relay.outbox" }

type ScanArgs struct{}

func (ScanArgs) Kind() string { return "scan.due" }

type BatchReleaseArgs struct{}

func (BatchReleaseArgs) Kind() string { return "delivery.batches.release" }

type SecretReminderArgs struct{}

func (SecretReminderArgs) Kind() string { return "channels.secret.reminders" }

type APIClient struct {
	BaseURL string
	Token   string
}

func (a *APIClient) post(ctx context.Context, path string, payload any) (map[string]any, int, error) {
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, 0, err
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, a.BaseURL+path, bytes.NewReader(body))
	if err != nil {
		return nil, 0, err
	}
	request.Header.Set("Content-Type", "application/json")
	if a.Token != "" {
		request.Header.Set("X-Internal-Token", a.Token)
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		return nil, 0, err
	}
	defer response.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(response.Body, 2<<20))
	data := map[string]any{}
	_ = json.Unmarshal(raw, &data)
	if response.StatusCode >= 300 {
		return data, response.StatusCode, fmt.Errorf("api %s returned %d: %s", path, response.StatusCode, string(raw[:min(len(raw), 500)]))
	}
	return data, response.StatusCode, nil
}

type RunWorker struct {
	river.WorkerDefaults[RunArgs]
	API             *APIClient
	TimeoutDuration time.Duration
}

// Timeout lets slower paced sources finish without being cut off by a short
// default worker timeout. Configure with WRAITH_RUN_TIMEOUT_SECONDS.
func (w *RunWorker) Timeout(_ *river.Job[RunArgs]) time.Duration {
	if w.TimeoutDuration <= 0 {
		return -1
	}
	return w.TimeoutDuration
}

func (w *RunWorker) Work(ctx context.Context, job *river.Job[RunArgs]) error {
	var path string
	if job.Args.JobID > 0 {
		path = "/internal/runs/jobs/" + strconv.FormatInt(job.Args.JobID, 10)
	} else if job.Args.SourceID > 0 {
		path = "/internal/runs/sources/" + strconv.FormatInt(job.Args.SourceID, 10)
	} else {
		return fmt.Errorf("run job has no source_id or job_id")
	}
	payload := map[string]any{
		"idempotency_key":    job.Args.IdempotencyKey,
		"reprocess_existing": job.Args.ReprocessExisting,
	}
	if job.Args.ProxySession != "" {
		payload["proxy_session"] = job.Args.ProxySession
	}
	_, _, err := w.API.post(ctx, path, payload)
	if err != nil {
		return err
	}
	return nil
}

type DeliveryWorker struct {
	river.WorkerDefaults[DeliveryArgs]
	API *APIClient
}

func (w *DeliveryWorker) Work(ctx context.Context, job *river.Job[DeliveryArgs]) error {
	data, _, err := w.API.post(ctx, "/internal/deliveries", job.Args.Event)
	if err != nil {
		return err
	}
	// Digest windows and per-channel rate limits defer the attempt without
	// recording a failed delivery: snooze the River job until the retry time.
	if raw, exists := data["retry_after_seconds"]; exists {
		if seconds := number(raw); seconds > 0 {
			return river.JobSnooze(time.Duration(seconds) * time.Second)
		}
	}
	if ok, exists := data["ok"].(bool); exists && !ok {
		return fmt.Errorf("delivery failed: %v", data["error"])
	}
	return nil
}

type BatchReleaseWorker struct {
	river.WorkerDefaults[BatchReleaseArgs]
	API *APIClient
}

func (w *BatchReleaseWorker) Work(ctx context.Context, _ *river.Job[BatchReleaseArgs]) error {
	_, _, err := w.API.post(ctx, "/internal/deliveries/batches/release", map[string]any{})
	return err
}

type SecretReminderWorker struct {
	river.WorkerDefaults[SecretReminderArgs]
	API *APIClient
}

func (w *SecretReminderWorker) Work(ctx context.Context, _ *river.Job[SecretReminderArgs]) error {
	_, _, err := w.API.post(ctx, "/internal/channels/secret-reminders", map[string]any{})
	return err
}

type RelayWorker struct {
	river.WorkerDefaults[RelayArgs]
	Pool *pgxpool.Pool
}

func (w *RelayWorker) Work(ctx context.Context, _ *river.Job[RelayArgs]) error {
	tx, err := w.Pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
		SELECT id, topic, payload
		FROM outbox_events
		WHERE published_at IS NULL
		ORDER BY id
		LIMIT 50
		FOR UPDATE SKIP LOCKED
	`)
	if err != nil {
		return err
	}
	defer rows.Close()
	type event struct {
		ID      int64
		Topic   string
		Payload map[string]any
	}
	var events []event
	for rows.Next() {
		var item event
		var raw []byte
		if err := rows.Scan(&item.ID, &item.Topic, &raw); err != nil {
			return err
		}
		if err := json.Unmarshal(raw, &item.Payload); err != nil {
			return err
		}
		events = append(events, item)
	}
	if err := rows.Err(); err != nil {
		return err
	}
	rows.Close()
	client := river.ClientFromContext[pgx.Tx](ctx)
	if client == nil {
		return fmt.Errorf("river client not available in context")
	}
	for _, item := range events {
		var args river.JobArgs
		queue := "runs"
		maxAttempts := 3
		switch item.Topic {
		case "run.source":
			args = RunArgs{
				SourceID:       int64(number(item.Payload["source_id"])),
				IdempotencyKey: stringValue(item.Payload["idempotency_key"]),
			}
		case "run.job":
			reprocess, _ := item.Payload["reprocess_existing"].(bool)
			args = RunArgs{
				JobID:             int64(number(item.Payload["job_id"])),
				IdempotencyKey:    stringValue(item.Payload["idempotency_key"]),
				ReprocessExisting: reprocess,
				ProxySession:      stringValue(item.Payload["proxy_session"]),
			}
		case "delivery":
			eventPayload := map[string]any{}
			if nested, ok := item.Payload["payload"].(map[string]any); ok {
				eventPayload = nested
			}
			eventPayload["channel_id"] = number(item.Payload["channel_id"])
			eventPayload["job_id"] = number(item.Payload["job_id"])
			eventPayload["run_id"] = number(item.Payload["run_id"])
			if key, ok := item.Payload["delivery_key"]; ok {
				eventPayload["delivery_key"] = key
			}
			args = DeliveryArgs{Event: eventPayload}
			queue = "delivery"
			maxAttempts = 8
		default:
			return fmt.Errorf("unknown outbox topic %q", item.Topic)
		}
		_, err := client.InsertTx(ctx, tx, args, &river.InsertOpts{Queue: queue, MaxAttempts: maxAttempts})
		if err != nil {
			return fmt.Errorf("enqueue event %d: %w", item.ID, err)
		}
		if _, err := tx.Exec(ctx, `UPDATE outbox_events SET published_at = now(), attempts = attempts + 1 WHERE id = $1`, item.ID); err != nil {
			return err
		}
	}
	return tx.Commit(ctx)
}

type ScanWorker struct {
	river.WorkerDefaults[ScanArgs]
	Pool *pgxpool.Pool
}

func (w *ScanWorker) Work(ctx context.Context, _ *river.Job[ScanArgs]) error {
	// Move next_run_at before inserting so overlapping scans do not double-trigger.
	rows, err := w.Pool.Query(ctx, `
		UPDATE sources
		SET next_run_at = now() + make_interval(mins => GREATEST(interval_minutes, 1))
		WHERE enabled AND interval_minutes > 0
		  AND (next_run_at IS NULL OR next_run_at <= now())
		RETURNING id
	`)
	if err != nil {
		return err
	}
	var sourceIDs []int64
	for rows.Next() {
		var id int64
		if err := rows.Scan(&id); err != nil {
			rows.Close()
			return err
		}
		sourceIDs = append(sourceIDs, id)
	}
	rows.Close()
	rows, err = w.Pool.Query(ctx, `
		UPDATE jobs
		SET next_run_at = now() + make_interval(mins => GREATEST(interval_minutes, 1))
		WHERE enabled AND interval_minutes > 0
		  AND (next_run_at IS NULL OR next_run_at <= now())
		RETURNING id
	`)
	if err != nil {
		return err
	}
	var jobIDs []int64
	for rows.Next() {
		var id int64
		if err := rows.Scan(&id); err != nil {
			rows.Close()
			return err
		}
		jobIDs = append(jobIDs, id)
	}
	rows.Close()
	for _, id := range sourceIDs {
		_, err := w.Pool.Exec(ctx, `
			INSERT INTO outbox_events (topic, payload)
			VALUES ('run.source', jsonb_build_object('source_id', $1, 'idempotency_key', 'scan:source:' || $1 || ':' || floor(extract(epoch from now()))))
		`, id)
		if err != nil {
			return err
		}
	}
	for _, id := range jobIDs {
		_, err := w.Pool.Exec(ctx, `
			INSERT INTO outbox_events (topic, payload)
			VALUES ('run.job', jsonb_build_object('job_id', $1, 'idempotency_key', 'scan:job:' || $1 || ':' || floor(extract(epoch from now()))))
		`, id)
		if err != nil {
			return err
		}
	}
	return nil
}

func number(value any) float64 {
	switch typed := value.(type) {
	case float64:
		return typed
	case int:
		return float64(typed)
	case int64:
		return float64(typed)
	case json.Number:
		parsed, _ := typed.Float64()
		return parsed
	default:
		return 0
	}
}

func stringValue(value any) string {
	if value == nil {
		return ""
	}
	return fmt.Sprint(value)
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}

var _ = time.Second
