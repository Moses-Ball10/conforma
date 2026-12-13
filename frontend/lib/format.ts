import type { ExtractedField, FieldSpec, RuleResult, RunStatus } from "./types";

export const SECTION_ORDER = ["Basic Information", "Amounts & Tax", "Vendor & Compliance", "Logistics"];

export function cx(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(" ");
}

export function relativeTime(iso: string): string {
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 45) return "just now";
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  const days = Math.round(diff / 86400);
  if (days === 1) return "yesterday";
  return `${days}d ago`;
}

export function daysAgoLabel(days: number): string {
  if (days < 1 / 24) return "just now";
  if (days < 1) return `${Math.max(1, Math.round(days * 24))}h ago`;
  const d = Math.floor(days);
  return `${d} day${d === 1 ? "" : "s"} ago`;
}

export function formatValue(value: any, type?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  if (type === "boolean" || typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    return value.toLocaleString("fr-FR", {
      minimumFractionDigits: Number.isInteger(value) ? 0 : 2,
      maximumFractionDigits: 2,
    });
  }
  return String(value);
}

export function inputValue(value: any): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

/**
 * Exact reference status pill styling: neutral dark graphite capsule (#343538)
 * with crisp small colored dot / hollow ring / blue spinner.
 */
export const STATUS_META: Record<
  RunStatus,
  { label: string; cls: string; dot: string }
> = {
  IMPORTING: {
    label: "Importing",
    cls: "bg-cf-pill/75 text-slate-300",
    dot: "bg-cf-500",
  },
  NEEDS_REVIEW: {
    label: "To review",
    cls: "bg-cf-pill text-slate-100",
    dot: "bg-cf-500",
  },
  APPROVED: {
    label: "Confirmed",
    cls: "bg-cf-pill text-slate-100",
    dot: "border-[1.5px] border-slate-300 bg-transparent",
  },
  EXPORTED: {
    label: "Exported",
    cls: "bg-cf-pill text-slate-100",
    dot: "bg-valid-500",
  },
  PURGED: {
    label: "Purged",
    cls: "bg-cf-pill/70 text-slate-400",
    dot: "border-[1.5px] border-slate-500 bg-transparent",
  },
  REJECTED_PREFLIGHT: {
    label: "Rejected",
    cls: "bg-cf-pill text-err-200",
    dot: "bg-err-500",
  },
};

export type FieldState = "valid" | "warning" | "error" | "empty";

export function fieldIssues(name: string, results: RuleResult[]): RuleResult[] {
  return results.filter((r) => !r.passed && !r.skipped && (r.field === name || (r.fields || []).includes(name)));
}

export function fieldState(
  name: string,
  field: ExtractedField | undefined,
  results: RuleResult[],
  minConf: number,
): FieldState {
  const issues = fieldIssues(name, results);
  if (issues.some((r) => r.severity === "error")) return "error";
  const lowConf =
    field &&
    field.source !== "human" &&
    field.confidence !== null &&
    field.confidence !== undefined &&
    field.value !== null &&
    field.value !== undefined &&
    field.confidence < minConf;
  if (issues.some((r) => r.severity === "warning") || lowConf) return "warning";
  if (!field || field.value === null || field.value === undefined || field.value === "") return "empty";
  return "valid";
}

export const FIELD_STATE_META: Record<
  FieldState,
  {
    dot: string;
    stroke: string;
    fill: string;
    activeStroke: string;
    activeFill: string;
    connector: string;
    tagCls: string;
  }
> = {
  valid: {
    dot: "bg-valid-500",
    stroke: "#28b45c",
    fill: "rgba(40, 180, 92, 0.11)",
    activeStroke: "#0067c3",
    activeFill: "rgba(0, 103, 195, 0.16)",
    connector: "#0067c3",
    tagCls: "bg-cf-500 text-white",
  },
  warning: {
    dot: "bg-warn-400",
    stroke: "#e09b19",
    fill: "rgba(224, 155, 25, 0.14)",
    activeStroke: "#e09b19",
    activeFill: "rgba(224, 155, 25, 0.22)",
    connector: "#e09b19",
    tagCls: "bg-warn-400 text-[#151518]",
  },
  error: {
    dot: "bg-err-500",
    stroke: "#d94848",
    fill: "rgba(217, 72, 72, 0.14)",
    activeStroke: "#d94848",
    activeFill: "rgba(217, 72, 72, 0.22)",
    connector: "#e55858",
    tagCls: "bg-err-500 text-white",
  },
  empty: {
    dot: "bg-slate-500",
    stroke: "#6b6f78",
    fill: "rgba(107, 111, 120, 0.10)",
    activeStroke: "#0067c3",
    activeFill: "rgba(0, 103, 195, 0.16)",
    connector: "#0067c3",
    tagCls: "bg-cf-500 text-white",
  },
};

export function humanRuleLabel(ruleId: string, description?: string | null): string {
  if (description && description !== ruleId) return description;
  switch (ruleId) {
    case "system:duplicate":
      return "Duplicate document upload";
    case "system:tamper":
      return "Edited PDF metadata detected";
    case "system:blur":
      return "Scan too blurry to read reliably";
    case "confidence:*":
      return "Field below confidence threshold";
    default:
      if (ruleId.startsWith("confidence:")) return `Low confidence on ${ruleId.slice(11).replace(/_/g, " ")}`;
      if (ruleId.startsWith("system:")) return ruleId.slice(7).replace(/_/g, " ");
      return description || ruleId.replace(/_/g, " ");
  }
}

export function groupBySection(schema: FieldSpec[]): [string, FieldSpec[]][] {
  const groups = new Map<string, FieldSpec[]>();
  for (const f of schema) {
    const key = f.section || "Other";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(f);
  }
  return [...groups.entries()].sort((a, b) => {
    const ia = SECTION_ORDER.indexOf(a[0]);
    const ib = SECTION_ORDER.indexOf(b[0]);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
}

export function snakeCase(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .replace(/^(\d)/, "f_$1")
    .slice(0, 62);
}
