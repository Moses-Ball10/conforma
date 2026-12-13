"use client";

import {
  ArrowDown,
  ArrowLeft,
  Ban,
  CheckCircle2,
  ChevronDown,
  CircleX,
  Database,
  FileText,
  Keyboard,
  LoaderCircle,
  Lock,
  RefreshCw,
  ShieldCheck,
  SkipForward,
  TriangleAlert,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button, StatusBadge } from "@/components/ui/primitives";
import { ThemeToggle } from "@/components/ui/ThemeProvider";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError, downloadText } from "@/lib/api";
import {
  cx,
  FIELD_STATE_META,
  fieldIssues,
  fieldState,
  formatValue,
  groupBySection,
  humanRuleLabel,
  inputValue,
} from "@/lib/format";
import { useDebouncedCallback } from "@/lib/hooks";
import type {
  ExtractedField,
  FieldSpec,
  LookupMatch,
  RevalidateResponse,
  RuleResult,
  RunDetail,
  Word,
} from "@/lib/types";
import { type CanvasBox, type CanvasHandle, DocumentCanvas } from "./DocumentCanvas";
import { FieldConnector } from "./FieldConnector";

type Edit = { value: any; page?: number | null; bbox?: number[] | null };
const CODE_FIELD_RE = /nif|nis|rc|po_|invoice_num|date|siret|vat|iban/i;

export function ReviewView({ queueId, runId }: { queueId: string; runId: string }) {
  const router = useRouter();
  const toast = useToast();
  const [run, setRun] = useState<RunDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [extracted, setExtracted] = useState<Record<string, ExtractedField>>({});
  const [results, setResults] = useState<RuleResult[]>([]);
  const [lookups, setLookups] = useState<Record<string, LookupMatch>>({});
  const [canConfirm, setCanConfirm] = useState(false);
  const [blocking, setBlocking] = useState<string[]>([]);
  const [values, setValues] = useState<Record<string, string>>({});
  const [active, setActive] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [words, setWords] = useState<Word[]>([]);
  const [wordsSource, setWordsSource] = useState<string | null>(null);
  const [latency, setLatency] = useState<{ server: number; rtt: number } | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [progress, setProgress] = useState<{ position: number; total: number }>({ position: 0, total: 0 });
  const [showAllChecks, setShowAllChecks] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  const canvasRef = useRef<CanvasHandle>(null);
  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const inputRefs = useRef<Record<string, HTMLInputElement | HTMLSelectElement | null>>({});
  const confirmRef = useRef<HTMLButtonElement>(null);
  const pending = useRef<Record<string, Edit>>({});
  const snapAcc = useRef<{ field: string; bbox: number[] } | null>(null);
  const activeRef = useRef<string | null>(null);
  activeRef.current = active;

  // ------------------------------------------------------------------ load
  useEffect(() => {
    let cancelled = false;
    setRun(null);
    setActive(null);
    setLoadError(null);
    api
      .run(runId)
      .then((r) => {
        if (cancelled) return;
        setRun(r);
        setExtracted(r.extracted_json);
        setResults(r.rule_results_json);
        setLookups(r.lookup_matches_json);
        setCanConfirm(r.can_confirm);
        setBlocking(r.blocking_errors);
        setValues(
          Object.fromEntries(r.queue.schema_json.map((f) => [f.name, inputValue(r.extracted_json[f.name]?.value)])),
        );
        setPage(1);

        if (["NEEDS_REVIEW", "APPROVED"].includes(r.status) && r.queue.schema_json.length > 0) {
          const ordered = groupBySection(r.queue.schema_json).flatMap(([, fs]) => fs);
          const firstErr = ordered.find(
            (f) => fieldState(f.name, r.extracted_json[f.name], r.rule_results_json, r.queue.min_confidence) === "error",
          );
          const firstWarn = ordered.find(
            (f) => fieldState(f.name, r.extracted_json[f.name], r.rule_results_json, r.queue.min_confidence) === "warning",
          );
          const firstBoxed = ordered.find((f) => r.extracted_json[f.name]?.bbox);
          const initial = (firstErr ?? firstWarn ?? firstBoxed ?? ordered[0])?.name ?? null;
          if (initial) {
            setActive(initial);
            requestAnimationFrame(() => rowRefs.current[initial]?.scrollIntoView({ block: "nearest" }));
          }
        }
      })
      .catch((e) => setLoadError((e as Error).message));

    api
      .runs(queueId, "NEEDS_REVIEW")
      .then((list) => {
        if (cancelled) return;
        const ordered = [...list].reverse();
        const idx = ordered.findIndex((x) => x.id === runId);
        setProgress({ position: idx >= 0 ? idx + 1 : 0, total: ordered.length });
      })
      .catch(() => undefined);

    return () => {
      cancelled = true;
    };
  }, [runId, queueId]);

  useEffect(() => {
    if (!run?.page_images_json.length) {
      setWords([]);
      return;
    }
    api
      .words(runId, page)
      .then((w) => {
        setWords(w.words);
        setWordsSource(w.source);
      })
      .catch(() => setWords([]));
  }, [runId, page, run?.page_images_json.length]);

  const schema = run?.queue.schema_json ?? [];
  const sections = useMemo(() => groupBySection(schema), [schema]);
  const orderedFields = useMemo(() => sections.flatMap(([, fs]) => fs), [sections]);
  const fieldByName = useMemo(() => Object.fromEntries(schema.map((f) => [f.name, f])), [schema]);
  const editable = !!run && ["NEEDS_REVIEW", "APPROVED"].includes(run.status);
  const minConf = run?.queue.min_confidence ?? 0.85;

  // ------------------------------------------------------------------ revalidation
  const applyServer = useCallback((res: RevalidateResponse, rtt: number) => {
    setExtracted(res.extracted_json);
    setResults(res.rule_results_json);
    setLookups(res.lookup_matches_json);
    setCanConfirm(res.can_confirm);
    setBlocking(res.blocking_errors);
    setLatency({ server: res.latency_ms, rtt });
    setValues((prev) => {
      const next = { ...prev };
      for (const [name, f] of Object.entries(res.extracted_json)) {
        if (name !== activeRef.current) next[name] = inputValue(f?.value);
      }
      return next;
    });
  }, []);

  const flush = useCallback(async () => {
    const edits = pending.current;
    pending.current = {};
    if (!Object.keys(edits).length) return;
    setSaving(true);
    const t0 = performance.now();
    try {
      const res = await api.revalidate(runId, edits);
      applyServer(res, performance.now() - t0);
    } catch (e) {
      toast("error", "Re-validation failed", (e as Error).message);
    } finally {
      setSaving(false);
    }
  }, [runId, applyServer, toast]);

  const debouncedFlush = useDebouncedCallback(flush, 220);

  const toPayload = (f: FieldSpec, raw: string): any => {
    if (f.type === "boolean") return raw === "" ? null : raw === "true";
    return raw.trim() === "" ? null : raw;
  };

  const onChange = (f: FieldSpec, raw: string, immediate = false) => {
    setValues((v) => ({ ...v, [f.name]: raw }));
    pending.current[f.name] = { ...(pending.current[f.name] || {}), value: toPayload(f, raw) };
    snapAcc.current = null;
    if (immediate) flush();
    else debouncedFlush();
  };

  const onWordClick = (word: Word, append: boolean) => {
    const name = activeRef.current;
    if (!name || !editable) return;
    const f = fieldByName[name];
    if (!f || f.type === "boolean") return;
    const current = values[name] ?? "";
    const text = append && current ? `${current} ${word.t}` : word.t;
    let bbox: number[] = [...word.b];
    if (append && snapAcc.current?.field === name) {
      const a = snapAcc.current.bbox;
      bbox = [Math.min(a[0], bbox[0]), Math.min(a[1], bbox[1]), Math.max(a[2], bbox[2]), Math.max(a[3], bbox[3])];
    }
    snapAcc.current = { field: name, bbox };
    setValues((v) => ({ ...v, [name]: text }));
    pending.current[name] = { value: toPayload(f, text), page, bbox };
    flush();
  };

  // ------------------------------------------------------------------ focus & navigation
  const focusField = useCallback((name: string) => {
    const f = fieldByName[name];
    if (f) setCollapsed((c) => (c[f.section || "Other"] ? { ...c, [f.section || "Other"]: false } : c));
    requestAnimationFrame(() => {
      inputRefs.current[name]?.focus();
      rowRefs.current[name]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
  }, [fieldByName]);

  const issueFields = useMemo(() => {
    const errs: string[] = [];
    const warns: string[] = [];
    for (const f of orderedFields) {
      const st = fieldState(f.name, extracted[f.name], results, minConf);
      if (st === "error") errs.push(f.name);
      else if (st === "warning") warns.push(f.name);
    }
    return { errs, warns, all: [...errs, ...warns] };
  }, [orderedFields, extracted, results, minConf]);

  const jumpToNextIssue = useCallback(() => {
    const list = issueFields.errs.length ? issueFields.errs : issueFields.all;
    if (!list.length) return;
    const idx = activeRef.current ? list.indexOf(activeRef.current) : -1;
    focusField(list[(idx + 1) % list.length]);
  }, [issueFields, focusField]);

  useEffect(() => {
    if (!active) return;
    const f = extracted[active];
    if (f?.page && f.bbox && f.page !== page) {
      setPage(f.page);
      return;
    }
    const id = requestAnimationFrame(() => canvasRef.current?.revealBox(active));
    return () => cancelAnimationFrame(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, page]);

  const advance = (name: string, dir: 1 | -1) => {
    const idx = orderedFields.findIndex((f) => f.name === name);
    const next = orderedFields[idx + dir];
    if (next) focusField(next.name);
    else if (dir === 1) confirmRef.current?.focus();
  };

  const onKeyDown = (e: React.KeyboardEvent, name: string) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      confirmAndNext();
    } else if (e.key === "Enter") {
      e.preventDefault();
      flush();
      advance(name, e.shiftKey ? -1 : 1);
    } else if (e.key === "Escape") {
      (e.target as HTMLElement).blur();
      setActive(null);
    }
  };

  // ------------------------------------------------------------------ confirm
  const goNext = async (skipCurrent: boolean) => {
    const next = await api.nextReview(queueId, runId).catch(() => null);
    if (next?.run_id && next.run_id !== runId) router.push(`/queues/${queueId}/review/${next.run_id}`);
    else {
      if (!skipCurrent) toast("success", "Queue clear", "All documents in this queue have been reviewed.");
      router.push(`/?queue=${queueId}`);
    }
  };

  const confirmAndNext = async () => {
    if (!run || !editable || confirming) return;
    await flush();
    setConfirming(true);
    try {
      const res = await api.confirm(runId);
      if (res.purged) {
        downloadText(`${run.filename.replace(/\.[^.]+$/, "")}.export.json`, JSON.stringify(res.export, null, 2));
        toast("success", "Confirmed, exported, and purged", "Export downloaded. Original files overwritten and signed receipt logged.");
      } else {
        toast("success", "Document confirmed and exported", run.filename);
      }
      await goNext(false);
    } catch (e) {
      if (e instanceof ApiError && e.status === 400 && e.detail?.blocking_errors) {
        setBlocking(e.detail.blocking_errors);
        setCanConfirm(false);
        toast("error", "Export locked by validation errors", e.detail.blocking_errors.join("; "));
      } else {
        toast("error", "Confirmation failed", (e as Error).message);
      }
    } finally {
      setConfirming(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault();
        confirmAndNext();
      } else if (e.key === "F8" || (e.altKey && e.key.toLowerCase() === "n")) {
        e.preventDefault();
        jumpToNextIssue();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // ------------------------------------------------------------------ derived
  const boxes: CanvasBox[] = schema.map((f) => ({
    name: f.name,
    label: f.label,
    page: extracted[f.name]?.page ?? null,
    bbox: extracted[f.name]?.bbox ?? null,
    state: fieldState(f.name, extracted[f.name], results, minConf),
  }));
  const activeState = active ? fieldState(active, extracted[active], results, minConf) : "valid";
  const docChecks = results.filter(
    (r) => !r.passed && !r.skipped && (r.source === "system" || (!r.field && !(r.fields || []).length)),
  );
  const passedChecks = results.filter((r) => r.passed && !r.skipped);
  const failedChecks = results.filter((r) => !r.passed && !r.skipped);
  const skippedChecks = results.filter((r) => r.skipped);
  const preflight = run?.preflight_json ?? {};

  if (loadError) {
    return (
      <div className="grid h-screen place-items-center bg-cf-bg text-slate-100">
        <div className="max-w-sm rounded-[3px] border border-cf-line-strong bg-cf-panel p-6 text-center">
          <CircleX className="mx-auto mb-2.5 size-7 text-err-400" />
          <p className="text-[15px] font-semibold text-cf-strong">Could not load document</p>
          <p className="mt-1 text-[12.5px] text-slate-400">{loadError}</p>
          <Link
            href={`/?queue=${queueId}`}
            className="mt-4 inline-flex items-center gap-1.5 rounded-[3px] border border-cf-outline bg-cf-input px-3.5 py-1.5 text-[12.5px] font-medium text-slate-100 hover:border-cf-outline-hover hover:bg-cf-btn-hover"
          >
            <ArrowLeft className="size-3.5" /> Return to queue
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-cf-bg text-slate-100">
      {/* Top Conforma Navy Verification Crown */}
      <header className="flex h-[52px] shrink-0 items-center gap-3 border-b border-cf-topbar-border bg-cf-topbar px-4 text-cf-topbar-text">
        <Link
          href={`/?queue=${queueId}`}
          className="inline-flex items-center gap-1.5 rounded-[3px] px-2.5 py-1 text-[13.5px] font-medium text-cf-topbar-muted transition-colors hover:bg-cf-topbar-hover hover:text-cf-topbar-text"
          tabIndex={-1}
        >
          <ArrowLeft className="size-4" />
          <span className="hidden sm:inline">Queue</span>
        </Link>

        <div className="h-4 w-px bg-cf-topbar-ctrl-border" />

        {/* Official white Conforma symbol on Conforma Navy header */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/brand/conforma-mark-white.svg" alt="Conforma" className="h-[20px] w-auto shrink-0 select-none" />

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2.5">
            <h1 className="truncate text-[15px] font-semibold text-cf-topbar-text" title={run?.filename}>
              {run?.filename ?? "Loading document..."}
            </h1>
            {run && <StatusBadge status={run.status} />}
          </div>
        </div>

        {run && (
          <span className="hidden truncate text-[12.5px] text-cf-topbar-muted lg:inline">
            {run.queue.name}, {run.page_images_json.length || 0}p
            {run.processing_ms ? `, ${(run.processing_ms / 1000).toFixed(1)}s` : ""}
            {run.retry_count ? ", self-repaired" : ""}
          </span>
        )}

        <div className="flex shrink-0 items-center gap-2">
          {progress.total > 0 && (
            <span className="tabular hidden h-[30px] items-center rounded-[3px] border border-cf-topbar-ctrl-border bg-cf-topbar-ctrl px-2.5 text-[12.5px] font-medium text-cf-topbar-text md:inline-flex">
              {progress.position || "–"} / {progress.total}
            </span>
          )}
          {editable && (
            <button
              type="button"
              tabIndex={-1}
              onClick={() => goNext(true)}
              title="Skip to next document"
              className="inline-flex h-[30px] items-center gap-1.5 rounded-[3px] border border-cf-topbar-ctrl-border bg-cf-topbar-ctrl px-3 text-[13px] font-medium text-cf-topbar-text transition-colors hover:bg-cf-topbar-hover"
            >
              <SkipForward className="size-3.5" /> Skip
            </button>
          )}
          <ThemeToggle compact />
        </div>
      </header>

      {/* Split-Screen Workbench */}
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden md:flex-row">
        {/* ======================== LEFT: Extraction Navigation Rail ======================== */}
        <aside className="flex h-[54vh] w-full shrink-0 flex-col border-b border-cf-chrome-line bg-cf-panel text-slate-100 md:h-full md:w-[448px] md:border-b-0 md:border-r">
          {/* Banded Issue Navigator Strip */}
          {run && editable && issueFields.all.length > 0 && (
            <div className="flex items-center justify-between gap-3 border-b border-cf-line bg-cf-header px-4 py-2.5 text-[13px]">
              <div className="flex items-center gap-3 font-medium">
                {issueFields.errs.length > 0 && (
                  <span className="inline-flex items-center gap-1.5 text-err-300">
                    <span className="size-2 rounded-full bg-err-500" />
                    {issueFields.errs.length} error{issueFields.errs.length > 1 ? "s" : ""}
                  </span>
                )}
                {issueFields.warns.length > 0 && (
                  <span className="inline-flex items-center gap-1.5 text-warn-300">
                    <span className="size-2 rounded-full bg-warn-400" />
                    {issueFields.warns.length} warning{issueFields.warns.length > 1 ? "s" : ""}
                  </span>
                )}
              </div>
              <button
                type="button"
                tabIndex={-1}
                onClick={jumpToNextIssue}
                className="inline-flex items-center gap-1 rounded-[3px] border border-cf-outline bg-cf-input px-2.5 py-1 text-[12.5px] font-medium text-slate-100 transition-colors hover:border-cf-outline-hover hover:bg-cf-btn-hover"
                title="Jump to next issue (F8 or Alt+N)"
              >
                Next issue <ArrowDown className="size-3.5" />
              </button>
            </div>
          )}

          {/* Scrollable Fields & Validation Results */}
          <div className="cf-scroll min-h-0 flex-1 overflow-y-auto px-3.5 pb-5 pt-3">
            {!run && (
              <div className="grid place-items-center py-24">
                <LoaderCircle className="size-6 animate-spin text-slate-500" />
              </div>
            )}

            {run && run.status === "REJECTED_PREFLIGHT" && (
              <AlertCard
                tone="error"
                icon={<Ban className="size-4" />}
                title="Rejected at pre-flight"
                body={run.status_detail ?? undefined}
                action={
                  <Button
                    size="sm"
                    variant="navy"
                    onClick={async () => {
                      await api.reprocess(run.id);
                      router.push(`/?queue=${queueId}`);
                    }}
                  >
                    <RefreshCw className="size-3.5" /> Retry
                  </Button>
                }
              />
            )}
            {run && run.status === "PURGED" && (
              <AlertCard
                tone="info"
                icon={<ShieldCheck className="size-4" />}
                title="Purged under Zero Data Retention"
                body="Original document, page scans, and extracted values were overwritten. Verify the HMAC receipt in Analytics & Audit."
              />
            )}
            {run && run.status === "EXPORTED" && (
              <AlertCard
                tone="valid"
                icon={<CheckCircle2 className="size-4" />}
                title="Confirmed and exported"
                body={run.confirmed_at ? `Confirmed ${new Date(run.confirmed_at).toLocaleString()}. Read-only.` : "Read-only record."}
              />
            )}

            {docChecks.length > 0 && (
              <div className="mb-4 space-y-2">
                {docChecks.map((r) => (
                  <AlertCard
                    key={r.rule_id}
                    tone={r.severity === "error" ? "error" : "warning"}
                    icon={<TriangleAlert className="size-4" />}
                    title={r.message}
                    body={r.automation_blocker ? "Requires human verification before export." : undefined}
                  />
                ))}
              </div>
            )}

            {run &&
              sections.map(([section, fields]) => {
                const isCollapsed = !!collapsed[section];
                const secErr = fields.filter((f) => fieldState(f.name, extracted[f.name], results, minConf) === "error").length;
                const secWarn = fields.filter((f) => fieldState(f.name, extracted[f.name], results, minConf) === "warning").length;
                return (
                  <section key={section} className="mb-4">
                    <button
                      type="button"
                      tabIndex={-1}
                      onClick={() => setCollapsed((c) => ({ ...c, [section]: !c[section] }))}
                      className="mb-2 flex w-full items-center gap-2 rounded-[3px] border border-cf-line bg-cf-header px-3 py-2 text-left transition-colors hover:border-cf-line-strong"
                    >
                      <ChevronDown className={cx("size-4 text-slate-400 transition-transform", isCollapsed && "-rotate-90")} />
                      <span className="text-[13px] font-semibold text-cf-strong">{section}</span>
                      <span className="ml-auto flex items-center gap-2 text-[12px] font-medium">
                        {secErr > 0 && <span className="text-err-300">{secErr} error{secErr > 1 ? "s" : ""}</span>}
                        {secWarn > 0 && <span className="text-warn-300">{secWarn} warning{secWarn > 1 ? "s" : ""}</span>}
                        {secErr === 0 && secWarn === 0 && <span className="text-valid-400">Valid</span>}
                      </span>
                    </button>

                    {!isCollapsed && (
                      <div className="space-y-2">
                        {fields.map((f) => (
                          <FieldCard
                            key={f.name}
                            spec={f}
                            field={extracted[f.name]}
                            results={results}
                            minConf={minConf}
                            value={values[f.name] ?? ""}
                            active={active === f.name}
                            editable={editable}
                            rowRef={(el) => {
                              rowRefs.current[f.name] = el;
                            }}
                            inputRef={(el) => {
                              inputRefs.current[f.name] = el;
                            }}
                            onFocus={() => setActive(f.name)}
                            onChange={(raw, immediate) => onChange(f, raw, immediate)}
                            onKeyDown={(e) => onKeyDown(e, f.name)}
                            onRowClick={() => focusField(f.name)}
                          />
                        ))}
                      </div>
                    )}
                  </section>
                );
              })}

            {Object.values(lookups).some((m) => m && m.match_type) && (
              <section className="mb-4">
                <p className="mb-2 px-1.5 text-[14px] font-bold text-cf-strong">Matched Master Data</p>
                <div className="space-y-2.5">
                  {Object.entries(lookups)
                    .filter(([, m]) => m && m.match_type)
                    .map(([rid, m]) => (
                      <MasterDataMatchCard
                        key={rid}
                        match={m}
                        editable={editable}
                        onPick={(key) => {
                          const f = fieldByName[m.field];
                          if (f) onChange(f, key, true);
                        }}
                      />
                    ))}
                </div>
              </section>
            )}

            {run && results.length > 0 && (
              <div className="overflow-hidden rounded-[3px] border border-cf-line bg-cf-row">
                <button
                  type="button"
                  tabIndex={-1}
                  onClick={() => setShowAllChecks((s) => !s)}
                  className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-[13px] font-medium text-slate-200 transition-colors hover:bg-cf-row-hover hover:text-cf-strong"
                >
                  <ChevronDown className={cx("size-4 shrink-0 text-slate-400 transition-transform", !showAllChecks && "-rotate-90")} />
                  <span>All validation checks</span>
                  <span className="ml-auto text-[12px] text-slate-400">
                    {passedChecks.length} passed, {failedChecks.length} failed{skippedChecks.length ? `, ${skippedChecks.length} skipped` : ""}
                  </span>
                </button>
                {showAllChecks && (
                  <ul className="divide-y divide-cf-line border-t border-cf-line px-3 py-1">
                    {results.map((r) => (
                      <li key={r.rule_id} className="flex items-start gap-2 py-2 text-[12.5px]">
                        {r.skipped ? (
                          <span className="mt-1 size-3.5 shrink-0 rounded-full border border-slate-600" />
                        ) : r.passed ? (
                          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-valid-500" />
                        ) : (
                          <CircleX className={cx("mt-0.5 size-4 shrink-0", r.severity === "error" ? "text-err-400" : "text-warn-300")} />
                        )}
                        <div className="min-w-0 flex-1">
                          <p className={cx("leading-snug", r.passed ? "text-slate-300" : "text-cf-strong")}>
                            {r.passed && !r.skipped ? humanRuleLabel(r.rule_id, r.description) : r.message || humanRuleLabel(r.rule_id, r.description)}
                          </p>
                          <p className="mt-0.5 font-mono text-[11.5px] text-slate-500">{r.rule_id}</p>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            {run && (
              <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1 px-1 text-[12px] text-slate-400">
                <span>Text: {preflight.text_layer?.source ?? "none"}</span>
                <span>Sharpness: {preflight.blur?.min_score ?? "vector PDF"}</span>
                <span className="font-mono">SHA-256 {run.sha256_hash.slice(0, 12)}</span>
              </div>
            )}
          </div>

          {/* Sticky Bottom Confirmation Dock */}
          <div className="border-t border-cf-line bg-cf-header px-4 py-3">
            {editable && !canConfirm && blocking.length > 0 && (
              <button
                type="button"
                tabIndex={-1}
                onClick={jumpToNextIssue}
                className="mb-2.5 flex w-full items-start gap-2.5 rounded-[3px] border border-err-500/45 bg-err-500/10 px-3 py-2.5 text-left text-[12.5px] text-err-200 transition-colors hover:bg-err-500/16"
              >
                <Lock className="mt-0.5 size-4 shrink-0 text-err-400" />
                <div className="min-w-0 flex-1">
                  <p className="font-semibold text-cf-strong">
                    Export locked by {blocking.length} error{blocking.length > 1 ? "s" : ""}
                  </p>
                  <p className="mt-0.5 truncate text-[12px] text-err-200" title={blocking.join("; ")}>
                    {blocking[0]}{blocking.length > 1 ? ` (+${blocking.length - 1} more)` : ""}
                  </p>
                </div>
                <span className="shrink-0 self-center rounded-[2px] border border-cf-line-strong bg-cf-input px-2.5 py-0.5 text-[12px] font-medium text-cf-strong">
                  Fix
                </span>
              </button>
            )}

            <div className="mb-2 flex items-center justify-between gap-2 text-[12px] text-slate-400">
              <span className="tabular flex items-center gap-1.5">
                {saving ? (
                  <><LoaderCircle className="size-3.5 animate-spin text-cf-400" /> Re-validating...</>
                ) : latency ? (
                  <>Validated in <span className="font-semibold text-valid-400">{latency.server.toFixed(1)} ms</span></>
                ) : (
                  <><Keyboard className="size-3.5" /> Enter next, Ctrl+Enter confirm</>
                )}
              </span>
              <span className="text-slate-500">F8 next issue</span>
            </div>

            <button
              ref={confirmRef}
              onClick={confirmAndNext}
              disabled={!editable || !canConfirm || confirming}
              className={cx(
                "flex h-[40px] w-full items-center justify-center gap-2 rounded-[3px] text-[14px] font-semibold transition-colors",
                editable && canConfirm
                  ? "bg-cf-500 text-white hover:bg-[#0e76d4] focus:outline-none focus:ring-2 focus:ring-cf-500/40"
                  : "cursor-not-allowed border border-cf-line-strong bg-cf-panel text-slate-500",
              )}
            >
              {confirming ? (
                <LoaderCircle className="size-4 animate-spin" />
              ) : !canConfirm && editable ? (
                <Lock className="size-4" />
              ) : (
                <CheckCircle2 className="size-4" />
              )}
              {run?.queue.zero_retention_mode ? "Confirm, Export & Purge" : "Confirm & Next"}
            </button>
          </div>
        </aside>

        {/* ======================== RIGHT: Document Studio Canvas ======================== */}
        {run ? (
          <DocumentCanvas
            ref={canvasRef}
            runId={runId}
            pages={run.page_images_json}
            page={page}
            onPageChange={setPage}
            boxes={boxes}
            activeField={active}
            onBoxClick={focusField}
            words={words}
            wordsSource={wordsSource}
            snapEnabled={editable && !!active && fieldByName[active]?.type !== "boolean"}
            onWordClick={onWordClick}
            placeholder={
              <div className="rounded-[3px] border border-cf-line bg-cf-panel px-7 py-8 text-center">
                <FileText className="mx-auto mb-2.5 size-8 text-slate-500" />
                <p className="text-[13.5px] font-semibold text-slate-100">
                  {run.status === "PURGED" ? "Document files were overwritten and deleted" : "No page images available"}
                </p>
                <p className="mt-1 text-[12px] text-slate-400">
                  {run.status === "PURGED"
                    ? "Inspect the cryptographic deletion receipt in Statistics."
                    : "This document could not be rendered."}
                </p>
              </div>
            }
          />
        ) : (
          <div className="cf-canvas-bg flex-1" />
        )}
      </div>

      <FieldConnector
        active={active}
        color={FIELD_STATE_META[activeState].connector}
        getFrom={() => (activeRef.current ? rowRefs.current[activeRef.current] ?? null : null)}
        getTo={() => (activeRef.current ? canvasRef.current?.boxElement(activeRef.current) ?? null : null)}
        getClip={() => canvasRef.current?.scrollContainer ?? null}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
function FieldCard({
  spec,
  field,
  results,
  minConf,
  value,
  active,
  editable,
  rowRef,
  inputRef,
  onFocus,
  onChange,
  onKeyDown,
  onRowClick,
}: {
  spec: FieldSpec;
  field: ExtractedField | undefined;
  results: RuleResult[];
  minConf: number;
  value: string;
  active: boolean;
  editable: boolean;
  rowRef: (el: HTMLDivElement | null) => void;
  inputRef: (el: HTMLInputElement | HTMLSelectElement | null) => void;
  onFocus: () => void;
  onChange: (raw: string, immediate?: boolean) => void;
  onKeyDown: (e: React.KeyboardEvent) => void;
  onRowClick: () => void;
}) {
  const state = fieldState(spec.name, field, results, minConf);
  const issues = fieldIssues(spec.name, results);
  const conf = field?.confidence;
  const meta = FIELD_STATE_META[state];
  const isCode = CODE_FIELD_RE.test(spec.name);

  const borderCls = active
    ? state === "error"
      ? "border-err-500 border-l-[3px] border-l-err-500"
      : state === "warning"
        ? "border-warn-400 border-l-[3px] border-l-warn-400"
        : "border-cf-500 border-l-[3px] border-l-cf-500"
    : state === "error"
      ? "border-err-500/45 border-l-[3px] border-l-err-500"
      : state === "warning"
        ? "border-warn-400/40 border-l-[3px] border-l-warn-400"
        : state === "valid"
          ? "border-cf-line border-l-[3px] border-l-valid-500 hover:border-cf-line-strong hover:border-l-valid-500"
          : "border-cf-line border-l-[3px] border-l-slate-500 hover:border-cf-line-strong";

  const fieldInputCls = cx(
    "mt-1.5 w-full rounded-[3px] border bg-cf-input px-3 py-2 text-[14px] text-slate-100 placeholder:text-slate-500 transition-colors focus:outline-none disabled:cursor-default disabled:opacity-75",
    active
      ? "border-cf-500"
      : state === "error"
        ? "border-err-500/50"
        : state === "warning"
          ? "border-warn-400/40"
          : "border-cf-line-strong",
    spec.type === "number" && "tabular font-medium",
    isCode && "font-mono text-[13px]",
  );

  return (
    <div
      ref={rowRef}
      onMouseDown={(e) => {
        if (!(e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement)) {
          e.preventDefault();
          onRowClick();
        }
      }}
      className={cx(
        "cursor-text rounded-[3px] border px-3 py-2 transition-colors",
        active ? "bg-cf-elevated" : "bg-cf-row hover:bg-cf-row-hover",
        borderCls,
      )}
    >
      <div className="flex items-center gap-2">
        <span className={cx("size-2.5 shrink-0 rounded-full", meta.dot)} />
        <label className="truncate text-[13.5px] font-semibold text-cf-strong">{spec.label}</label>
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          {field?.source === "human" && (
            <span className="rounded-[3px] border border-cf-line-strong bg-cf-pill px-2 py-[1px] text-[11.5px] font-semibold text-cf-strong">
              Edited
            </span>
          )}
          {field?.source === "repair" && (
            <span className="rounded-[3px] border border-info-300/35 bg-info-500/15 px-2 py-[1px] text-[11.5px] font-semibold text-info-200">
              Re-checked
            </span>
          )}
          {field?.source !== "human" &&
            conf !== null &&
            conf !== undefined &&
            field?.value !== null &&
            field?.value !== undefined && (
              <span
                className={cx(
                  "tabular rounded-[3px] px-2 py-[1px] text-[12px] font-bold",
                  conf >= minConf ? "bg-valid-500/15 text-valid-300" : "bg-warn-400/15 text-warn-200",
                )}
                title={`Extraction confidence: ${Math.round(conf * 100)}%`}
              >
                {Math.round(conf * 100)}%
              </span>
            )}
          {!field?.bbox && field?.value !== null && field?.value !== undefined && spec.type !== "boolean" && (
            <span className="text-[11.5px] text-slate-400" title="Not grounded to a word box on the page">
              Unlocated
            </span>
          )}
        </span>
      </div>

      {spec.type === "boolean" ? (
        <select
          ref={inputRef}
          value={value}
          disabled={!editable}
          onFocus={onFocus}
          onKeyDown={onKeyDown}
          onChange={(e) => onChange(e.target.value, true)}
          className={cx(fieldInputCls, "h-[34px]")}
        >
          <option value="" className="bg-cf-panel">Not determined</option>
          <option value="true" className="bg-cf-panel">Yes</option>
          <option value="false" className="bg-cf-panel">No</option>
        </select>
      ) : (
        <input
          ref={inputRef}
          value={value}
          disabled={!editable}
          onFocus={onFocus}
          onKeyDown={onKeyDown}
          onChange={(e) => onChange(e.target.value)}
          placeholder="Empty"
          spellCheck={false}
          autoComplete="off"
          inputMode={spec.type === "number" ? "decimal" : undefined}
          className={fieldInputCls}
        />
      )}

      {active && field?.evidence_quote && (
        <p className="mt-2 truncate text-[12.5px] text-slate-400" title={`Evidence: “${field.evidence_quote}”`}>
          Source{field.page ? ` p.${field.page}` : ""}: <span className="text-slate-100">“{field.evidence_quote}”</span>
          {field.grounding_score ? ` (${field.grounding_score}% match)` : ""}
        </p>
      )}

      {issues.length > 0 && (
        <ul className="mt-2 space-y-1">
          {issues.map((r) => (
            <li
              key={r.rule_id}
              className={cx(
                "flex items-start gap-2 text-[12.5px] leading-snug",
                r.severity === "error" ? "text-err-200" : r.severity === "warning" ? "text-warn-200" : "text-info-200",
              )}
            >
              <span className="mt-[5px] size-1.5 shrink-0 rounded-full bg-current" />
              <span>
                {r.message}
                {r.automation_blocker && r.severity !== "error" ? " (requires review)" : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function MasterDataMatchCard({
  match,
  editable,
  onPick,
}: {
  match: LookupMatch;
  editable: boolean;
  onPick: (key: string) => void;
}) {
  const isFirstRow = match.mode === "first_row";
  const badge = isFirstRow
    ? match.passed
      ? { text: "Row 1 matched", cls: "border-valid-400/35 bg-valid-400/18 text-valid-300" }
      : { text: "Row 1 mismatch", cls: "border-err-400/40 bg-err-500/20 text-err-200" }
    : ({
        exact: { text: "Exact match", cls: "border-valid-400/35 bg-valid-400/18 text-valid-300" },
        fuzzy: { text: `Fuzzy ${match.score ?? ""}%`, cls: "border-warn-400/35 bg-warn-400/18 text-warn-200" },
        ambiguous: { text: "Multiple matches", cls: "border-warn-400/35 bg-warn-400/18 text-warn-200" },
        none: { text: "Not found", cls: "border-err-400/40 bg-err-500/20 text-err-200" },
      }[match.match_type] ?? { text: match.match_type, cls: "border-cf-line-strong bg-cf-pill text-slate-200" });

  const entries = Object.entries(match.row ?? {})
    .filter(([, v]) => v !== null && v !== "")
    .slice(0, 7);

  return (
    <div className="overflow-hidden rounded-[3px] border border-cf-line bg-cf-row">
      {match.stale && (
        <div className="flex items-center gap-1.5 border-b border-warn-400/25 bg-warn-400/12 px-3 py-1.5 text-[11.5px] font-medium text-warn-200">
          <TriangleAlert className="size-3.5 shrink-0" />
          “{match.dataset_name}” was updated {Math.floor(match.days_since_update)} days ago
        </div>
      )}
      <div className="flex items-center gap-2 px-3.5 py-2.5">
        <Database className="size-4 shrink-0 text-slate-400" />
        <span className="font-mono text-[13px] font-semibold text-cf-strong">{match.dataset_name}</span>
        <span className="text-[12px] text-slate-400">{isFirstRow ? "row 1 compare" : `by ${match.field}`}</span>
        <span className={cx("ml-auto rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium", badge.cls)}>
          {badge.text}
        </span>
      </div>
      {isFirstRow && match.comparisons && match.comparisons.length > 0 ? (
        <ul className="divide-y divide-cf-line border-t border-cf-line px-3.5 py-1.5 text-[12.5px]">
          {match.comparisons.map((c, idx) => (
            <li key={`${c.field}-${c.column}-${idx}`} className="flex items-start gap-2 py-1.5">
              {c.passed ? (
                <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-valid-500" />
              ) : (
                <CircleX className="mt-0.5 size-3.5 shrink-0 text-err-400" />
              )}
              <div className="min-w-0 flex-1">
                <p className={cx("leading-snug", c.passed ? "text-slate-200" : "font-medium text-err-200")}>
                  {c.field_label} ({formatValue(c.extracted)}) {c.operator} {c.column} ({formatValue(c.expected)})
                </p>
                {!c.passed && c.reason && <p className="mt-0.5 text-[11.5px] text-slate-400">{c.reason}</p>}
              </div>
            </li>
          ))}
        </ul>
      ) : match.row ? (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 border-t border-cf-line px-3.5 py-2.5 text-[12.5px]">
          {entries.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="truncate text-slate-400">{k}</dt>
              <dd className="tabular truncate font-medium text-slate-100">{formatValue(v)}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="border-t border-cf-line px-3 py-2 text-[11.5px] text-slate-300">
          No matching record for “{match.query}”.
        </p>
      )}
      {match.compare && (
        <p
          className={cx(
            "border-t border-cf-line px-3 py-1.5 text-[11.5px] font-medium",
            match.passed ? "text-valid-400" : "text-err-300",
          )}
        >
          {match.compare.field} ({formatValue(match.compare.left)}) {match.compare.operator} {match.compare.column} (
          {formatValue(match.compare.right)})
          {match.compare.tolerance ? ` ±${match.compare.tolerance}` : ""}: {match.passed ? "Passed" : "Violated"}
        </p>
      )}
      {!match.row && match.candidates.length > 0 && (
        <div className="border-t border-cf-line px-3 py-2">
          <p className="mb-1.5 text-[11px] font-medium text-slate-400">Closest records (click to apply)</p>
          <div className="space-y-1">
            {match.candidates.slice(0, 5).map((c) => (
              <button
                key={c.key}
                type="button"
                tabIndex={-1}
                disabled={!editable}
                onClick={() => onPick(c.key)}
                className="flex w-full items-center justify-between rounded-[3px] bg-cf-panel px-2 py-1 text-left text-[11.5px] text-slate-100 transition-colors hover:bg-cf-hover disabled:opacity-50"
              >
                <span className="truncate font-mono">{c.key}</span>
                <span className="tabular font-medium text-slate-400">{c.score}%</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function AlertCard({
  tone,
  icon,
  title,
  body,
  action,
}: {
  tone: "error" | "warning" | "info" | "valid";
  icon: React.ReactNode;
  title: string;
  body?: string;
  action?: React.ReactNode;
}) {
  const cls = {
    error: "border-err-500/45 border-l-[3px] border-l-err-500 bg-err-500/10 text-err-100",
    warning: "border-warn-400/40 border-l-[3px] border-l-warn-400 bg-warn-400/10 text-warn-100",
    info: "border-cf-500/40 border-l-[3px] border-l-cf-500 bg-cf-active/45 text-info-200",
    valid: "border-valid-500/40 border-l-[3px] border-l-valid-500 bg-valid-500/10 text-valid-300",
  }[tone];
  return (
    <div className={cx("mb-2.5 flex items-start gap-2.5 rounded-[3px] border px-3.5 py-2.5", cls)}>
      <span className="mt-0.5 shrink-0">{icon}</span>
      <div className="min-w-0 flex-1">
        <p className="text-[13px] font-semibold leading-snug text-cf-strong">{title}</p>
        {body && <p className="mt-0.5 text-[12.5px] text-slate-300">{body}</p>}
      </div>
      {action}
    </div>
  );
}
