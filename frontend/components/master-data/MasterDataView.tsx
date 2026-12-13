"use client";

import {
  ChevronDown,
  Clock,
  CloudUpload,
  Database,
  FileSpreadsheet,
  LoaderCircle,
  RefreshCw,
  Search,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Card, EmptyState, inputCls, Label, Modal, PageHeader } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { cx, daysAgoLabel, formatValue, snakeCase } from "@/lib/format";
import { useDebouncedCallback } from "@/lib/hooks";
import type { Dataset, DatasetPreview, LookupTest } from "@/lib/types";

type Target = { mode: "replace" | "upsert"; dataset: Dataset | null };

export function MasterDataView({ queueId }: { queueId: string }) {
  const toast = useToast();
  const [datasets, setDatasets] = useState<Dataset[] | null>(null);
  const [preview, setPreview] = useState<DatasetPreview | null>(null);
  const [target, setTarget] = useState<Target>({ mode: "replace", dataset: null });
  const [parsing, setParsing] = useState(false);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(
    () => api.datasets(queueId).then(setDatasets).catch((e) => toast("error", "Could not load datasets", e.message)),
    [queueId, toast],
  );
  useEffect(() => {
    load();
  }, [load]);

  const pick = (t: Target) => {
    setTarget(t);
    input.current?.click();
  };

  const parse = async (file?: File, t: Target = target) => {
    if (!file) return;
    if (!/\.(csv|xlsx|xlsm|txt)$/i.test(file.name)) {
      return toast("error", "Unsupported file", "Upload a .csv or .xlsx spreadsheet.");
    }
    setParsing(true);
    try {
      const p = await api.previewDataset(queueId, file);
      setTarget(t);
      setPreview(p);
    } catch (e) {
      toast("error", "Could not parse spreadsheet", (e as Error).message);
    } finally {
      setParsing(false);
    }
  };

  return (
    <div>
      <PageHeader
        maxWidth="max-w-[1260px]"
        icon={<Database className="size-4" />}
        title="Master Data Hub"
        subtitle="Reference tables stored in local PostgreSQL for instant exact and fuzzy matching. Never sent to external services."
      />

      <div className="mx-auto max-w-[1260px] space-y-5 px-6 py-5 pb-12 lg:px-7">
      {/* Recessed Upload Drop Well */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          parse(e.dataTransfer.files[0], { mode: "replace", dataset: null });
        }}
        onClick={() => pick({ mode: "replace", dataset: null })}
        className={cx(
          "flex cursor-pointer flex-wrap items-center gap-4 rounded-[3px] border border-dashed px-5 py-4 transition-colors",
          over
            ? "border-cf-500 bg-cf-active/45"
            : "border-cf-dashed bg-cf-well hover:border-cf-dashed-hover hover:bg-cf-row",
        )}
      >
        <div className="grid size-9 shrink-0 place-items-center rounded-[3px] border border-cf-line-strong bg-cf-header text-cf-400">
          {parsing ? <LoaderCircle className="size-4 animate-spin" /> : <CloudUpload className="size-4" />}
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[14.5px] font-semibold text-cf-strong">Import master data (.csv or .xlsx)</p>
          <p className="mt-0.5 max-w-[74ch] text-[13px] leading-snug text-slate-400">
            Vendors, open purchase orders, or price lists up to 50,000 rows. European numbers (12 500,50) are cleaned automatically and headers normalized.
          </p>
        </div>
        <Button
          size="sm"
          variant="secondary"
          onClick={(e) => {
            e.stopPropagation();
            pick({ mode: "replace", dataset: null });
          }}
        >
          <FileSpreadsheet className="size-3.5" /> Choose file
        </Button>
        <input
          ref={input}
          type="file"
          accept=".csv,.xlsx,.xlsm,.txt"
          className="hidden"
          onChange={(e) => {
            parse(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </div>

      {!datasets && (
        <div className="grid place-items-center py-16">
          <LoaderCircle className="size-6 animate-spin text-slate-500" />
        </div>
      )}

      {datasets && datasets.length === 0 && (
        <Card>
          <EmptyState
            icon={<Database className="size-6" />}
            title="No reference datasets yet"
            body="Starter rule packs look for tables named “active_vendors” (key: nif) and “open_pos” (key: po_number). Lookup rules stay skipped until those tables are uploaded."
          />
        </Card>
      )}

      {datasets && datasets.length > 0 && (
        <div className="space-y-4">
          {datasets.map((d) => (
            <DatasetCard
              key={d.id}
              dataset={d}
              onReplace={() => pick({ mode: "replace", dataset: d })}
              onUpsert={() => pick({ mode: "upsert", dataset: d })}
              onDelete={async () => {
                if (!confirm(`Delete dataset “${d.name}” (${d.row_count.toLocaleString()} rows)?`)) return;
                await api.deleteDataset(d.id);
                toast("success", "Dataset deleted", d.name);
                load();
              }}
            />
          ))}
        </div>
      )}

      <PreviewModal
        queueId={queueId}
        preview={preview}
        target={target}
        datasets={datasets ?? []}
        onClose={() => setPreview(null)}
        onCommitted={(msg) => {
          setPreview(null);
          toast("success", "Master data updated", msg);
          load();
        }}
      />
      </div>
    </div>
  );
}

function DatasetCard({
  dataset: d,
  onReplace,
  onUpsert,
  onDelete,
}: {
  dataset: Dataset;
  onReplace: () => void;
  onUpsert: () => void;
  onDelete: () => void;
}) {
  const [q, setQ] = useState("");
  const [threshold, setThreshold] = useState(85);
  const [result, setResult] = useState<LookupTest | null>(null);
  const [testing, setTesting] = useState(false);
  const [rows, setRows] = useState<{ total: number; rows: Record<string, any>[] } | null>(null);
  const [showRows, setShowRows] = useState(false);

  const run = useDebouncedCallback(async (query: string, thr: number) => {
    if (!query.trim()) return setResult(null);
    setTesting(true);
    try {
      setResult(await api.testLookup(d.id, query, thr));
    } finally {
      setTesting(false);
    }
  }, 250);

  useEffect(() => {
    if (showRows && !rows) api.datasetRows(d.id, 25).then(setRows).catch(() => undefined);
  }, [showRows, rows, d.id]);

  const badge =
    result &&
    {
      exact: { label: "Exact match", dot: "bg-valid-500", cls: "bg-cf-pill text-valid-400" },
      fuzzy: { label: `Fuzzy ${result.best?.score ?? ""}%`, dot: "bg-warn-400", cls: "bg-cf-pill text-warn-300" },
      ambiguous: { label: "Multiple matches", dot: "bg-warn-400", cls: "bg-cf-pill text-warn-300" },
      none: { label: "Not found", dot: "bg-err-500", cls: "bg-cf-pill text-err-300" },
    }[result.match_type];

  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-cf-line bg-cf-header px-4 py-3.5">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <div className="grid size-9 shrink-0 place-items-center rounded-[3px] border border-cf-line-strong bg-cf-row text-cf-400">
            <Database className="size-4" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono text-[15px] font-semibold text-cf-strong">{d.name}</h2>
              <span className="tabular rounded-full bg-cf-badge px-2.5 py-[2.5px] text-[12px] font-medium text-slate-200">
                {d.row_count.toLocaleString()} rows
              </span>
              <span
                className={cx(
                  "inline-flex items-center gap-1.5 rounded-full bg-cf-pill px-2.5 py-[2.5px] text-[12px] font-medium",
                  d.stale ? "text-warn-300" : "text-slate-200",
                )}
              >
                {d.stale ? <TriangleAlert className="size-3.5 text-warn-400" /> : <Clock className="size-3.5 text-valid-500" />}
                Updated {daysAgoLabel(d.days_since_update)}
                {d.stale ? " (stale)" : ""}
              </span>
            </div>

            <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[12.5px]">
              {d.columns_json.map((c) => {
                const isKey = c.name === d.primary_key_column;
                return (
                  <span
                    key={c.name}
                    className={cx(
                      "rounded-[2px] px-2.5 py-0.5 font-mono text-[12px]",
                      isKey
                        ? "border border-cf-outline bg-cf-active font-semibold text-cf-400"
                        : "border border-cf-line bg-cf-bg text-slate-400",
                    )}
                    title={isKey ? "Primary lookup key" : c.type === "number" ? "Numeric column" : "Text column"}
                  >
                    {c.name}
                    {c.type === "number" ? " #" : ""}
                    {isKey ? " (key)" : ""}
                  </span>
                );
              })}
            </div>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <Button size="sm" variant="secondary" onClick={onReplace}>
            <RefreshCw className="size-3.5" /> Replace
          </Button>
          <Button size="sm" variant="secondary" onClick={onUpsert}>
            Upsert
          </Button>
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Delete ${d.name}`}
            className="text-slate-400 hover:bg-err-500/15 hover:text-err-300"
            onClick={onDelete}
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
      </div>

      {/* Recessed Live Fuzzy Lookup Tester */}
      <div className="bg-cf-row px-4 py-3.5">
        <div className="flex flex-wrap items-center gap-4">
          <div className="relative min-w-[260px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-500" />
            <input
              className={cx(inputCls, "pl-9")}
              placeholder={`Test live lookup by ${d.primary_key_column} (exact or fuzzy)`}
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                run(e.target.value, threshold);
              }}
            />
          </div>
          <label className="flex items-center gap-2.5 text-[13px] font-medium text-slate-300">
            <span>Threshold</span>
            <input
              type="range"
              min={60}
              max={100}
              value={threshold}
              className="w-24 accent-cf-500"
              onChange={(e) => {
                setThreshold(Number(e.target.value));
                run(q, Number(e.target.value));
              }}
            />
            <span className="tabular w-10 font-semibold text-cf-strong">{threshold}%</span>
          </label>
        </div>

        {testing && <p className="mt-2 text-[12px] text-slate-400">Searching PostgreSQL index...</p>}

        {result && !testing && (
          <div className="mt-3 rounded-[3px] border border-cf-line-strong bg-cf-row p-3.5">
            <div className="mb-2.5 flex flex-wrap items-center gap-2.5 text-[12px]">
              {badge && (
                <span className={cx("inline-flex items-center gap-1.5 rounded-full px-2.5 py-[2px] text-[11px] font-medium", badge.cls)}>
                  <span className={cx("size-1.5 rounded-full", badge.dot)} />
                  {badge.label}
                </span>
              )}
              <span className="text-slate-400">
                Normalized <span className="font-mono font-semibold text-cf-strong">“{result.normalized}”</span> in{" "}
                <span className="tabular font-semibold text-cf-strong">{result.latency_ms} ms</span>
              </span>
            </div>
            {result.best && (
              <dl className="grid grid-cols-2 gap-x-6 gap-y-2 border-t border-cf-line pt-2.5 text-[12px] md:grid-cols-3">
                {Object.entries(result.best.row).map(([k, v]) => (
                  <div key={k} className="min-w-0">
                    <dt className="truncate font-mono text-[10.5px] text-slate-500">{k}</dt>
                    <dd className="tabular truncate font-semibold text-slate-100">{formatValue(v)}</dd>
                  </div>
                ))}
              </dl>
            )}
            {!result.best && result.candidates.length > 0 && (
              <ul className="divide-y divide-cf-line border-t border-cf-line pt-2 text-[12px]">
                {result.candidates.map((c) => (
                  <li key={c.key} className="flex justify-between py-1.5">
                    <span className="font-mono font-medium text-slate-100">{c.key}</span>
                    <span className="tabular font-medium text-slate-400">{c.score}% match</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <button
          type="button"
          onClick={() => setShowRows((s) => !s)}
          className="mt-3 inline-flex items-center gap-1.5 text-[13px] font-medium text-cf-400 transition-colors hover:text-cf-strong"
        >
          <ChevronDown className={cx("size-4 transition-transform", !showRows && "-rotate-90")} />
          {showRows ? "Hide rows" : "Browse sample rows"}
        </button>

        {showRows && rows && (
          <div className="cf-scroll mt-2.5 max-h-72 overflow-auto rounded-[3px] border border-cf-line bg-cf-row">
            <table className="w-full text-[13px]">
              <thead className="sticky top-0 bg-cf-panel">
                <tr className="border-b border-cf-line">
                  {d.columns_json.map((c) => (
                    <th
                      key={c.name}
                      className={cx(
                        "whitespace-nowrap px-3 py-2 text-left font-mono text-[12px] font-semibold text-slate-300",
                        c.type === "number" && "text-right",
                      )}
                    >
                      {c.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-cf-line">
                {rows.rows.map((r, i) => (
                  <tr key={i} className="hover:bg-cf-row-hover">
                    {d.columns_json.map((c) => (
                      <td
                        key={c.name}
                        className={cx(
                          "tabular whitespace-nowrap px-3 py-1.5 text-slate-300",
                          c.type === "number" && "text-right font-semibold text-cf-strong",
                        )}
                      >
                        {formatValue(r[c.name])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="border-t border-cf-line bg-cf-bg px-3 py-1.5 text-[11px] font-medium text-slate-400">
              Showing {rows.rows.length} of {rows.total.toLocaleString()} rows
            </p>
          </div>
        )}
      </div>
    </Card>
  );
}

function PreviewModal({
  queueId,
  preview,
  target,
  datasets,
  onClose,
  onCommitted,
}: {
  queueId: string;
  preview: DatasetPreview | null;
  target: Target;
  datasets: Dataset[];
  onClose: () => void;
  onCommitted: (msg: string) => void;
}) {
  const toast = useToast();
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [mode, setMode] = useState<"replace" | "upsert">("replace");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!preview) return;
    const fromFile = snakeCase(preview.filename.replace(/\.[^.]+$/, ""));
    const guess =
      fromFile.includes("vendor") || fromFile.includes("fournisseur")
        ? "active_vendors"
        : fromFile.includes("po")
          ? "open_pos"
          : fromFile;
    setName(target.dataset?.name ?? guess);
    setKey(
      target.dataset && target.mode === "upsert"
        ? target.dataset.primary_key_column
        : preview.suggested_key ?? preview.columns[0]?.name ?? "",
    );
    setMode(target.mode);
  }, [preview, target]);

  if (!preview) return null;
  const existing = target.dataset ?? datasets.find((d) => d.name === name) ?? null;

  const commit = async () => {
    setBusy(true);
    try {
      const res = await api.commitDataset(queueId, {
        upload_token: preview.upload_token,
        name,
        primary_key_column: key,
        mode,
        dataset_id: existing?.id ?? null,
      });
      const extra = [
        res.skipped_empty_keys && `${res.skipped_empty_keys} rows without key skipped`,
        res.duplicate_keys_collapsed && `${res.duplicate_keys_collapsed} duplicate keys merged`,
      ]
        .filter(Boolean)
        .join(", ");
      onCommitted(
        `${res.dataset.name}: ${res.inserted} inserted, ${res.updated} updated${res.deleted ? `, ${res.deleted} replaced` : ""}${extra ? ` (${extra})` : ""}`,
      );
    } catch (e) {
      toast("error", "Import failed", (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      onClose={onClose}
      wide
      title="Spreadsheet import preview"
      subtitle={`${preview.filename} (${preview.row_count.toLocaleString()} rows parsed)`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button onClick={commit} loading={busy} disabled={!name || !key || !/^[a-z][a-z0-9_]*$/.test(name)}>
            {mode === "replace" ? "Replace all rows" : "Upsert by key"} ({preview.row_count.toLocaleString()})
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <Label>Table name</Label>
            <input
              className={cx(inputCls, "font-mono")}
              value={name}
              disabled={!!target.dataset}
              onChange={(e) => setName(snakeCase(e.target.value))}
            />
            {existing && !target.dataset && (
              <p className="mt-1 text-[12px] font-medium text-warn-300">Matches existing table and will update it.</p>
            )}
          </div>
          <div>
            <Label>Primary lookup column</Label>
            <select
              className={inputCls}
              value={key}
              onChange={(e) => setKey(e.target.value)}
              disabled={mode === "upsert" && !!existing}
            >
              {preview.columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                  {c.name === preview.suggested_key ? " (suggested)" : ""}
                </option>
              ))}
            </select>
          </div>
          <div>
            <Label>Import mode</Label>
            <div className="grid grid-cols-2 rounded-[3px] border border-cf-line-strong bg-cf-bg p-0.5">
              {(["replace", "upsert"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  disabled={m === "upsert" && !existing}
                  onClick={() => setMode(m)}
                  className={cx(
                    "rounded-[2px] py-1 text-[12px] font-medium transition-colors disabled:opacity-40",
                    mode === m ? "bg-cf-500 text-white" : "text-slate-400 hover:text-cf-strong",
                  )}
                >
                  {m === "replace" ? "Replace all" : "Upsert"}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div>
          <p className="mb-2 text-[12px] text-slate-400">
            First 5 rows shown. Columns marked <span className="font-mono font-semibold text-cf-strong">#</span> were detected as numbers.
          </p>
          <div className="cf-scroll overflow-x-auto rounded-[3px] border border-cf-line">
            <table className="w-full text-[12px]">
              <thead className="bg-cf-panel">
                <tr className="border-b border-cf-line">
                  {preview.columns.map((c) => (
                    <th key={c.name} className={cx("whitespace-nowrap px-3 py-2 text-left", c.name === key && "bg-cf-active")}>
                      <p className="font-mono font-semibold text-cf-strong">
                        {c.name}
                        {c.type === "number" ? " #" : ""}
                      </p>
                      <p className="font-normal text-slate-400">
                        {c.original}
                        {c.decimal_separator ? ` (dec "${c.decimal_separator}")` : ""}
                      </p>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-cf-line bg-cf-row">
                {preview.preview_rows.map((r, i) => (
                  <tr key={i}>
                    {preview.columns.map((c) => (
                      <td
                        key={c.name}
                        className={cx(
                          "tabular whitespace-nowrap px-3 py-1.5 text-slate-300",
                          c.name === key && "bg-cf-active/40 font-semibold text-cf-strong",
                        )}
                      >
                        {r[c.name] === null ? <span className="text-slate-600">empty</span> : String(r[c.name])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </Modal>
  );
}
