"use client";

import { BarChart3, CheckCircle2, CircleX, Copy, Download, LoaderCircle, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Button, Card, CardHeader, Modal, PageHeader, SeverityBadge } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { cx, humanRuleLabel, relativeTime } from "@/lib/format";
import { usePolling } from "@/lib/hooks";
import type { AuditLog, Stats } from "@/lib/types";

const ACTIONS = [
  "UPLOADED",
  "PREFLIGHT_REJECTED",
  "EXTRACTED",
  "EXTRACTION_FAILED",
  "REPAIRED",
  "FIELD_EDITED",
  "CONFIRMED",
  "EXPORTED",
  "PURGED",
];

const ACTION_META: Record<string, { label: string; dot: string; text: string }> = {
  UPLOADED: { label: "Uploaded", dot: "border-[1.5px] border-slate-400 bg-transparent", text: "text-slate-200" },
  PREFLIGHT_REJECTED: { label: "Rejected", dot: "bg-err-500", text: "text-err-300" },
  EXTRACTED: { label: "Extracted", dot: "bg-cf-500", text: "text-slate-100" },
  EXTRACTION_FAILED: { label: "Read failed", dot: "bg-err-500", text: "text-err-300" },
  REPAIRED: { label: "Re-checked", dot: "bg-cf-400", text: "text-slate-100" },
  FIELD_EDITED: { label: "Edited", dot: "bg-warn-400", text: "text-warn-300" },
  CONFIRMED: { label: "Confirmed", dot: "border-[1.5px] border-valid-500 bg-transparent", text: "text-valid-400" },
  EXPORTED: { label: "Exported", dot: "bg-valid-500", text: "text-slate-100" },
  PURGED: { label: "Purged", dot: "border-[1.5px] border-slate-500 bg-transparent", text: "text-slate-300" },
};

function summary(log: AuditLog): string {
  const d = log.details_json || {};
  switch (log.action) {
    case "UPLOADED": {
      const kb = Math.round((d.size_bytes ?? 0) / 1024);
      return `${d.content_type ?? "file"}, ${kb} KB${d.duplicate_of ? " (duplicate)" : ""}`;
    }
    case "EXTRACTED": {
      const sec = ((d.extract_ms ?? 0) / 1000).toFixed(1);
      return `${d.fields_found}/${d.fields_total} fields (${d.fields_grounded} grounded), ${sec} s via ${d.model ?? "local model"}`;
    }
    case "EXTRACTION_FAILED":
      return d.error ?? "Extraction failed";
    case "REPAIRED": {
      const checked = (d.fields_rechecked ?? []).join(", ") || "none";
      const changed = (d.changed_fields ?? []).join(", ") || "no changes";
      return `Re-checked ${checked}; updated ${changed}`;
    }
    case "FIELD_EDITED":
      return `Edited ${(d.fields ?? []).join(", ")}`;
    case "CONFIRMED":
      return `${d.edited_fields ?? 0} edited field${d.edited_fields === 1 ? "" : "s"}, ${d.warnings ?? 0} warning${d.warnings === 1 ? "" : "s"}`;
    case "EXPORTED":
      return `${(d.formats ?? []).map((f: string) => f.toUpperCase()).join(" + ")}, ${d.stored ? "saved locally" : "streamed without retention"}`;
    case "PURGED": {
      const rawReason = String(d.reason ?? "purged").replace(/_/g, " ");
      const reason = rawReason.charAt(0).toUpperCase() + rawReason.slice(1);
      const kb = Math.round((d.bytes_deleted ?? 0) / 1024);
      const rid = String(d.receipt_id ?? "").slice(0, 8);
      return `${reason}, ${d.objects_count ?? 0} files (${kb} KB) overwritten, receipt ${rid}`;
    }
    case "PREFLIGHT_REJECTED":
      return d.reason === "blur" ? `Sharpness ${d.min_score} below threshold ${d.threshold}` : String(d.reason ?? "Rejected");
    default:
      return "";
  }
}

export function StatsView({ queueId }: { queueId: string }) {
  const toast = useToast();
  const [action, setAction] = useState("");
  const { data: stats } = usePolling<Stats>(() => api.stats(queueId), [queueId], () => 15000);
  const { data: logs } = usePolling<AuditLog[]>(
    () => api.audit(queueId, action || undefined, 300),
    [queueId, action],
    () => 15000,
  );
  const [receipt, setReceipt] = useState<AuditLog | null>(null);
  const [verify, setVerify] = useState<boolean | null>(null);
  const [verifying, setVerifying] = useState(false);

  if (!stats) {
    return (
      <div className="grid place-items-center py-24">
        <LoaderCircle className="size-6 animate-spin text-slate-500" />
      </div>
    );
  }

  const maxFail = Math.max(1, ...stats.top_failing_rules.map((r) => r.count));
  const metrics = [
    {
      label: "Documents processed",
      value: stats.processed.toLocaleString(),
      sub: `${stats.totals.NEEDS_REVIEW ?? 0} awaiting review`,
    },
    {
      label: "Straight-through rate",
      value: `${(stats.straight_through_rate * 100).toFixed(0)}%`,
      sub: `${stats.straight_through} valid without edits`,
      validAccent: true,
    },
    {
      label: "Average processing time",
      value: stats.avg_processing_ms ? `${(stats.avg_processing_ms / 1000).toFixed(1)} s` : "—",
      sub: "Pre-flight, extraction, validation",
    },
    {
      label: "Field corrections",
      value: stats.corrections_total.toLocaleString(),
      sub: "Manual edits during review",
    },
    {
      label: "Files purged",
      value: (stats.totals.PURGED ?? 0).toLocaleString(),
      sub: `${stats.totals.REJECTED_PREFLIGHT ?? 0} rejected at pre-flight`,
    },
  ];

  const rd = receipt?.details_json ?? {};
  const da = (v: number) => `${Math.round(v).toLocaleString("fr-FR")} DA`;

  return (
    <div>
      <PageHeader
        icon={<BarChart3 className="size-4" />}
        title="Statistics & Audit Trail"
        subtitle="Straight-through accuracy, recurring rule triggers, and cryptographic deletion receipts."
      />

      <div className="mx-auto max-w-[1440px] space-y-5 px-6 py-5 pb-12 lg:px-7">
      {/* G50 headline: TVA held back before it reaches the monthly declaration */}
      {stats.tva_at_risk_da !== null && (
        <div className="cf-card-depth flex flex-col gap-3 rounded-[3px] border border-cf-line bg-cf-row px-5 py-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="text-[13px] font-medium text-slate-400">TVA held back before the G50</p>
            <p className="tabular mt-1.5 text-[34px] font-bold leading-none tracking-[-0.02em] text-cf-strong">
              {da(stats.tva_at_risk_da)}
            </p>
            <p className="mt-1.5 text-[12.5px] text-slate-500">
              {stats.tva_at_risk_documents} of {stats.tva_documents} invoices arrived with a NIF, RC, supplier or TVA
              problem, so their TVA was not passed on until a person fixed it.
            </p>
          </div>
          <p className="text-[12.5px] text-slate-500 sm:text-right">{da(stats.tva_checked_da ?? 0)} of TVA read in total</p>
        </div>
      )}

      {/* Unified KPI Strip */}
      <div className="cf-card-depth grid grid-cols-2 divide-y divide-cf-line overflow-hidden rounded-[3px] border border-cf-line bg-cf-row sm:grid-cols-3 lg:grid-cols-5 lg:divide-x lg:divide-y-0">
        {metrics.map((m) => (
          <div key={m.label} className="px-5 py-4">
            <p className="text-[13px] font-medium text-slate-400">{m.label}</p>
            <p
              className={cx(
                "tabular mt-1.5 text-[28px] font-bold leading-none tracking-[-0.02em]",
                m.validAccent ? "text-valid-400" : "text-cf-strong",
              )}
            >
              {m.value}
            </p>
            <p className="mt-1.5 text-[12.5px] text-slate-500">{m.sub}</p>
          </div>
        ))}
      </div>

      {/* Failing Rules + Per-Field Accuracy */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader title="Most frequent issues" subtitle="Validation checks triggered across the latest 2,000 runs." />
          <div className="divide-y divide-cf-line px-5 py-1.5">
            {stats.top_failing_rules.map((r) => {
              const label = humanRuleLabel(r.rule_id, r.description);
              const showCode = label.toLowerCase() !== r.rule_id.toLowerCase();
              return (
                <div key={r.rule_id} className="py-3">
                  <div className="mb-2 flex items-center gap-2.5 text-[13.5px]">
                    <SeverityBadge severity={r.severity} />
                    <span className="min-w-0 flex-1 truncate font-medium text-slate-100" title={label}>
                      {label}
                    </span>
                    {showCode && <span className="hidden font-mono text-[12px] text-slate-500 sm:inline">{r.rule_id}</span>}
                    <span className="tabular w-8 text-right font-semibold text-cf-strong">{r.count}</span>
                  </div>
                  <div className="h-[6px] w-full overflow-hidden rounded-[2px] bg-cf-bg">
                    <div
                      className={cx(
                        "h-[6px] rounded-[2px]",
                        r.severity === "error" ? "bg-err-500" : r.severity === "warning" ? "bg-warn-400" : "bg-cf-500",
                      )}
                      style={{ width: `${(r.count / maxFail) * 100}%` }}
                    />
                  </div>
                </div>
              );
            })}
            {!stats.top_failing_rules.length && (
              <p className="py-8 text-center text-[13.5px] text-slate-400">No rule failures recorded yet.</p>
            )}
          </div>
        </Card>

        <Card>
          <CardHeader title="Field extraction accuracy" subtitle="Share of confirmed documents accepted without manual edits." />
          <div className="divide-y divide-cf-line px-5 py-1.5">
            {stats.field_accuracy.map((f) => (
              <div key={f.field} className="flex items-center gap-3 py-2.5 text-[13.5px]">
                <span className="w-40 shrink-0 truncate font-medium text-slate-200">{f.label || f.field}</span>
                <div className="h-[6px] flex-1 overflow-hidden rounded-[2px] bg-cf-bg">
                  {f.accuracy !== null && (
                    <div
                      className={cx(
                        "h-[6px] rounded-[2px]",
                        f.accuracy >= 0.95 ? "bg-valid-500" : f.accuracy >= 0.8 ? "bg-warn-400" : "bg-err-500",
                      )}
                      style={{ width: `${f.accuracy * 100}%` }}
                    />
                  )}
                </div>
                <span
                  className={cx(
                    "tabular w-12 text-right font-semibold",
                    f.accuracy !== null && f.accuracy < 0.8
                      ? "text-err-300"
                      : f.accuracy !== null && f.accuracy >= 0.95
                        ? "text-valid-400"
                        : "text-cf-strong",
                  )}
                >
                  {f.accuracy === null ? "—" : `${(f.accuracy * 100).toFixed(0)}%`}
                </span>
                <span className="tabular w-24 text-right text-[12.5px] text-slate-400">
                  {f.corrections}/{f.confirmed_documents} edited
                </span>
              </div>
            ))}
            {!stats.field_accuracy.length && (
              <p className="py-8 text-center text-[13.5px] text-slate-400">
                Confirm at least one document to compute per-field accuracy.
              </p>
            )}
          </div>
        </Card>
      </div>

      {/* Audit Register */}
      <Card className="overflow-hidden">
        <CardHeader
          title="Sanitized audit log"
          subtitle="Logs operational metadata only, never document values. Deletion receipts are HMAC-signed."
          actions={
            <>
              <select
                aria-label="Filter audit events"
                value={action}
                onChange={(e) => setAction(e.target.value)}
                className="h-[33px] rounded-[3px] border border-cf-line-strong bg-cf-input px-3 text-[13px] font-medium text-slate-100 focus:border-cf-500"
              >
                <option value="" className="bg-cf-panel">All events</option>
                {ACTIONS.map((a) => (
                  <option key={a} value={a} className="bg-cf-panel">
                    {ACTION_META[a]?.label ?? a}
                  </option>
                ))}
              </select>
              <a href={api.auditCsvUrl(queueId)}>
                <Button size="sm" variant="secondary">
                  <Download className="size-3.5" /> Export CSV
                </Button>
              </a>
            </>
          }
        />

        <div className="cf-scroll max-h-[540px] overflow-auto">
          <table className="w-full text-[13.5px]">
            <thead className="sticky top-0 bg-cf-well">
              <tr className="border-b border-cf-line text-left text-[12.5px] font-semibold text-slate-400">
                <th className="py-2.5 pl-5 pr-3">When</th>
                <th className="px-3 py-2.5">Event</th>
                <th className="px-3 py-2.5">Run ID</th>
                <th className="px-3 py-2.5">Summary</th>
                <th className="py-2.5 pl-3 pr-5 text-right"><span className="sr-only">Receipt</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-cf-line">
              {logs?.map((l) => {
                const meta = ACTION_META[l.action] ?? {
                  label: l.action,
                  dot: "bg-slate-400",
                  text: "text-slate-200",
                };
                return (
                  <tr key={l.id} className="transition-colors hover:bg-cf-row-hover">
                    <td
                      className="whitespace-nowrap py-2.5 pl-5 pr-3 text-[13px] text-slate-400"
                      title={new Date(l.created_at).toLocaleString()}
                    >
                      {relativeTime(l.created_at)}
                    </td>
                    <td className="px-3 py-2.5">
                      <span
                        className={cx(
                          "inline-flex items-center gap-1.5 rounded-full bg-cf-pill px-2.5 py-[3px] text-[12px] font-medium whitespace-nowrap",
                          meta.text,
                        )}
                      >
                        <span className={cx("size-[7px] shrink-0 rounded-full", meta.dot)} />
                        {meta.label}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[12.5px] text-slate-400">{l.run_id?.slice(0, 8) ?? "—"}</td>
                    <td className="max-w-xl truncate px-3 py-2.5 text-[13.5px] text-slate-200" title={summary(l)}>
                      {summary(l)}
                    </td>
                    <td className="py-2.5 pl-3 pr-5 text-right">
                      {l.action === "PURGED" && (
                        <Button
                          size="sm"
                          variant="secondary"
                          className="h-[29px] px-2.5 text-[12.5px]"
                          onClick={() => {
                            setReceipt(l);
                            setVerify(null);
                          }}
                        >
                          <ShieldCheck className="size-3.5 text-valid-500" /> Receipt
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {logs && !logs.length && (
            <p className="py-10 text-center text-[13.5px] text-slate-400">No audit entries recorded yet.</p>
          )}
        </div>
      </Card>

      {/* Signed Deletion Receipt Modal */}
      <Modal
        open={!!receipt}
        onClose={() => setReceipt(null)}
        wide
        title="Cryptographic deletion receipt"
        subtitle="Signed proof that the original document, page images, and extracted values were overwritten."
        footer={
          <>
            {verify !== null && (
              <span
                className={cx(
                  "mr-auto inline-flex items-center gap-1.5 text-[12.5px] font-semibold",
                  verify ? "text-valid-400" : "text-err-300",
                )}
              >
                {verify ? <CheckCircle2 className="size-4" /> : <CircleX className="size-4" />}
                {verify ? "HMAC signature valid and untampered" : "Signature verification failed"}
              </span>
            )}
            <Button
              variant="secondary"
              onClick={() => {
                if (!receipt) return;
                navigator.clipboard.writeText(JSON.stringify(receipt.details_json, null, 2));
                toast("info", "Receipt JSON copied");
              }}
            >
              <Copy className="size-3.5" /> Copy JSON
            </Button>
            <Button
              loading={verifying}
              variant={verify === true ? "valid" : "primary"}
              onClick={async () => {
                if (!receipt) return;
                setVerifying(true);
                try {
                  setVerify((await api.verifyReceipt(receipt.id)).valid);
                } finally {
                  setVerifying(false);
                }
              }}
            >
              <ShieldCheck className="size-4" /> Verify signature
            </Button>
          </>
        }
      >
        {receipt && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-4 rounded-[3px] border border-cf-line bg-cf-well px-4 py-3.5">
              <dl className="grid flex-1 grid-cols-2 gap-x-6 gap-y-2 text-[12.5px] sm:grid-cols-4">
                <div>
                  <dt className="text-[11px] font-medium text-slate-400">Receipt ID</dt>
                  <dd className="mt-0.5 font-mono text-[12px] font-semibold text-cf-strong">
                    {String(rd.receipt_id ?? "—").slice(0, 14)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] font-medium text-slate-400">Reason</dt>
                  <dd className="mt-0.5 font-medium capitalize text-cf-strong">
                    {String(rd.reason ?? "—").replace(/_/g, " ")}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] font-medium text-slate-400">Files overwritten</dt>
                  <dd className="tabular mt-0.5 font-semibold text-cf-strong">
                    {rd.objects_count ?? 0} ({Math.round((rd.bytes_deleted ?? 0) / 1024)} KB)
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] font-medium text-slate-400">Timestamp</dt>
                  <dd className="tabular mt-0.5 text-slate-200">
                    {new Date(receipt.created_at).toLocaleString()}
                  </dd>
                </div>
              </dl>

              {verify !== null && (
                <div
                  className={cx(
                    "inline-flex items-center gap-1.5 rounded-[3px] border px-2.5 py-1 text-[12px] font-semibold",
                    verify
                      ? "border-valid-500/45 bg-cf-row text-valid-400"
                      : "border-err-500/45 bg-cf-row text-err-300",
                  )}
                >
                  {verify ? <CheckCircle2 className="size-3.5" /> : <CircleX className="size-3.5" />}
                  {verify ? "Signature Valid" : "Signature Invalid"}
                </div>
              )}
            </div>

            <div>
              <p className="mb-1.5 text-[11.5px] font-medium text-slate-400">Signed JSON payload</p>
              <pre className="cf-scroll max-h-[48vh] overflow-auto rounded-[3px] border border-cf-line bg-cf-well p-3.5 font-mono text-[11.5px] leading-relaxed text-slate-200">
                {JSON.stringify(receipt.details_json, null, 2)}
              </pre>
            </div>
          </div>
        )}
      </Modal>
      </div>
    </div>
  );
}
