"use client";

import {
  ArrowDown,
  ArrowUp,
  LoaderCircle,
  Pencil,
  Plus,
  RotateCcw,
  Save,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useShell } from "@/components/AppShell";
import { Button, Card, CardHeader, PageHeader, Toggle } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import { cx, SECTION_ORDER, snakeCase } from "@/lib/format";
import type { Dataset, FieldSpec, Queue, RuleSpec } from "@/lib/types";
import { RULE_TYPES, RuleEditor } from "./RuleEditor";

const SECTIONS = [...SECTION_ORDER, "Line Items", "Other"];

export function ConfigView({ queueId }: { queueId: string }) {
  const toast = useToast();
  const { refreshQueues } = useShell();
  const [queue, setQueue] = useState<Queue | null>(null);
  const [schema, setSchema] = useState<FieldSpec[]>([]);
  const [rules, setRules] = useState<RuleSpec[]>([]);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [editor, setEditor] = useState<{ open: boolean; rule: RuleSpec | null; index: number | null }>({
    open: false,
    rule: null,
    index: null,
  });

  const applyQueue = useCallback((q: Queue) => {
    setQueue(q);
    setSchema(q.schema_json);
    setRules(q.rules_json.filter((r) => (r.type as string) !== "semantic"));
    setDirty(false);
    setErrors([]);
  }, []);

  const load = useCallback(async () => {
    const q = await api.queue(queueId);
    applyQueue(q);
  }, [queueId, applyQueue]);

  useEffect(() => {
    load().catch((e) => toast("error", "Could not load schema and rules", (e as Error).message));
    api.datasets(queueId).then(setDatasets).catch(() => undefined);
  }, [queueId, load, toast]);

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const touch = () => setDirty(true);

  const save = async () => {
    setSaving(true);
    setErrors([]);
    try {
      const q = await api.updateQueue(queueId, { schema_json: schema, rules_json: rules } as Partial<Queue>);
      applyQueue(q);
      refreshQueues();
      toast("success", "Fields and rules saved", `${q.schema_json.length} fields, ${q.rules_json.length} rules`);
    } catch (e) {
      const detail = e instanceof ApiError ? e.detail : (e as Error).message;
      const list = Array.isArray(detail)
        ? detail.map((d: any) => (typeof d === "string" ? d : `${(d.loc || []).slice(1).join(".")}: ${d.msg}`))
        : [String(detail)];
      setErrors(list);
      toast("error", "Could not save changes", list[0]);
    } finally {
      setSaving(false);
    }
  };

  const ruleCountsByField = useMemo(() => {
    const m: Record<string, number> = {};
    rules.forEach((r) => {
      const fs = r.field ? [r.field] : (r.params?.fields as string[] | undefined) ?? [];
      fs.forEach((f) => {
        m[f] = (m[f] || 0) + 1;
      });
    });
    return m;
  }, [rules]);

  if (!queue) {
    return (
      <div className="grid place-items-center py-24">
        <LoaderCircle className="size-6 animate-spin text-slate-500" />
      </div>
    );
  }

  const blockerCount = rules.filter((r) => r.automation_blocker).length;

  return (
    <div>
      {/* Full-Width Sticky Page Header Shelf */}
      <PageHeader
        sticky
        highlight={dirty}
        icon={<SlidersHorizontal className="size-4" />}
        title={dirty ? "Unsaved schema & rule changes" : "Fields & Validation Rules"}
        subtitle={
          <span className="tabular">
            {schema.length} extraction field{schema.length === 1 ? "" : "s"}, {rules.length} compliance rule
            {rules.length === 1 ? "" : "s"}, {blockerCount} human-review blocker{blockerCount === 1 ? "" : "s"}
          </span>
        }
        actions={
          <>
            {dirty && (
              <Button size="sm" variant="secondary" onClick={() => applyQueue(queue)}>
                <RotateCcw className="size-3.5" /> Discard
              </Button>
            )}
            <Button size="sm" onClick={save} loading={saving} disabled={!dirty}>
              <Save className="size-3.5" />
              {dirty ? "Save changes" : "All changes saved"}
            </Button>
          </>
        }
      />

      <div className="mx-auto max-w-[1440px] space-y-5 px-6 py-5 pb-12 lg:px-7">
        {errors.length > 0 && (
          <div className="rounded-[3px] border border-l-[3px] border-err-500/45 border-l-err-500 bg-cf-row px-4 py-3">
            <ul className="space-y-1 text-[13px] font-medium text-err-300">
              {errors.map((e, i) => (
                <li key={i}>{e}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Extraction Schema Table */}
        <FieldsTableCard
          schema={schema}
          ruleCounts={ruleCountsByField}
          onChange={(s) => {
            setSchema(s);
            touch();
          }}
        />

        {/* Validation Rules List */}
        <Card>
          <CardHeader
            title="Validation rules"
            subtitle="Deterministic checks run locally in milliseconds after extraction and on every clerk edit."
            actions={
              <Button
                size="sm"
                onClick={() => setEditor({ open: true, rule: null, index: null })}
                disabled={!schema.length}
              >
                <Plus className="size-3.5" /> Add rule
              </Button>
            }
          />
          <div className="divide-y divide-cf-line">
            {rules.map((r, i) => {
              const detailText =
                r.type === "formula" && r.params.expression
                  ? r.params.expression
                  : r.type === "regex"
                    ? r.params.pattern
                    : r.type === "csv_lookup"
                      ? r.params.dataset_name
                      : r.type === "dataset_row_compare"
                        ? `${r.params.dataset_name || "dataset"} (${(r.params.mappings || []).length} field${(r.params.mappings || []).length === 1 ? "" : "s"} vs row 1)`
                        : null;
              return (
                <div
                  key={r.id}
                  className={cx(
                    "flex flex-wrap items-center gap-3 px-4 py-3 transition-colors hover:bg-cf-row-hover",
                    !r.enabled && "opacity-45",
                  )}
                >
                  <Toggle
                    checked={r.enabled}
                    onChange={(v) => {
                      setRules((rs) => rs.map((x, j) => (j === i ? { ...x, enabled: v } : x)));
                      touch();
                    }}
                    label={`Toggle ${r.description || r.id}`}
                  />
                  <span className="w-40 shrink-0 rounded-[2px] border border-cf-line-strong bg-cf-bg px-2.5 py-1 text-center text-[12px] font-medium text-slate-300">
                    {RULE_TYPES.find((t) => t.key === r.type)?.label ?? r.type}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[13.5px] font-semibold text-slate-100">{r.description || r.message}</p>
                    <p className="mt-0.5 truncate font-mono text-[12px] text-slate-400">
                      {r.id}
                      {r.field ? ` (${r.field})` : ""}
                      {detailText ? ` · ${detailText}` : ""}
                    </p>
                  </div>
                  <select
                    aria-label="Rule severity"
                    value={r.severity}
                    onChange={(e) => {
                      setRules((rs) =>
                        rs.map((x, j) => (j === i ? { ...x, severity: e.target.value as RuleSpec["severity"] } : x)),
                      );
                      touch();
                    }}
                    className={cx(
                      "h-[30px] rounded-[3px] border px-2.5 text-[12.5px] font-medium capitalize",
                      r.severity === "error"
                        ? "border-err-500/45 bg-cf-pill text-err-300"
                        : r.severity === "warning"
                          ? "border-warn-400/45 bg-cf-pill text-warn-300"
                          : "border-cf-500/50 bg-cf-pill text-cf-400",
                    )}
                  >
                    <option value="info" className="bg-cf-panel text-slate-100">Info</option>
                    <option value="warning" className="bg-cf-panel text-slate-100">Warning</option>
                    <option value="error" className="bg-cf-panel text-slate-100">Error</option>
                  </select>
                  <label
                    className="flex w-22 shrink-0 cursor-pointer items-center gap-1.5 text-[12.5px] font-medium text-slate-300"
                    title="Forces human review when this rule fails"
                  >
                    <input
                      type="checkbox"
                      className="cf-checkbox"
                      checked={r.automation_blocker}
                      onChange={(e) => {
                        setRules((rs) => rs.map((x, j) => (j === i ? { ...x, automation_blocker: e.target.checked } : x)));
                        touch();
                      }}
                    />
                    Blocker
                  </label>
                  <div className="flex items-center gap-1">
                    <button
                      aria-label="Edit rule"
                      className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-cf-hover hover:text-cf-strong"
                      onClick={() => setEditor({ open: true, rule: r, index: i })}
                    >
                      <Pencil className="size-3.5" />
                    </button>
                    <button
                      aria-label="Delete rule"
                      className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-err-500/15 hover:text-err-300"
                      onClick={() => {
                        setRules((rs) => rs.filter((_, j) => j !== i));
                        touch();
                      }}
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
            {!rules.length && (
              <p className="px-6 py-8 text-center text-[13.5px] text-slate-400">
                No rules configured yet. Click Add rule above to create a validation check.
              </p>
            )}
          </div>
        </Card>

        <RuleEditor
          open={editor.open}
          initial={editor.rule}
          schema={schema}
          datasets={datasets}
          queueId={queueId}
          existingIds={rules.map((r) => r.id)}
          onClose={() => setEditor({ open: false, rule: null, index: null })}
          onSave={(rule) => {
            setRules((rs) => (editor.index === null ? [...rs, rule] : rs.map((x, j) => (j === editor.index ? rule : x))));
            setEditor({ open: false, rule: null, index: null });
            touch();
          }}
        />
      </div>
    </div>
  );
}

function FieldsTableCard({
  schema,
  ruleCounts,
  onChange,
}: {
  schema: FieldSpec[];
  ruleCounts: Record<string, number>;
  onChange: (s: FieldSpec[]) => void;
}) {
  const update = (i: number, patch: Partial<FieldSpec>) =>
    onChange(schema.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  const move = (i: number, d: -1 | 1) => {
    const j = i + d;
    if (j < 0 || j >= schema.length) return;
    const next = [...schema];
    [next[i], next[j]] = [next[j], next[i]];
    onChange(next);
  };
  const cell =
    "h-8 w-full rounded-[2px] border border-transparent bg-transparent px-2 text-[13.5px] text-slate-100 transition-colors hover:border-cf-line-strong focus:border-cf-500 focus:bg-cf-input focus:outline-none";

  return (
    <Card className="overflow-hidden">
      <CardHeader
        title="Extraction fields"
        subtitle="Structured schema sent to the local model for document extraction and review."
        actions={
          <Button
            size="sm"
            variant="secondary"
            onClick={() =>
              onChange([
                ...schema,
                {
                  name: `field_${schema.length + 1}`,
                  label: "New field",
                  section: "Basic Information",
                  type: "string",
                  description: "",
                },
              ])
            }
          >
            <Plus className="size-3.5" /> Add field
          </Button>
        }
      />

      <div className="cf-scroll overflow-x-auto">
        <table className="w-full min-w-[820px] table-fixed text-[13.5px]">
          <colgroup>
            <col className="w-18" />
            <col className="w-[19%]" />
            <col className="w-[18%]" />
            <col className="w-[11%]" />
            <col />
            <col className="w-16" />
            <col className="w-12" />
          </colgroup>
          <thead>
            <tr className="border-b border-cf-line bg-cf-well text-left text-[12.5px] font-semibold text-slate-400">
              <th className="py-2.5 pl-4 pr-1"><span className="sr-only">Order</span></th>
              <th className="px-2 py-2.5">Field & Key</th>
              <th className="px-2 py-2.5">Section</th>
              <th className="px-2 py-2.5">Type</th>
              <th className="px-2 py-2.5">Extraction hint</th>
              <th className="px-2 py-2.5 text-right">Rules</th>
              <th className="pr-4"><span className="sr-only">Delete</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-cf-line">
            {schema.map((f, i) => (
              <tr key={i} className="group transition-colors hover:bg-cf-row-hover">
                <td className="py-2 pl-4 pr-1 align-top">
                  <div className="flex items-center gap-0.5 pt-0.5">
                    <button
                      type="button"
                      aria-label="Move up"
                      disabled={i === 0}
                      className="rounded-[2px] p-0.5 text-slate-500 hover:bg-cf-hover hover:text-cf-strong disabled:opacity-25"
                      onClick={() => move(i, -1)}
                    >
                      <ArrowUp className="size-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label="Move down"
                      disabled={i === schema.length - 1}
                      className="rounded-[2px] p-0.5 text-slate-500 hover:bg-cf-hover hover:text-cf-strong disabled:opacity-25"
                      onClick={() => move(i, 1)}
                    >
                      <ArrowDown className="size-3.5" />
                    </button>
                  </div>
                </td>
                <td className="px-1 py-1.5 align-top">
                  <input
                    aria-label="Field label"
                    className={cx(cell, "h-[28px] font-semibold text-cf-strong")}
                    value={f.label}
                    onChange={(e) => update(i, { label: e.target.value })}
                  />
                  <input
                    aria-label="Field key"
                    className={cx(cell, "h-[24px] font-mono text-[12px] text-slate-400")}
                    value={f.name}
                    onChange={(e) => update(i, { name: snakeCase(e.target.value) || "field" })}
                  />
                </td>
                <td className="px-1 py-1.5 align-top">
                  <select
                    aria-label="Section"
                    className={cx(cell, "px-2 text-[13px]")}
                    value={f.section}
                    onChange={(e) => update(i, { section: e.target.value })}
                  >
                    {[...new Set([...SECTIONS, f.section])].map((s) => (
                      <option key={s} className="bg-cf-panel">{s}</option>
                    ))}
                  </select>
                </td>
                <td className="px-1 py-1.5 align-top">
                  <select
                    aria-label="Type"
                    className={cx(cell, "px-2 text-[13px]")}
                    value={f.type}
                    onChange={(e) => update(i, { type: e.target.value as FieldSpec["type"] })}
                  >
                    <option value="string" className="bg-cf-panel">Text</option>
                    <option value="number" className="bg-cf-panel">Number</option>
                    <option value="boolean" className="bg-cf-panel">Yes/No</option>
                  </select>
                </td>
                <td className="px-1 py-1.5 align-top">
                  <input
                    aria-label="Extraction hint"
                    className={cx(cell, "text-[13px] text-slate-300")}
                    title={f.description}
                    value={f.description}
                    placeholder="Extraction instructions for the local model"
                    onChange={(e) => update(i, { description: e.target.value })}
                  />
                </td>
                <td className="tabular px-2 py-2.5 text-right align-top text-[13.5px] font-semibold text-slate-300">
                  {ruleCounts[f.name] ?? 0}
                </td>
                <td className="py-1.5 pr-4 text-right align-top">
                  <button
                    type="button"
                    aria-label={`Remove ${f.label}`}
                    className="rounded-[3px] p-1 text-slate-600 transition-colors hover:bg-err-500/15 hover:text-err-300 group-hover:text-slate-400"
                    onClick={() => onChange(schema.filter((_, j) => j !== i))}
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!schema.length && (
          <p className="px-6 py-10 text-center text-[13.5px] text-slate-400">
            No extraction fields yet. Click Add field above to define your schema.
          </p>
        )}
      </div>
    </Card>
  );
}
