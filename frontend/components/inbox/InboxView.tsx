"use client";

import {
  ChevronRight,
  CloudUpload,
  Copy,
  Download,
  Folder,
  Inbox,
  LoaderCircle,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useShell } from "@/components/AppShell";
import { Button, EmptyState, StatusBadge } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/Toast";
import { api, downloadText } from "@/lib/api";
import { cx, formatValue, relativeTime } from "@/lib/format";
import { usePolling } from "@/lib/hooks";
import type { RunStatus, RunSummary } from "@/lib/types";

const FILTERS: { key: string; label: string; statuses?: RunStatus[] }[] = [
  { key: "all", label: "All documents" },
  { key: "review", label: "To review", statuses: ["NEEDS_REVIEW"] },
  { key: "importing", label: "Importing", statuses: ["IMPORTING"] },
  { key: "approved", label: "Confirmed", statuses: ["APPROVED"] },
  { key: "exported", label: "Exported", statuses: ["EXPORTED"] },
  { key: "rejected", label: "Rejected", statuses: ["REJECTED_PREFLIGHT"] },
  { key: "purged", label: "Purged", statuses: ["PURGED"] },
];

const ACCEPT = ".pdf,.png,.jpg,.jpeg";

export function InboxView({ queueId }: { queueId: string | null }) {
  const { queue, queues, refreshQueues } = useShell();
  const toast = useToast();
  const router = useRouter();
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [uploading, setUploading] = useState(0);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);

  const { data: runs, refresh } = usePolling<RunSummary[]>(
    () => (queueId ? api.runs(queueId) : Promise.resolve([])),
    [queueId],
    (d) => (d?.some((r) => r.status === "IMPORTING") ? 2000 : 8000),
  );

  useEffect(() => {
    setSelected(new Set());
  }, [queueId, filter]);

  const upload = useCallback(
    async (files: File[]) => {
      if (!queueId || !files.length) return;
      const accepted = files.filter((f) => /\.(pdf|png|jpe?g)$/i.test(f.name));
      if (accepted.length < files.length) {
        toast("error", "Some files were skipped", "Only PDF, PNG, and JPG files are supported.");
      }
      if (!accepted.length) return;
      setUploading((n) => n + accepted.length);
      try {
        const res = await api.upload(queueId, accepted);
        const failed = res.filter((r) => r.error);
        const dups = res.filter((r) => r.duplicate_of);
        const ok = res.length - failed.length;
        if (ok > 0) {
          toast(
            "success",
            `${ok} document${ok === 1 ? "" : "s"} queued`,
            dups.length
              ? `${dups.length} duplicate${dups.length === 1 ? "" : "s"} flagged for review.`
              : "Extracting and validating locally on this machine.",
          );
        }
        failed.forEach((f) => toast("error", `Rejected ${f.filename}`, f.error ?? undefined));
        refresh();
        refreshQueues();
      } catch (e) {
        toast("error", "Upload failed", (e as Error).message);
      } finally {
        setUploading((n) => Math.max(0, n - accepted.length));
      }
    },
    [queueId, refresh, refreshQueues, toast],
  );

  useEffect(() => {
    const enter = (e: DragEvent) => {
      if (e.dataTransfer?.types.includes("Files")) {
        dragDepth.current++;
        setDragging(true);
      }
    };
    const leave = () => {
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (!dragDepth.current) setDragging(false);
    };
    const over = (e: DragEvent) => e.preventDefault();
    const drop = (e: DragEvent) => {
      e.preventDefault();
      dragDepth.current = 0;
      setDragging(false);
      upload(Array.from(e.dataTransfer?.files ?? []));
    };
    window.addEventListener("dragenter", enter);
    window.addEventListener("dragleave", leave);
    window.addEventListener("dragover", over);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", enter);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("dragover", over);
      window.removeEventListener("drop", drop);
    };
  }, [upload]);

  const previewFields = useMemo(
    () =>
      (queue?.schema_json ?? [])
        .slice(0, 4)
        .filter((f) => f.name !== "supplier_name" && f.label.trim().toLowerCase() !== "supplier"),
    [queue],
  );

  const visible = useMemo(() => {
    const active = FILTERS.find((f) => f.key === filter)!;
    const needle = query.trim().toLowerCase();
    return (runs ?? []).filter((r) => {
      if (active.statuses && !active.statuses.includes(r.status)) return false;
      if (!needle) return true;
      if (r.filename.toLowerCase().includes(needle)) return true;
      return previewFields.some((f) => String(r.preview[f.name] ?? "").toLowerCase().includes(needle));
    });
  }, [runs, filter, query, previewFields]);

  if (!queueId) {
    return queues.length === 0 ? (
      <div className="mx-auto max-w-xl px-6 py-20">
        <div className="rounded-[3px] border border-cf-line bg-cf-row">
          <EmptyState
            icon={<Inbox className="size-5" />}
            title="Create your first document queue"
            body="Queues organize documents with their own extraction schema, validation rules, and retention policy. Click Add in the sidebar."
          />
        </div>
      </div>
    ) : null;
  }

  const counts = (statuses?: RunStatus[]) => (runs ?? []).filter((r) => !statuses || statuses.includes(r.status)).length;
  const allChecked = visible.length > 0 && visible.every((r) => selected.has(r.id));

  const toggleAll = () => {
    if (allChecked) setSelected(new Set());
    else setSelected(new Set(visible.map((r) => r.id)));
  };

  const toggleOne = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const exportNow = async (r: RunSummary) => {
    try {
      const res = await api.confirm(r.id);
      if (res.purged) {
        downloadText(`${r.filename.replace(/\.[^.]+$/, "")}.json`, JSON.stringify(res.export, null, 2));
        toast("success", "Exported and purged", "JSON downloaded. Files overwritten and signed receipt logged.");
      } else {
        toast("success", "Document exported", r.filename);
      }
      refresh();
      refreshQueues();
    } catch (e) {
      toast("error", "Export blocked", (e as Error).message);
    }
  };

  const action = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      toast("success", ok);
      refresh();
      refreshQueues();
    } catch (e) {
      toast("error", "Action failed", (e as Error).message);
    }
  };

  const purgeSelected = async () => {
    const targets = visible.filter((r) => selected.has(r.id) && !["PURGED", "IMPORTING"].includes(r.status));
    if (!targets.length) return;
    if (!confirm(`Permanently overwrite and purge ${targets.length} selected document${targets.length === 1 ? "" : "s"}?`)) {
      return;
    }
    let done = 0;
    for (const r of targets) {
      try {
        await api.purge(r.id);
        done++;
      } catch {
        /* continue */
      }
    }
    setSelected(new Set());
    toast("success", `Purged ${done} document${done === 1 ? "" : "s"}`);
    refresh();
    refreshQueues();
  };

  return (
    <div>
      {/* Whole-window Drag Overlay */}
      {dragging && (
        <div className="pointer-events-none fixed inset-0 z-50 grid place-items-center bg-black/75 p-6">
          <div className="flex max-w-md flex-col items-center rounded-[4px] border border-dashed border-cf-500 bg-cf-panel px-12 py-9 text-center">
            <CloudUpload className="mb-3 size-8 text-cf-400" />
            <p className="text-[15px] font-semibold text-cf-strong">
              Release to upload into {queue?.name ?? "this queue"}
            </p>
            <p className="mt-1 text-[12px] text-slate-400">
              PDF, PNG, or JPG — read and validated locally on this machine.
            </p>
          </div>
        </div>
      )}

      {/* Distinct Workspace Header Shelf (Breadcrumb + Actions + Filter Bar) */}
      <div className="border-b border-cf-line bg-cf-page-header">
        <div className="mx-auto max-w-[1440px] px-6 pt-4 lg:px-7">
          {/* Top Breadcrumb + Minimalist Outlined Action Buttons */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-2">
              <Folder className="size-4.5 shrink-0 text-cf-500" />
              <span className="text-[16px] font-medium text-slate-300">Queues</span>
              <ChevronRight className="size-4 shrink-0 text-slate-500" />
              <h1 className="truncate text-[18.5px] font-bold tracking-[-0.015em] text-cf-strong" title={queue?.description || queue?.name}>
                {queue?.name ?? "Documents"}
              </h1>
              {queue && (
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard.writeText(queue.id);
                    toast("info", "Queue ID copied", queue.id);
                  }}
                  className="rounded-[2px] p-1 text-slate-500 transition-colors hover:bg-cf-hover hover:text-slate-200"
                  title="Copy queue ID"
                  aria-label="Copy queue ID"
                >
                  <Copy className="size-4" />
                </button>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => inputRef.current?.click()} loading={uploading > 0}>
                {uploading > 0 ? `Uploading ${uploading}...` : "Upload documents"}
              </Button>
              {queue && queue.counts.to_review > 0 && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={async () => {
                    const n = await api.nextReview(queueId);
                    if (n.run_id) router.push(`/queues/${queueId}/review/${n.run_id}`);
                  }}
                >
                  Review next
                  <span className="tabular rounded-full bg-cf-500 px-2 py-[1px] text-[11.5px] font-semibold text-white">
                    {queue.counts.to_review}
                  </span>
                </Button>
              )}
              <Link href={`/queues/${queueId}/config`}>
                <Button size="sm" variant="secondary">Configuration</Button>
              </Link>
            </div>
          </div>

          {/* Underlined Filter Tabs + Search Input anchored to shelf bottom */}
          <div className="mt-4 flex flex-wrap items-end justify-between gap-3">
            <div role="tablist" aria-label="Filter documents" className="flex flex-wrap items-stretch gap-1">
              {FILTERS.map((f) => {
                const c = counts(f.statuses);
                const active = filter === f.key;
                return (
                  <button
                    key={f.key}
                    role="tab"
                    aria-selected={active}
                    onClick={() => setFilter(f.key)}
                    className={cx(
                      "-mb-px inline-flex items-center gap-2 border-b-2 px-3 pb-2.5 pt-1 text-[13.5px] font-medium transition-colors",
                      active
                        ? "border-cf-500 text-cf-strong"
                        : "border-transparent text-slate-400 hover:text-slate-200",
                    )}
                  >
                    <span>{f.label}</span>
                    {(active || c > 0) && (
                      <span
                        className={cx(
                          "tabular rounded-full px-2 py-[1.5px] text-[11.5px] font-semibold leading-none",
                          active ? "bg-cf-500 text-white" : "bg-cf-badge text-slate-300",
                        )}
                      >
                        {c}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            <div className="mb-2 flex items-center gap-2">
              {selected.size > 0 && (
                <div className="flex items-center gap-2 rounded-[3px] border border-cf-line-strong bg-cf-header px-3 py-1.5 text-[12.5px]">
                  <span className="tabular font-medium text-slate-200">{selected.size} selected</span>
                  <button type="button" onClick={purgeSelected} className="font-medium text-err-300 hover:text-err-100">
                    Purge
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelected(new Set())}
                    className="text-slate-400 hover:text-cf-strong"
                    aria-label="Clear selection"
                  >
                    <X className="size-3.5" />
                  </button>
                </div>
              )}

              <div className="relative w-56 sm:w-64">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-slate-500" />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search..."
                  aria-label="Search documents"
                  className="h-[34px] w-full rounded-[3px] border border-cf-line-strong bg-cf-input pl-9 pr-7 text-[13.5px] text-slate-100 placeholder:text-slate-500 transition-colors focus:border-cf-500 focus:outline-none"
                />
                {query && (
                  <button
                    onClick={() => setQuery("")}
                    aria-label="Clear search"
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-cf-strong"
                  >
                    <X className="size-3.5" />
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Main Recessed Workspace Canvas */}
      <div className="mx-auto max-w-[1440px] px-6 py-4 pb-10 lg:px-7">
        {queue && !queue.schema_json.length && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[3px] border border-l-[3px] border-warn-400/40 border-l-warn-400 bg-cf-row px-3.5 py-2 text-[12.5px] text-warn-200">
            <span className="inline-flex items-center gap-2">
              <TriangleAlert className="size-3.5 shrink-0 text-warn-400" />
              Configure extraction fields before uploading documents.
            </span>
            <Link href={`/queues/${queueId}/config`}>
              <Button size="sm" variant="secondary">Set up fields</Button>
            </Link>
          </div>
        )}

      {/* Dense Row-Separated Enterprise Data Table */}
      <div className="cf-scroll overflow-x-auto">
        <table className="cf-dense-table w-full text-[13.5px]">
          <thead>
            <tr className="text-left text-[12.5px] font-semibold text-slate-400">
              <th className="w-9 py-2.5 pl-2.5 pr-1">
                <input
                  type="checkbox"
                  checked={allChecked}
                  onChange={toggleAll}
                  aria-label="Select all visible documents"
                  className="cf-checkbox"
                />
              </th>
              <th className="px-2 py-2.5">Status</th>
              <th className="px-2 py-2.5">Document name</th>
              <th className="px-2 py-2.5">Received</th>
              {previewFields.map((f) => (
                <th key={f.name} className={cx("px-2 py-2.5", f.type === "number" && "text-right")}>
                  {f.label}
                </th>
              ))}
              <th className="py-2.5 pl-2 pr-2.5 text-right"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>

          <tbody>
            {visible.map((r) => {
              const reviewable = ["NEEDS_REVIEW", "APPROVED", "EXPORTED", "REJECTED_PREFLIGHT"].includes(r.status);
              const isPurged = r.status === "PURGED";
              const isImporting = r.status === "IMPORTING";
              const isChecked = selected.has(r.id);

              return (
                <tr
                  key={r.id}
                  onClick={() => reviewable && router.push(`/queues/${queueId}/review/${r.id}`)}
                  className={cx(
                    "group transition-colors",
                    isChecked
                      ? "bg-cf-active/65"
                      : isImporting || isPurged
                        ? "bg-cf-row/55"
                        : "bg-cf-row hover:bg-cf-row-hover",
                    reviewable && "cursor-pointer",
                  )}
                >
                  <td className="rounded-l-[2px] py-3 pl-2.5 pr-1 align-middle" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      checked={isChecked}
                      onChange={() => toggleOne(r.id)}
                      aria-label={`Select ${r.filename}`}
                      className="cf-checkbox"
                    />
                  </td>

                  <td className="px-2 py-3 align-middle">
                    <div className="flex flex-col items-start gap-1">
                      <StatusBadge status={r.status} />
                      {r.status === "IMPORTING" && r.status_detail && (
                        <span className="max-w-36 truncate text-[12px] text-slate-400">{r.status_detail}</span>
                      )}
                      {r.status === "REJECTED_PREFLIGHT" && r.status_detail && (
                        <span className="max-w-36 truncate text-[12px] text-err-300" title={r.status_detail}>
                          {r.status_detail}
                        </span>
                      )}
                      {!["PURGED", "IMPORTING", "REJECTED_PREFLIGHT"].includes(r.status) &&
                        (r.error_count > 0 || r.warning_count > 0) && (
                          <span className="flex items-center gap-2 text-[12px] font-medium">
                            {r.error_count > 0 && (
                              <span className="text-err-300">
                                {r.error_count} error{r.error_count > 1 ? "s" : ""}
                              </span>
                            )}
                            {r.warning_count > 0 && (
                              <span className="text-warn-300">
                                {r.warning_count} warning{r.warning_count > 1 ? "s" : ""}
                              </span>
                            )}
                          </span>
                        )}
                    </div>
                  </td>

                  <td className="max-w-[195px] px-2 py-3 align-middle">
                    <p
                      className={cx(
                        "truncate text-[14px] font-medium",
                        isPurged || isImporting ? "text-slate-500" : "text-slate-100 group-hover:text-cf-strong",
                      )}
                      title={r.filename}
                    >
                      {r.filename}
                    </p>
                    {r.duplicate && (
                      <span className="mt-0.5 inline-flex items-center gap-1 text-[12px] font-medium text-warn-300">
                        <Copy className="size-3" /> Duplicate
                      </span>
                    )}
                  </td>

                  <td
                    className="tabular whitespace-nowrap px-2 py-3 align-middle text-[13px] text-slate-400"
                    title={new Date(r.created_at).toLocaleString()}
                  >
                    {relativeTime(r.created_at)}
                  </td>

                  {previewFields.map((f) => {
                    const val = r.preview[f.name];
                    const isCode = /nif|nis|rc|po_|invoice_num/i.test(f.name);
                    return (
                      <td
                        key={f.name}
                        className={cx(
                          "tabular max-w-[130px] truncate whitespace-nowrap px-2 py-3 align-middle text-[13.5px]",
                          isPurged ? "text-slate-600" : "text-slate-300",
                          f.type === "number" && "text-right font-medium text-slate-100",
                          isCode && !isPurged && "font-mono text-[12.5px] text-slate-300",
                        )}
                        title={!isPurged && val !== null && val !== undefined ? String(val) : undefined}
                      >
                        {isImporting ? (
                          <span className="inline-block h-2.5 w-14 animate-pulse rounded-[2px] bg-cf-pill" />
                        ) : isPurged ? (
                          <span className="text-[12.5px] italic text-slate-600">overwritten</span>
                        ) : (
                          formatValue(val, f.type)
                        )}
                      </td>
                    );
                  })}

                  <td className="rounded-r-[2px] py-3 pl-2 pr-2.5 align-middle" onClick={(e) => e.stopPropagation()}>
                    <div className="flex items-center justify-end gap-1.5 whitespace-nowrap">
                      {r.status === "NEEDS_REVIEW" && (
                        <Link href={`/queues/${queueId}/review/${r.id}`}>
                          <Button size="sm" variant="secondary" className="h-[29px] px-3 text-[12.5px]">Review</Button>
                        </Link>
                      )}
                      {r.status === "APPROVED" && (
                        <>
                          <Link href={`/queues/${queueId}/review/${r.id}`}>
                            <Button size="sm" variant="ghost" className="h-[29px] px-2.5 text-[12.5px]">Open</Button>
                          </Link>
                          <Button size="sm" variant="valid" className="h-[29px] px-3 text-[12.5px]" onClick={() => exportNow(r)}>
                            Export
                          </Button>
                        </>
                      )}
                      {r.has_export && (
                        <>
                          <a href={api.exportUrl(r.id, "json")}>
                            <Button size="sm" variant="secondary" className="h-[29px] px-2.5 text-[12px]">
                              <Download className="size-3.5" /> JSON
                            </Button>
                          </a>
                          <a href={api.exportUrl(r.id, "csv")}>
                            <Button size="sm" variant="secondary" className="h-[29px] px-2.5 text-[12px]">
                              <Download className="size-3.5" /> CSV
                            </Button>
                          </a>
                        </>
                      )}
                      {r.status === "REJECTED_PREFLIGHT" && (
                        <Button
                          size="sm"
                          variant="secondary"
                          className="h-[29px] px-3 text-[12.5px]"
                          onClick={() => action(() => api.reprocess(r.id), "Document re-queued")}
                        >
                          <RefreshCw className="size-3.5" /> Retry
                        </Button>
                      )}
                      {r.status === "PURGED" && (
                        <Link
                          href={`/queues/${queueId}/stats`}
                          className="inline-flex items-center gap-1.5 rounded-[3px] border border-cf-line-strong bg-cf-input px-2.5 py-[4px] text-[12.5px] font-medium text-slate-300 transition-colors hover:border-cf-outline-hover hover:text-cf-strong"
                          title="Inspect HMAC deletion receipt"
                        >
                          <ShieldCheck className="size-3.5 text-valid-500" /> Receipt
                        </Link>
                      )}
                      {!["PURGED", "IMPORTING"].includes(r.status) && (
                        <button
                          type="button"
                          aria-label="Purge document"
                          title="Overwrite and delete document now"
                          onClick={() => {
                            if (confirm(`Permanently overwrite and delete “${r.filename}” and its page images?`)) {
                              action(() => api.purge(r.id), "Document purged");
                            }
                          }}
                          className="rounded-[3px] p-1 text-slate-500 transition-colors hover:bg-err-500/15 hover:text-err-300"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>

        {runs && visible.length === 0 && (
          <EmptyState
            icon={<Inbox className="size-5" />}
            title={query ? "No matching documents" : filter === "all" ? "No documents yet" : "No documents with this status"}
            body={
              query
                ? `Nothing matched “${query}”. Clear search to see all documents.`
                : filter === "all"
                  ? "Drop PDFs or invoice scans below — processed strictly on this machine."
                  : undefined
            }
            action={query ? <Button size="sm" variant="secondary" onClick={() => setQuery("")}>Clear search</Button> : undefined}
          />
        )}

        {!runs && (
          <div className="grid place-items-center py-14">
            <LoaderCircle className="size-5 animate-spin text-slate-500" />
          </div>
        )}
      </div>

      {/* Recessed Bottom Dashed Upload Well */}
      <div
        onClick={() => inputRef.current?.click()}
        className="mt-5 flex cursor-pointer flex-col items-center justify-center rounded-[3px] border border-dashed border-cf-dashed bg-cf-well px-6 py-8 text-center transition-colors hover:border-cf-dashed-hover hover:bg-cf-row"
      >
        {uploading > 0 ? (
          <LoaderCircle className="mb-2 size-6 animate-spin text-cf-400" />
        ) : (
          <CloudUpload className="mb-2 size-6 text-slate-400" />
        )}
        <p className="text-[14px] font-semibold text-slate-200">
          {uploading > 0 ? `Uploading ${uploading} file${uploading > 1 ? "s" : ""}...` : "Upload your files directly here"}
        </p>
        <Button
          size="sm"
          variant="secondary"
          className="mt-3"
          onClick={(e) => {
            e.stopPropagation();
            inputRef.current?.click();
          }}
        >
          Choose files
        </Button>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => {
            upload(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
      </div>
      </div>
    </div>
  );
}
