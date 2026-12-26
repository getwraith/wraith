"use client";

import { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  ChevronUp,
  Download,
  Search,
} from "lucide-react";
import { formatDateTime } from "@/lib/format";

export type ResultItem = {
  id: number;
  title: string;
  url: string;
  content?: string;
  source_id?: number | null;
  source_name?: string;
  run_id?: number | null;
  published?: string | null;
  fields?: Record<string, unknown>;
  fetched_at?: string | null;
};

export type ResultField = { key: string; count: number };
export type ResultSource = { id: number; name: string; count: number };

type Column = {
  key: string;
  label: string;
  kind: "text" | "date" | "field";
};

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function valueForColumn(item: ResultItem, column: Column): string {
  if (column.kind === "field") return displayValue(item.fields?.[column.key]);
  return displayValue(item[column.key as keyof ResultItem]);
}

function compareValues(a: string, b: string, column: Column): number {
  if (!a && !b) return 0;
  if (!a) return 1;
  if (!b) return -1;
  if (column.kind === "field") {
    const na = Number(a.replace(",", "."));
    const nb = Number(b.replace(",", "."));
    if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  }
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
}

export function ResultsTable({
  items,
  fields = [],
  sources = [],
  jobId,
}: {
  items: ResultItem[];
  fields?: ResultField[];
  sources?: ResultSource[];
  jobId?: number;
}) {
  const [search, setSearch] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [sortKey, setSortKey] = useState("fetched_at");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [expanded, setExpanded] = useState<number | null>(null);

  const fieldKeys = useMemo(() => {
    if (fields.length) return fields.map((field) => field.key);
    const keys = new Set<string>();
    for (const item of items) {
      for (const key of Object.keys(item.fields || {})) keys.add(key);
    }
    return Array.from(keys).sort();
  }, [fields, items]);

  const columns = useMemo<Column[]>(
    () => [
      { key: "title", label: "Title", kind: "text" },
      { key: "source_name", label: "Source", kind: "text" },
      ...fieldKeys.map((key) => ({ key, label: key, kind: "field" as const })),
      { key: "published", label: "Published", kind: "date" },
      { key: "fetched_at", label: "Fetched", kind: "date" },
    ],
    [fieldKeys]
  );

  const sourceOptions = useMemo(() => {
    if (sources.length) return sources;
    const counts = new Map<number, ResultSource>();
    for (const item of items) {
      const id = item.source_id;
      if (id === null || id === undefined) continue;
      const entry = counts.get(id) || { id, name: item.source_name || `Source ${id}`, count: 0 };
      entry.count += 1;
      counts.set(id, entry);
    }
    return Array.from(counts.values()).sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  }, [items, sources]);

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const result = items.filter((item) => {
      if (sourceId && String(item.source_id) !== sourceId) return false;
      if (!needle) return true;
      const haystack = [
        item.title,
        item.url,
        item.content,
        item.source_name,
        item.published,
        item.fetched_at,
        item.fields ? JSON.stringify(item.fields) : "",
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
    const column = columns.find((entry) => entry.key === sortKey) || columns[0];
    const sorted = [...result].sort((a, b) => {
      const order = compareValues(valueForColumn(a, column), valueForColumn(b, column), column);
      return sortDir === "asc" ? order : -order;
    });
    return sorted;
  }, [columns, items, search, sortDir, sortKey, sourceId]);

  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pageRows = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  useEffect(() => {
    if (page > pageCount) setPage(pageCount);
  }, [page, pageCount]);

  const exportHref = (format: "csv" | "json") => {
    const params = new URLSearchParams({ format, limit: "5000" });
    if (jobId) params.set("job_id", String(jobId));
    if (search.trim()) params.set("q", search.trim());
    if (sourceId) params.set("source_id", sourceId);
    return `/api/v1/items/export?${params.toString()}`;
  };

  const toggleSort = (key: string) => {
    if (sortKey === key) {
      setSortDir((direction) => (direction === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(key === "fetched_at" || key === "published" ? "desc" : "asc");
    }
    setPage(1);
  };

  const clearFilters = () => {
    setSearch("");
    setSourceId("");
    setPage(1);
  };

  return (
    <div className="results-table-wrap">
      <div className="results-toolbar">
        <label className="search-field results-search">
          <Search size={14} strokeWidth={2} aria-hidden="true" />
          <input
            value={search}
            onChange={(event) => { setSearch(event.target.value); setPage(1); }}
            placeholder="Search results, fields or URLs…"
            aria-label="Search job results"
          />
        </label>
        <select
          className="results-source-filter"
          value={sourceId}
          onChange={(event) => { setSourceId(event.target.value); setPage(1); }}
          aria-label="Filter results by source"
        >
          <option value="">All sources ({items.length})</option>
          {sourceOptions.map((source) => (
            <option key={source.id} value={source.id}>{source.name} ({source.count})</option>
          ))}
        </select>
        <label className="results-page-size">
          <span className="small muted">Rows</span>
          <select value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(1); }} aria-label="Rows per page">
            {[10, 25, 50, 100].map((size) => <option key={size} value={size}>{size}</option>)}
          </select>
        </label>
        <div className="row results-export">
          <a className="btn btn-small" href={exportHref("csv")}><Download size={13} strokeWidth={2} aria-hidden="true" />CSV</a>
          <a className="btn btn-small" href={exportHref("json")}><Download size={13} strokeWidth={2} aria-hidden="true" />JSON</a>
        </div>
      </div>
      <div className="results-count small muted">
        Showing {filtered.length ? (currentPage - 1) * pageSize + 1 : 0}–{Math.min(currentPage * pageSize, filtered.length)} of {filtered.length} matching results
        {filtered.length !== items.length ? ` (${items.length} total)` : ""}
        {(search || sourceId) && <button className="link-button results-clear" onClick={clearFilters}>Clear filters</button>}
      </div>
      <div className="results-scroll">
        <table className="table results-table responsive-table">
          <thead>
            <tr>
              <th aria-label="Expand row" />
              {columns.map((column) => (
                <th key={column.key} aria-sort={sortKey === column.key ? (sortDir === "asc" ? "ascending" : "descending") : "none"}>
                  <button className="sort-button" onClick={() => toggleSort(column.key)} title={`Sort by ${column.label}`}>
                    <span>{column.label}</span>
                    {sortKey === column.key
                      ? (sortDir === "asc" ? <ArrowUp size={12} aria-hidden="true" /> : <ArrowDown size={12} aria-hidden="true" />)
                      : <ArrowUpDown size={12} aria-hidden="true" />}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={columns.length + 1}>
                  <div className="results-empty">
                    <p>No results match this view.</p>
                    <button className="btn btn-small" onClick={clearFilters}>Clear filters</button>
                  </div>
                </td>
              </tr>
            ) : pageRows.map((item) => {
              const isOpen = expanded === item.id;
              const fieldEntries = Object.entries(item.fields || {});
              return (
                <FragmentRow
                  key={item.id}
                  item={item}
                  columns={columns}
                  isOpen={isOpen}
                  onToggle={() => setExpanded(isOpen ? null : item.id)}
                  fieldEntries={fieldEntries}
                />
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="results-pagination">
        <span className="small muted">Page {currentPage} of {pageCount}</span>
        <div className="row">
          <button className="btn btn-small" onClick={() => setPage((value) => Math.max(1, value - 1))} disabled={currentPage <= 1}>Previous</button>
          <button className="btn btn-small" onClick={() => setPage((value) => Math.min(pageCount, value + 1))} disabled={currentPage >= pageCount}>Next</button>
        </div>
      </div>
    </div>
  );
}

function FragmentRow({
  item,
  columns,
  isOpen,
  onToggle,
  fieldEntries,
}: {
  item: ResultItem;
  columns: Column[];
  isOpen: boolean;
  onToggle: () => void;
  fieldEntries: Array<[string, unknown]>;
}) {
  return (
    <>
      <tr className={isOpen ? "result-row-open" : ""}>
        <td className="result-expand-cell" data-label="Details">
          <button className="icon-button" type="button" onClick={onToggle} aria-expanded={isOpen} aria-label={isOpen ? "Hide result details" : "Show result details"}>
            {isOpen ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
          </button>
        </td>
        {columns.map((column) => {
          const raw = valueForColumn(item, column);
          if (column.key === "title") {
            return (
              <td key={column.key} className="result-title-cell" data-label={column.label}>
                <a href={item.url} target="_blank" rel="noreferrer">{item.title || item.url}</a>
                {item.content && <div className="small muted item-excerpt">{item.content.slice(0, 180)}</div>}
              </td>
            );
          }
          if (column.key === "fetched_at") {
            return <td key={column.key} className="small muted result-nowrap" data-label={column.label}>{formatDateTime(item.fetched_at)}</td>;
          }
          if (column.key === "published") {
            return <td key={column.key} className="small result-nowrap" data-label={column.label}>{raw || "—"}</td>;
          }
          return <td key={column.key} className={column.kind === "field" ? "small result-field-cell" : "small"} data-label={column.label} title={raw}>{raw || <span className="muted">—</span>}</td>;
        })}
      </tr>
      {isOpen && (
        <tr className="result-expanded-row">
          <td colSpan={columns.length + 1}>
            <div className="result-expanded">
              <div className="result-expanded-meta">
                <strong>Result detail</strong>
                <div className="row">
                  <a href={item.url} target="_blank" rel="noreferrer" className="small mono">{item.url}</a>
                  {item.run_id && <span className="badge">run #{item.run_id}</span>}
                  {item.source_name && <span className="badge">{item.source_name}</span>}
                </div>
              </div>
              {item.content && (
                <div>
                  <div className="small muted" style={{ marginBottom: ".25rem" }}>Content</div>
                  <div className="result-content">{item.content}</div>
                </div>
              )}
              {fieldEntries.length > 0 && (
                <div>
                  <div className="small muted" style={{ marginBottom: ".25rem" }}>Fields</div>
                  <div className="data-fields">
                    {fieldEntries.map(([key, value]) => (
                      <span className="field-chip" key={key}>
                        <span className="field-key">{key}</span>
                        <span className="field-value">{displayValue(value)}</span>
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
