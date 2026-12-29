// Wraith orchestrator: durable scheduling, run triggers and delivery jobs on
// River/PostgreSQL. Target-site network access stays in the Python worker.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/riverqueue/river"
	"github.com/riverqueue/river/riverdriver/riverpgxv5"
	"github.com/riverqueue/river/rivermigrate"
)

type Settings struct {
	DatabaseURL       string
	APIURL            string
	InternalToken     string
	HTTPPort          string
	ScanSeconds       int
	RelaySeconds      int
	RunTimeoutSeconds int
}

func env(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func envInt(key string, fallback int) int {
	value, err := strconv.Atoi(os.Getenv(key))
	if err != nil {
		return fallback
	}
	return value
}

func loadSettings() Settings {
	return Settings{
		DatabaseURL:       env("WRAITH_DATABASE_URL", "postgres://wraith:wraith@postgres:5432/wraith?sslmode=disable"),
		APIURL:            env("WRAITH_API_INTERNAL_URL", "http://api:8000"),
		InternalToken:     env("WRAITH_INTERNAL_TOKEN", ""),
		HTTPPort:          env("WRAITH_ORCHESTRATOR_PORT", "8080"),
		ScanSeconds:       envInt("WRAITH_SCAN_SECONDS", 15),
		RelaySeconds:      envInt("WRAITH_RELAY_SECONDS", 2),
		RunTimeoutSeconds: envInt("WRAITH_RUN_TIMEOUT_SECONDS", 1800),
	}
}

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	slog.SetDefault(logger)
	settings := loadSettings()
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	pool, err := pgxpool.New(ctx, settings.DatabaseURL)
	if err != nil {
		slog.Error("connect database", "error", err)
		os.Exit(1)
	}
	defer pool.Close()
	if err := pool.Ping(ctx); err != nil {
		slog.Error("ping database", "error", err)
		os.Exit(1)
	}

	migrator, err := rivermigrate.New(riverpgxv5.New(pool), nil)
	if err != nil {
		slog.Error("river migrator", "error", err)
		os.Exit(1)
	}
	if _, err := migrator.Migrate(ctx, rivermigrate.DirectionUp, nil); err != nil {
		slog.Error("river migrate", "error", err)
		os.Exit(1)
	}

	workers := river.NewWorkers()
	api := &APIClient{BaseURL: settings.APIURL, Token: settings.InternalToken}
	river.AddWorker(workers, &RunWorker{
		API:             api,
		TimeoutDuration: time.Duration(settings.RunTimeoutSeconds) * time.Second,
	})
	river.AddWorker(workers, &DeliveryWorker{API: api})
	river.AddWorker(workers, &RelayWorker{Pool: pool})
	river.AddWorker(workers, &ScanWorker{Pool: pool})
	river.AddWorker(workers, &BatchReleaseWorker{API: api})
	river.AddWorker(workers, &SecretReminderWorker{API: api})

	client, err := river.NewClient(riverpgxv5.New(pool), &river.Config{
		Logger: logger,
		Queues: map[string]river.QueueConfig{
			"runs":        {MaxWorkers: 4},
			"delivery":    {MaxWorkers: 8},
			"maintenance": {MaxWorkers: 1},
		},
		Workers: workers,
		PeriodicJobs: []*river.PeriodicJob{
			river.NewPeriodicJob(
				river.PeriodicInterval(time.Duration(settings.RelaySeconds)*time.Second),
				func() (river.JobArgs, *river.InsertOpts) {
					return RelayArgs{}, &river.InsertOpts{Queue: "maintenance", MaxAttempts: 3}
				},
				&river.PeriodicJobOpts{ID: "outbox-relay", RunOnStart: true},
			),
			river.NewPeriodicJob(
				river.PeriodicInterval(time.Duration(settings.ScanSeconds)*time.Second),
				func() (river.JobArgs, *river.InsertOpts) {
					return ScanArgs{}, &river.InsertOpts{Queue: "maintenance", MaxAttempts: 3}
				},
				&river.PeriodicJobOpts{ID: "schedule-scan", RunOnStart: true},
			),
			river.NewPeriodicJob(
				river.PeriodicInterval(30*time.Second),
				func() (river.JobArgs, *river.InsertOpts) {
					return BatchReleaseArgs{}, &river.InsertOpts{Queue: "delivery", MaxAttempts: 3}
				},
				&river.PeriodicJobOpts{ID: "delivery-batch-release", RunOnStart: true},
			),
			river.NewPeriodicJob(
				river.PeriodicInterval(time.Hour),
				func() (river.JobArgs, *river.InsertOpts) {
					return SecretReminderArgs{}, &river.InsertOpts{Queue: "maintenance", MaxAttempts: 3}
				},
				&river.PeriodicJobOpts{ID: "channel-secret-reminders", RunOnStart: true},
			),
		},
	})
	if err != nil {
		slog.Error("river client", "error", err)
		os.Exit(1)
	}
	if err := client.Start(ctx); err != nil {
		slog.Error("river start", "error", err)
		os.Exit(1)
	}
	slog.Info("wraith orchestrator ready", "api", settings.APIURL)

	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true,"service":"wraith-orchestrator"}`))
	})
	mux.HandleFunc("/queue/health", func(w http.ResponseWriter, r *http.Request) {
		counts, err := queueCounts(r.Context(), pool)
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(counts)
	})
	server := &http.Server{Addr: ":" + settings.HTTPPort, Handler: mux}
	go func() {
		if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			slog.Error("http server", "error", err)
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	_ = server.Shutdown(shutdownCtx)
	if err := client.Stop(shutdownCtx); err != nil {
		slog.Error("river stop", "error", err)
	}
}

func queueCounts(ctx context.Context, pool *pgxpool.Pool) (map[string]int, error) {
	rows, err := pool.Query(ctx, `SELECT state, COUNT(*) FROM river_job GROUP BY state`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	counts := map[string]int{}
	for rows.Next() {
		var state string
		var count int
		if err := rows.Scan(&state, &count); err != nil {
			return nil, err
		}
		counts[state] = count
	}
	return counts, rows.Err()
}

func (s Settings) String() string {
	return fmt.Sprintf("api=%s db=%s", s.APIURL, s.DatabaseURL)
}
