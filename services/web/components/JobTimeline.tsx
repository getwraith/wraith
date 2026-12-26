"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

export type TimelinePoint = {
  date: string;
  results?: number;
  selected?: number;
  results_new?: number;
  results_existing?: number;
  found: number;
  new: number;
  runs: number;
};

export type TimelineData = {
  job_id: number;
  days: number;
  points: TimelinePoint[];
  totals: {
    results?: number;
    selected?: number;
    results_new?: number;
    results_existing?: number;
    found: number;
    new: number;
    runs: number;
  };
};

const DAY_FORMAT = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", timeZone: "UTC" });

function dayLabel(date: string): string {
  const parsed = new Date(`${date}T12:00:00Z`);
  return Number.isNaN(parsed.getTime()) ? date : DAY_FORMAT.format(parsed);
}

function TimelineTooltip({ active, payload }: { active?: boolean; payload?: Array<{ payload?: any }> }) {
  if (!active || !payload?.length) return null;
  const point = payload[0]?.payload;
  if (!point) return null;
  return (
    <div className="timeline-recharts-tooltip">
      <div className="timeline-tooltip-date">{point.dateLabel}</div>
      <div className="timeline-tooltip-total"><strong>{point.results}</strong> results</div>
      <div className="timeline-tooltip-row"><span className="timeline-legend-dot new" /> New results: <strong>{point.resultsNew}</strong></div>
      <div className="timeline-tooltip-row"><span className="timeline-legend-dot existing" /> Existing results: <strong>{point.resultsExisting}</strong></div>
      <div className="timeline-tooltip-meta">{point.runs} {point.runs === 1 ? "run" : "runs"} · {point.found} found · {point.new} new items</div>
    </div>
  );
}

export function JobTimelineGraph({ data }: { data: TimelineData }) {
  const points = (data.points || []).map((point) => {
    const results = Number(point.results ?? point.selected ?? 0);
    const resultsNew = Number(point.results_new ?? 0);
    return {
      date: point.date,
      dateLabel: dayLabel(point.date),
      results,
      resultsNew,
      resultsExisting: Number(point.results_existing ?? Math.max(0, results - resultsNew)),
      found: Number(point.found || 0),
      new: Number(point.new || 0),
      runs: Number(point.runs || 0),
    };
  });
  const totalsResults = Number(data.totals.results ?? data.totals.selected ?? 0);
  const totalsNew = Number(data.totals.results_new ?? 0);
  const totalsExisting = Number(data.totals.results_existing ?? Math.max(0, totalsResults - totalsNew));
  const tickEvery = Math.max(1, Math.ceil(points.length / 7));
  const xTicks = points
    .filter((_, index) => index === 0 || index === points.length - 1 || index % tickEvery === 0)
    .map((point) => point.date);

  return (
    <section className="panel graph-panel" aria-label="Job results timeline">
      <div className="graph-head">
        <div>
          <h2>Results timeline</h2>
          <p className="hint">Selected results per day across the last {data.days} days, stacked by new and existing results.</p>
        </div>
        <div className="graph-actions">
          <div className="timeline-stats">
            <span><strong>{data.totals.runs}</strong> runs</span>
            <span><strong>{totalsResults}</strong> results</span>
            <span><strong>{totalsNew}</strong> new results</span>
            <span><strong>{totalsExisting}</strong> existing results</span>
          </div>
          <div className="timeline-legend" aria-label="Chart legend">
            <span><i className="timeline-legend-dot new" /> New results</span>
            <span><i className="timeline-legend-dot existing" /> Existing results</span>
          </div>
        </div>
      </div>
      <div className="timeline-recharts-wrap" aria-describedby="timeline-data-summary">
        <ResponsiveContainer width="100%" height={240}>
          <BarChart data={points} margin={{ top: 8, right: 28, left: -12, bottom: 4 }} barCategoryGap="18%">
            <CartesianGrid vertical={false} stroke="#20353b" strokeDasharray="3 5" />
            <XAxis
              dataKey="date"
              ticks={xTicks}
              tickFormatter={dayLabel}
              interval="preserveStartEnd"
              minTickGap={20}
              tickMargin={10}
              tickLine={false}
              axisLine={{ stroke: "#2c474e" }}
              tick={{ fill: "#8fa9a7", fontSize: 11, fontFamily: "var(--mono)" }}
            />
            <YAxis
              allowDecimals={false}
              width={42}
              tickMargin={8}
              tickLine={false}
              axisLine={false}
              tick={{ fill: "#8fa9a7", fontSize: 11, fontFamily: "var(--mono)" }}
              label={{ value: "Results", angle: -90, position: "insideLeft", offset: 14, fill: "#8fa9a7", fontSize: 11 }}
            />
            <Tooltip
              content={<TimelineTooltip />}
              cursor={{ fill: "rgba(62, 217, 198, 0.08)" }}
              wrapperStyle={{ outline: "none", zIndex: 5 }}
            />
            <Bar
              dataKey="resultsNew"
              name="New results"
              stackId="results"
              fill="var(--brand-teal)"
              maxBarSize={24}
              isAnimationActive={false}
            />
            <Bar
              dataKey="resultsExisting"
              name="Existing results"
              stackId="results"
              fill="var(--accent)"
              maxBarSize={24}
              isAnimationActive={false}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>
      {data.totals.runs === 0 && (
        <p className="hint" style={{ marginTop: ".35rem" }}>
          No runs recorded in this window yet. Run the job to start filling the timeline.
        </p>
      )}
      <div className="sr-only" id="timeline-data-summary">
      <table>
        <caption>Results per day across the last {data.days} days</caption>
        <thead><tr><th>Date</th><th>Runs</th><th>Results</th><th>New results</th><th>Existing results</th><th>Found</th></tr></thead>
        <tbody>
          {points.filter((point) => point.runs > 0 || point.results > 0).map((point) => (
            <tr key={point.date}>
              <td>{point.date}</td><td>{point.runs}</td><td>{point.results}</td><td>{point.resultsNew}</td><td>{point.resultsExisting}</td><td>{point.found}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </section>
  );
}
