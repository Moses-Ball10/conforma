"use client";

import { CheckCircle2, CircleX, Plus, Sparkles, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Button, inputCls, Label, Modal, Toggle } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { cx, formatValue, snakeCase } from "@/lib/format";
import { useDebouncedCallback } from "@/lib/hooks";
import type {
  CompareOperator,
  Dataset,
  DatasetFirstRow,
  DatasetRowMapping,
  FieldSpec,
  RuleSpec,
  RuleType,
  Severity,
} from "@/lib/types";

export const RULE_TYPES: { key: RuleType; label: string; hint: string }[] = [
  { key: "required", label: "Required", hint: "Field must contain a value" },
  { key: "regex", label: "Pattern (Regex)", hint: "Must match a regular expression" },
  { key: "equals", label: "Equals", hint: "Match a constant or another field" },
  { key: "date_window", label: "Date Window", hint: "Reject future or expired dates" },
  { key: "formula", label: "Formula", hint: "Arithmetic validation across fields" },
  { key: "csv_lookup", label: "Master Data Lookup", hint: "Match against an uploaded table" },
  { key: "dataset_row_compare", label: "Client Data Compare", hint: "Compare extracted fields with Row 1 of client data" },
];

const COMPARE_OPS: { value: CompareOperator; label: string; numericOnly?: boolean }[] = [
  { value: "==", label: "Equals (==)" },
  { value: "!=", label: "Not equal (!=)" },
  { value: "contains", label: "Contains" },
  { value: "<=", label: "<=", numericOnly: true },
  { value: "<", label: "<", numericOnly: true },
  { value: ">=", label: ">=", numericOnly: true },
  { value: ">", label: ">", numericOnly: true },
];

export function blankRule(type: RuleType, field: string | null): RuleSpec {
  const params: Record<RuleType, Record<string, any>> = {
    required: {},
    regex: { pattern: "", ignore_whitespace: true },
    equals: { value: "" },
    date_window: { not_future: true },
    formula: { expression: "" },
    csv_lookup: { dataset_name: "", fuzzy_threshold: 85 },
    dataset_row_compare: {
      dataset_name: "",
      mappings: field ? [{ field, column: "", operator: "==", tolerance: 0 }] : [],
    },
  };
  return {
    id: "",
    type,
    field: type === "formula" || type === "dataset_row_compare" ? null : field,
    enabled: true,
    severity: "error",
    automation_blocker: true,
    description: "",
    message: "",
    params: params[type],
  };
}

function autoMatchMappings(schema: FieldSpec[], columns: { name: string; original: string; type: string }[]): DatasetRowMapping[] {
  const colNames = columns.map((c) => c.name);
  const usedCols = new Set<string>();
  const matches: DatasetRowMapping[] = [];

  for (const f of schema) {
    const fname = f.name.toLowerCase();
    const flabel = snakeCase(f.label);
    const fTokens = new Set(fname.split("_").filter((t) => t.length >= 2));

    let bestCol: string | null = null;
    // 1. Exact key or label match
    for (const c of colNames) {
      if (usedCols.has(c)) continue;
      if (c === fname || c === flabel) {
        bestCol = c;
        break;
      }
    }
    // 2. Suffix/prefix/token match (e.g., supplier_nif <-> nif / vendor_nif, amount_ttc <-> approved_total_da)
    if (!bestCol) {
      for (const c of colNames) {
        if (usedCols.has(c)) continue;
        const cTokens = new Set(c.split("_").filter((t) => t.length >= 2));
        const shared = [...fTokens].filter((t) => cTokens.has(t));
        if (fname.endsWith(`_${c}`) || c.endsWith(`_${fname}`) || shared.length > 0) {
          bestCol = c;
          break;
        }
      }
    }
    if (bestCol) {
      usedCols.add(bestCol);
      matches.push({
        field: f.name,
        column: bestCol,
        operator: "==",
        tolerance: f.type === "number" ? 0 : undefined,
      });
    }
  }
  return matches;
}

export function RuleEditor({
  open,
  onClose,
  initial,
  schema,
  datasets,
  queueId,
  existingIds,
  onSave,
}: {
  open: boolean;
  onClose: () => void;
  initial: RuleSpec | null;
  schema: FieldSpec[];
  datasets: Dataset[];
  queueId: string;
  existingIds: string[];
  onSave: (rule: RuleSpec) => void;
}) {
  const [rule, setRule] = useState<RuleSpec>(blankRule("required", schema[0]?.name ?? null));
  const [exprState, setExprState] = useState<{ ok: boolean; text: string } | null>(null);
  const [firstRow, setFirstRow] = useState<DatasetFirstRow | null>(null);
  const [loadingRow, setLoadingRow] = useState(false);
  const isNew = !initial?.id;

  useEffect(() => {
    if (open) {
      setRule(initial ? JSON.parse(JSON.stringify(initial)) : blankRule("required", schema[0]?.name ?? null));
      setExprState(null);
      setFirstRow(null);
    }
  }, [open, initial, schema]);

  const dataset = datasets.find((d) => d.name === rule.params.dataset_name);

  useEffect(() => {
    if (!open || rule.type !== "dataset_row_compare" || !dataset) {
      setFirstRow(null);
      return;
    }
    let cancelled = false;
    setLoadingRow(true);
    api
      .datasetFirstRow(dataset.id)
      .then((res) => {
        if (!cancelled) setFirstRow(res);
      })
      .catch(() => {
        if (!cancelled) setFirstRow(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingRow(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, rule.type, dataset]);

  const checkExpr = useDebouncedCallback(async (expression: string) => {
    if (!expression.trim()) return setExprState(null);
    try {
      const res = await api.compileExpression(queueId, expression);
      setExprState({ ok: true, text: JSON.stringify(res.logic) });
    } catch (e) {
      setExprState({ ok: false, text: (e as Error).message });
    }
  }, 350);

  const set = (patch: Partial<RuleSpec>) => setRule((r) => ({ ...r, ...patch }));
  const setParam = (k: string, v: any) => setRule((r) => ({ ...r, params: { ...r.params, [k]: v } }));
  const compare = rule.params.compare as Record<string, any> | undefined;
  const mappings: DatasetRowMapping[] = Array.isArray(rule.params.mappings) ? rule.params.mappings : [];
  const fieldTypeMap = Object.fromEntries(schema.map((f) => [f.name, f.type]));

  const changeType = (type: RuleType) => {
    const b = blankRule(
      type,
      type === "formula" || type === "dataset_row_compare" ? schema[0]?.name ?? null : rule.field ?? schema[0]?.name ?? null,
    );
    setRule({ ...b, id: rule.id, description: rule.description, message: rule.message });
    setExprState(null);
  };

  const updateMapping = (idx: number, patch: Partial<DatasetRowMapping>) => {
    const next = mappings.map((m, i) => (i === idx ? { ...m, ...patch } : m));
    setParam("mappings", next);
  };

  const addMapping = () => {
    const usedFields = new Set(mappings.map((m) => m.field));
    const nextField = schema.find((f) => !usedFields.has(f.name))?.name ?? schema[0]?.name ?? "";
    const usedCols = new Set(mappings.map((m) => m.column));
    const nextCol = dataset?.columns_json.find((c) => !usedCols.has(c.name))?.name ?? "";
    setParam("mappings", [...mappings, { field: nextField, column: nextCol, operator: "==", tolerance: 0 }]);
  };

  const removeMapping = (idx: number) => {
    setParam(
      "mappings",
      mappings.filter((_, i) => i !== idx),
    );
  };

  const save = () => {
    let id =
      rule.id.trim() ||
      snakeCase(`${rule.type}_${rule.field ?? rule.params.dataset_name ?? rule.description ?? "rule"}`) ||
      "rule";
    if (isNew) {
      const base = id;
      let n = 2;
      while (existingIds.includes(id)) id = `${base}_${n++}`;
    }
    const out: RuleSpec = { ...rule, id };
    if (out.type === "dataset_row_compare") {
      const cleanMappings = mappings.filter((m) => m.field && m.column);
      out.params = {
        ...out.params,
        mappings: cleanMappings,
        fields: [...new Set(cleanMappings.map((m) => m.field))],
      };
      out.field = cleanMappings.length === 1 ? cleanMappings[0].field : null;
    }
    if (!out.message) out.message = out.description || RULE_TYPES.find((t) => t.key === out.type)!.hint;
    if (out.type === "equals" && typeof out.params.value === "string") {
      const v = out.params.value.trim().toLowerCase();
      if (v === "true" || v === "false") out.params = { ...out.params, value: v === "true" };
    }
    onSave(out);
  };

  const needsField = !["formula", "dataset_row_compare"].includes(rule.type);
  const valid =
    (!needsField || !!rule.field) &&
    (rule.type !== "regex" || !!rule.params.pattern) &&
    (rule.type !== "formula" || (!!rule.params.expression && exprState?.ok !== false)) &&
    (rule.type !== "csv_lookup" || !!rule.params.dataset_name) &&
    (rule.type !== "dataset_row_compare" ||
      (!!rule.params.dataset_name && mappings.length > 0 && mappings.every((m) => !!m.field && !!m.column)));

  const row1Columns = dataset?.columns_json ?? firstRow?.columns ?? [];

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={isNew ? "Add validation rule" : "Edit validation rule"}
      subtitle={isNew ? "Choose a deterministic check to evaluate on every document." : rule.id}
      wide
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button onClick={save} disabled={!valid}>{isNew ? "Add rule" : "Save rule"}</Button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-5 md:grid-cols-[228px_1fr]">
        <div className="space-y-0.5">
          {RULE_TYPES.map((t) => {
            const selected = rule.type === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => changeType(t.key)}
                className={cx(
                  "w-full rounded-[3px] border px-3 py-2 text-left transition-colors",
                  selected ? "border-cf-500 bg-cf-active" : "border-transparent hover:bg-cf-hover/70",
                )}
              >
                <p className={cx("text-[13.5px] font-semibold", selected ? "text-cf-strong" : "text-slate-200")}>
                  {t.label}
                </p>
                <p className="mt-0.5 text-[12px] leading-snug text-slate-400">{t.hint}</p>
              </button>
            );
          })}
        </div>

        <div className="space-y-3.5">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <Label>Rule ID</Label>
              <input
                className={cx(inputCls, "font-mono text-[13px]")}
                value={rule.id}
                placeholder="Generated automatically"
                disabled={!isNew}
                onChange={(e) => set({ id: e.target.value.replace(/[^A-Za-z0-9_\-:.]/g, "_") })}
              />
            </div>
            {needsField && (
              <div>
                <Label>Target field</Label>
                <select className={inputCls} value={rule.field ?? ""} onChange={(e) => set({ field: e.target.value })}>
                  {schema.map((f) => (
                    <option key={f.name} value={f.name} className="bg-cf-panel">
                      {f.label} ({f.name})
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {rule.type === "regex" && (
            <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-[1fr_auto]">
              <div>
                <Label>Regular expression pattern</Label>
                <input
                  className={cx(inputCls, "font-mono")}
                  value={rule.params.pattern ?? ""}
                  placeholder="^\d{15}$"
                  onChange={(e) => setParam("pattern", e.target.value)}
                />
              </div>
              <label className="flex h-[36px] items-center gap-2 text-[13.5px] font-medium text-slate-200">
                <Toggle checked={!!rule.params.ignore_whitespace} onChange={(v) => setParam("ignore_whitespace", v)} />
                Ignore spaces
              </label>
            </div>
          )}

          {rule.type === "equals" && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <Label>Expected value</Label>
                <input
                  className={inputCls}
                  value={String(rule.params.value ?? "")}
                  placeholder="true, false, text, or number"
                  disabled={!!rule.params.other_field}
                  onChange={(e) => setParam("value", e.target.value)}
                />
              </div>
              <div>
                <Label>Or compare with another field</Label>
                <select
                  className={inputCls}
                  value={rule.params.other_field ?? ""}
                  onChange={(e) =>
                    setRule((r) => {
                      const p = { ...r.params };
                      if (e.target.value) {
                        p.other_field = e.target.value;
                        delete p.value;
                      } else {
                        delete p.other_field;
                        p.value = "";
                      }
                      return { ...r, params: p };
                    })
                  }
                >
                  <option value="" className="bg-cf-panel">None</option>
                  {schema.map((f) => (
                    <option key={f.name} value={f.name} className="bg-cf-panel">{f.label}</option>
                  ))}
                </select>
              </div>
            </div>
          )}

          {rule.type === "date_window" && (
            <div className="grid grid-cols-1 items-center gap-3 sm:grid-cols-2">
              <label className="flex items-center gap-2.5 text-[13.5px] font-medium text-slate-100">
                <Toggle checked={rule.params.not_future !== false} onChange={(v) => setParam("not_future", v)} />
                Reject future dates
              </label>
              <div>
                <Label>Maximum age in days (optional)</Label>
                <input
                  type="number"
                  min={0}
                  className={inputCls}
                  value={rule.params.max_age_days ?? ""}
                  onChange={(e) => setParam("max_age_days", e.target.value === "" ? null : Number(e.target.value))}
                />
              </div>
            </div>
          )}

          {rule.type === "formula" && (
            <div>
              <Label>Arithmetic expression</Label>
              <input
                className={cx(inputCls, "font-mono")}
                value={rule.params.expression ?? ""}
                placeholder="abs(amount_ht + amount_tva - amount_ttc) <= 1.0"
                onChange={(e) => {
                  setParam("expression", e.target.value);
                  checkExpr(e.target.value);
                }}
              />
              <p className="mt-1 text-[12.5px] text-slate-400">
                Supports field keys, +, -, *, /, abs(), min(), max(), comparisons, and/or. Click a field to insert:
              </p>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {schema
                  .filter((f) => f.type === "number")
                  .map((f) => (
                    <button
                      key={f.name}
                      type="button"
                      onClick={() => {
                        const v = `${rule.params.expression ?? ""}${rule.params.expression ? " " : ""}${f.name}`;
                        setParam("expression", v);
                        checkExpr(v);
                      }}
                      className="rounded-[3px] border border-cf-outline bg-cf-bg px-2.5 py-0.5 font-mono text-[12px] font-medium text-cf-400 transition-colors hover:border-cf-500 hover:bg-cf-row"
                    >
                      {f.name}
                    </button>
                  ))}
              </div>
              {exprState && (
                <p
                  className={cx(
                    "mt-2 flex items-start gap-2 rounded-[3px] border px-3 py-2 font-mono text-[12px]",
                    exprState.ok
                      ? "border-valid-500/40 bg-cf-bg text-valid-400"
                      : "border-err-500/45 bg-cf-bg text-err-300",
                  )}
                >
                  {exprState.ok ? (
                    <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" />
                  ) : (
                    <CircleX className="mt-0.5 size-3.5 shrink-0" />
                  )}
                  <span className="break-all">{exprState.ok ? `Compiled: ${exprState.text}` : exprState.text}</span>
                </p>
              )}
            </div>
          )}

          {rule.type === "csv_lookup" && (
            <div className="space-y-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <Label>Reference dataset</Label>
                  <select className={inputCls} value={rule.params.dataset_name ?? ""} onChange={(e) => setParam("dataset_name", e.target.value)}>
                    <option value="" className="bg-cf-panel">Choose dataset</option>
                    {datasets.map((d) => (
                      <option key={d.id} value={d.name} className="bg-cf-panel">
                        {d.name} ({d.row_count})
                      </option>
                    ))}
                    {rule.params.dataset_name && !dataset && (
                      <option value={rule.params.dataset_name} className="bg-cf-panel">
                        {rule.params.dataset_name} (not uploaded)
                      </option>
                    )}
                  </select>
                </div>
                <div>
                  <Label>Match column</Label>
                  <select className={inputCls} value={rule.params.lookup_column ?? ""} onChange={(e) => setParam("lookup_column", e.target.value || undefined)}>
                    <option value="" className="bg-cf-panel">Primary key{dataset ? ` (${dataset.primary_key_column})` : ""}</option>
                    {dataset?.columns_json.map((c) => (
                      <option key={c.name} value={c.name} className="bg-cf-panel">{c.name}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <Label>Fuzzy threshold: {rule.params.fuzzy_threshold ?? 85}%</Label>
                  <input
                    type="range"
                    min={60}
                    max={100}
                    className="h-9 w-full accent-cf-500"
                    value={rule.params.fuzzy_threshold ?? 85}
                    onChange={(e) => setParam("fuzzy_threshold", Number(e.target.value))}
                  />
                </div>
              </div>
              <div className="rounded-[3px] border border-cf-line bg-cf-well p-3">
                <label className="flex items-center gap-2.5 text-[13px] font-medium text-slate-100">
                  <Toggle
                    checked={!!compare}
                    onChange={(v) =>
                      setParam(
                        "compare",
                        v
                          ? { field: schema.find((f) => f.type === "number")?.name ?? "", operator: "<=", column: "", tolerance: 0 }
                          : undefined,
                      )
                    }
                  />
                  Compare an extracted number against a column in the matched row
                </label>
                {compare && (
                  <div className="mt-3 grid grid-cols-[1fr_76px_1fr_84px] gap-2">
                    <select className={inputCls} value={compare.field} onChange={(e) => setParam("compare", { ...compare, field: e.target.value })}>
                      {schema
                        .filter((f) => f.type === "number")
                        .map((f) => (
                          <option key={f.name} value={f.name} className="bg-cf-panel">{f.name}</option>
                        ))}
                    </select>
                    <select className={inputCls} value={compare.operator} onChange={(e) => setParam("compare", { ...compare, operator: e.target.value })}>
                      {["<=", "<", ">=", ">", "==", "!="].map((o) => <option key={o} className="bg-cf-panel">{o}</option>)}
                    </select>
                    {dataset ? (
                      <select className={inputCls} value={compare.column} onChange={(e) => setParam("compare", { ...compare, column: e.target.value })}>
                        <option value="" className="bg-cf-panel">Column</option>
                        {dataset.columns_json.map((c) => <option key={c.name} value={c.name} className="bg-cf-panel">{c.name}</option>)}
                      </select>
                    ) : (
                      <input
                        className={inputCls}
                        placeholder="Column"
                        value={compare.column}
                        onChange={(e) => setParam("compare", { ...compare, column: e.target.value })}
                      />
                    )}
                    <input
                      type="number"
                      className={inputCls}
                      title="Tolerance"
                      placeholder="±0"
                      value={compare.tolerance ?? 0}
                      onChange={(e) => setParam("compare", { ...compare, tolerance: Number(e.target.value) })}
                    />
                  </div>
                )}
              </div>
            </div>
          )}

          {rule.type === "dataset_row_compare" && (
            <div className="space-y-3.5">
              <div>
                <Label>Client dataset (first row will be compared)</Label>
                <select
                  className={inputCls}
                  value={rule.params.dataset_name ?? ""}
                  onChange={(e) => {
                    const nextName = e.target.value;
                    const nextDs = datasets.find((d) => d.name === nextName);
                    const auto = nextDs ? autoMatchMappings(schema, nextDs.columns_json) : [];
                    setRule((r) => ({
                      ...r,
                      params: {
                        ...r.params,
                        dataset_name: nextName,
                        mappings: auto.length
                          ? auto
                          : r.params.mappings?.length
                            ? r.params.mappings.map((m: DatasetRowMapping) => ({ ...m, column: "" }))
                            : schema[0]
                              ? [{ field: schema[0].name, column: "", operator: "==", tolerance: 0 }]
                              : [],
                      },
                    }));
                  }}
                >
                  <option value="" className="bg-cf-panel">Choose uploaded client dataset</option>
                  {datasets.map((d) => (
                    <option key={d.id} value={d.name} className="bg-cf-panel">
                      {d.name} ({d.row_count.toLocaleString()} rows)
                    </option>
                  ))}
                  {rule.params.dataset_name && !dataset && (
                    <option value={rule.params.dataset_name} className="bg-cf-panel">
                      {rule.params.dataset_name} (not uploaded yet)
                    </option>
                  )}
                </select>
                {!datasets.length && (
                  <p className="mt-1 text-[12.5px] text-warn-300">
                    Upload a CSV or Excel file in Master Data first so its first row can be mapped here.
                  </p>
                )}
              </div>

              {/* Live Row 1 Preview Strip */}
              {dataset && (
                <div className="rounded-[3px] border border-cf-line bg-cf-well px-3.5 py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] font-semibold text-cf-strong">
                      Row 1 preview · <span className="font-mono text-cf-400">{dataset.name}</span>
                    </span>
                    <span className="text-[11.5px] text-slate-400">
                      {loadingRow ? "Loading row 1..." : firstRow?.row ? `${row1Columns.length} columns` : "Empty dataset"}
                    </span>
                  </div>
                  {firstRow?.row && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {row1Columns.map((c) => (
                        <span
                          key={c.name}
                          className="inline-flex max-w-[230px] items-center gap-1 rounded-[2px] border border-cf-line bg-cf-row px-2 py-0.5 text-[11.5px]"
                          title={`${c.name}: ${formatValue(firstRow.row?.[c.name])}`}
                        >
                          <span className="font-mono text-slate-400">{c.name}:</span>
                          <span className="truncate font-medium text-cf-strong">
                            {formatValue(firstRow.row?.[c.name])}
                          </span>
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Field-to-Column Comparison Mappings */}
              <div className="rounded-[3px] border border-cf-line bg-cf-well p-3">
                <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-[13px] font-semibold text-cf-strong">Extracted fields vs. Row 1 columns</p>
                    <p className="text-[12px] text-slate-400">
                      Every mapped pair must pass against Row 1 of the selected client dataset.
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {dataset && (
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        className="h-[29px] px-2.5 text-[12px]"
                        onClick={() => {
                          const auto = autoMatchMappings(schema, dataset.columns_json);
                          if (auto.length) setParam("mappings", auto);
                        }}
                      >
                        <Sparkles className="size-3.5 text-cf-400" /> Auto-match
                      </Button>
                    )}
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="h-[29px] px-2.5 text-[12px]"
                      onClick={addMapping}
                    >
                      <Plus className="size-3.5" /> Add field pair
                    </Button>
                  </div>
                </div>

                <div className="space-y-2">
                  {mappings.map((m, idx) => {
                    const isNum = fieldTypeMap[m.field] === "number" || ["<=", "<", ">=", ">"].includes(m.operator);
                    const rowVal = firstRow?.row && m.column ? firstRow.row[m.column] : undefined;
                    return (
                      <div
                        key={idx}
                        className="grid grid-cols-1 items-center gap-2 rounded-[3px] border border-cf-line bg-cf-row p-2 sm:grid-cols-[1fr_118px_1fr_76px_auto]"
                      >
                        <select
                          aria-label="Extracted field"
                          className={cx(inputCls, "h-[32px] text-[13px]")}
                          value={m.field}
                          onChange={(e) => {
                            const f = e.target.value;
                            const nextOp =
                              fieldTypeMap[f] !== "number" && ["<=", "<", ">=", ">"].includes(m.operator)
                                ? "=="
                                : m.operator;
                            updateMapping(idx, { field: f, operator: nextOp });
                          }}
                        >
                          <option value="" className="bg-cf-panel">Extracted field</option>
                          {schema.map((f) => (
                            <option key={f.name} value={f.name} className="bg-cf-panel">
                              {f.label} ({f.name})
                            </option>
                          ))}
                        </select>

                        <select
                          aria-label="Comparison operator"
                          className={cx(inputCls, "h-[32px] text-[13px]")}
                          value={m.operator}
                          onChange={(e) => updateMapping(idx, { operator: e.target.value as CompareOperator })}
                        >
                          {COMPARE_OPS.filter((o) => !o.numericOnly || fieldTypeMap[m.field] === "number").map((o) => (
                            <option key={o.value} value={o.value} className="bg-cf-panel">
                              {o.label}
                            </option>
                          ))}
                        </select>

                        {row1Columns.length > 0 ? (
                          <select
                            aria-label="First row column"
                            className={cx(inputCls, "h-[32px] font-mono text-[12.5px]")}
                            value={m.column}
                            onChange={(e) => updateMapping(idx, { column: e.target.value })}
                          >
                            <option value="" className="bg-cf-panel">Row 1 column</option>
                            {row1Columns.map((c) => {
                              const sample = firstRow?.row ? formatValue(firstRow.row[c.name]) : null;
                              return (
                                <option key={c.name} value={c.name} className="bg-cf-panel">
                                  {c.name}{sample && sample !== "—" ? ` (${sample})` : ""}
                                </option>
                              );
                            })}
                          </select>
                        ) : (
                          <input
                            aria-label="First row column"
                            className={cx(inputCls, "h-[32px] font-mono text-[12.5px]")}
                            placeholder="Column name"
                            value={m.column}
                            onChange={(e) => updateMapping(idx, { column: e.target.value })}
                          />
                        )}

                        {isNum ? (
                          <input
                            type="number"
                            step="any"
                            aria-label="Numeric tolerance"
                            title="Numeric tolerance (±)"
                            placeholder="±0"
                            className={cx(inputCls, "h-[32px] px-2 text-[12.5px]")}
                            value={m.tolerance ?? 0}
                            onChange={(e) => updateMapping(idx, { tolerance: Number(e.target.value) })}
                          />
                        ) : (
                          <span
                            className="truncate px-1 font-mono text-[11.5px] text-slate-400"
                            title={rowVal !== undefined ? `Row 1: ${formatValue(rowVal)}` : undefined}
                          >
                            {rowVal !== undefined ? formatValue(rowVal) : "text"}
                          </span>
                        )}

                        <button
                          type="button"
                          aria-label="Remove comparison"
                          onClick={() => removeMapping(idx)}
                          disabled={mappings.length <= 1}
                          className="rounded-[3px] p-1.5 text-slate-400 transition-colors hover:bg-err-500/15 hover:text-err-300 disabled:opacity-30"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      </div>
                    );
                  })}

                  {mappings.length === 0 && (
                    <p className="py-3 text-center text-[12.5px] text-slate-400">
                      Click “Add field pair” or “Auto-match” to link extracted fields with Row 1 columns.
                    </p>
                  )}
                </div>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <Label>Rule description</Label>
              <input className={inputCls} value={rule.description} onChange={(e) => set({ description: e.target.value })} />
            </div>
            <div>
              <Label>Message shown on failure</Label>
              <input className={inputCls} value={rule.message} onChange={(e) => set({ message: e.target.value })} />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-6 rounded-[3px] border border-cf-line bg-cf-well px-3.5 py-2.5">
            <div className="flex items-center gap-1.5">
              <span className="mr-1 text-[13px] font-medium text-slate-300">Severity</span>
              {(["info", "warning", "error"] as Severity[]).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => set({ severity: s })}
                  className={cx(
                    "rounded-[3px] border px-3 py-1 text-[12.5px] font-medium capitalize transition-colors",
                    rule.severity === s
                      ? s === "error"
                        ? "border-err-500 bg-err-500 text-white"
                        : s === "warning"
                          ? "border-warn-400 bg-warn-400 text-cf-950"
                          : "border-cf-500 bg-cf-500 text-white"
                      : "border-cf-line-strong bg-cf-row text-slate-300 hover:border-cf-outline-hover hover:text-cf-strong",
                  )}
                >
                  {s}
                </button>
              ))}
            </div>
            <label className="flex items-center gap-2 text-[13px] font-medium text-slate-200">
              <Toggle checked={rule.automation_blocker} onChange={(v) => set({ automation_blocker: v })} />
              Require human review when failed
            </label>
          </div>
        </div>
      </div>
    </Modal>
  );
}
