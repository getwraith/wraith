"use client";

import { intervalLabel, SCHEDULE_PRESETS } from "@/lib/format";

export function ScheduleField({
  value,
  onChange,
  name = "interval_minutes",
  label = "Schedule",
}: {
  value: number;
  onChange: (minutes: number) => void;
  name?: string;
  label?: string;
}) {
  const preset = SCHEDULE_PRESETS.some((item) => item.minutes === value) ? String(value) : "custom";
  return (
    <div className="schedule-field">
      <label>
        {label}
        <select
          name={`${name}_preset`}
          value={preset}
          onChange={(event) => {
            if (event.target.value === "custom") {
              onChange(value > 0 ? value : 30);
            } else {
              onChange(Number(event.target.value));
            }
          }}
        >
          {SCHEDULE_PRESETS.map((item) => (
            <option key={item.value} value={item.value}>{item.label}</option>
          ))}
          <option value="custom">Custom interval…</option>
        </select>
        <span className="field-hint">Current schedule: {intervalLabel(value)}.</span>
      </label>
      {preset === "custom" && (
        <label>
          Interval in minutes
          <input
            name={name}
            type="number"
            min="1"
            max="10080"
            value={value}
            onChange={(event) => onChange(Math.max(0, Number(event.target.value)))}
          />
          <span className="field-hint">1–10,080 minutes (up to 7 days).</span>
        </label>
      )}
    </div>
  );
}
