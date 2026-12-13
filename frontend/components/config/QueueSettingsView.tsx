"use client";

import { LoaderCircle, RotateCcw, Save, Settings, ShieldCheck, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { LAST_QUEUE_KEY, useShell } from "@/components/AppShell";
import { Button, Card, CardHeader, inputCls, Label, PageHeader } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import { cx } from "@/lib/format";
import type { Queue } from "@/lib/types";

export function QueueSettingsView({ queueId }: { queueId: string }) {
  const router = useRouter();
  const toast = useToast();
  const { refreshQueues } = useShell();
  const [queue, setQueue] = useState<Queue | null>(null);
  const [settings, setSettings] = useState({
    name: "",
    description: "",
  });
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  const applyQueue = useCallback((q: Queue) => {
    setQueue(q);
    setSettings({
      name: q.name,
      description: q.description,
    });
    setDirty(false);
    setErrors([]);
  }, []);

  const load = useCallback(async () => {
    const q = await api.queue(queueId);
    applyQueue(q);
  }, [queueId, applyQueue]);

  useEffect(() => {
    load().catch((e) => toast("error", "Could not load queue settings", (e as Error).message));
  }, [load, toast]);

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const update = (patch: Partial<typeof settings>) => {
    setSettings((s) => ({ ...s, ...patch }));
    setDirty(true);
  };

  const save = async () => {
    if (!settings.name.trim()) {
      setErrors(["Queue name cannot be empty."]);
      return;
    }
    setSaving(true);
    setErrors([]);
    try {
      const q = await api.updateQueue(queueId, settings);
      applyQueue(q);
      refreshQueues();
      toast("success", "Queue settings saved", q.name);
    } catch (e) {
      const detail = e instanceof ApiError ? e.detail : (e as Error).message;
      const list = Array.isArray(detail)
        ? detail.map((d: any) => (typeof d === "string" ? d : `${(d.loc || []).slice(1).join(".")}: ${d.msg}`))
        : [String(detail)];
      setErrors(list);
      toast("error", "Could not save settings", list[0]);
    } finally {
      setSaving(false);
    }
  };

  const removeQueue = async () => {
    if (!queue) return;
    const msg =
      queue.counts.total > 0
        ? `Permanently delete queue “${queue.name}” along with all ${queue.counts.total} document${queue.counts.total === 1 ? "" : "s"} and stored files?`
        : `Permanently delete queue “${queue.name}”?`;
    if (!confirm(msg)) return;
    setDeleting(true);
    try {
      await api.deleteQueue(queueId);
      if (localStorage.getItem(LAST_QUEUE_KEY) === queueId) {
        localStorage.removeItem(LAST_QUEUE_KEY);
      }
      await refreshQueues();
      toast("success", "Queue deleted", queue.name);
      router.push("/");
    } catch (e) {
      toast("error", "Could not delete queue", (e as Error).message);
      setDeleting(false);
    }
  };

  if (!queue) {
    return (
      <div className="grid place-items-center py-24">
        <LoaderCircle className="size-6 animate-spin text-slate-500" />
      </div>
    );
  }

  return (
    <div>
      {/* Full-Width Sticky Page Header Shelf */}
      <PageHeader
        sticky
        highlight={dirty}
        maxWidth="max-w-[1000px]"
        icon={<Settings className="size-4" />}
        title="Queue Settings"
        subtitle={
          dirty
            ? "You have unsaved changes to this queue’s configuration."
            : "Queue identity, stored resources, and permanent removal."
        }
        actions={
          <>
            {dirty && (
              <Button size="sm" variant="secondary" onClick={() => applyQueue(queue)}>
                <RotateCcw className="size-3.5" /> Discard
              </Button>
            )}
            <Button size="sm" onClick={save} loading={saving} disabled={!dirty || !settings.name.trim()}>
              <Save className="size-3.5" />
              {dirty ? "Save settings" : "All changes saved"}
            </Button>
          </>
        }
      />

      <div className="mx-auto max-w-[1000px] space-y-5 px-6 py-5 pb-12 lg:px-7">
        {errors.length > 0 && (
          <div className="rounded-[3px] border border-l-[3px] border-err-500/45 border-l-err-500 bg-cf-row px-4 py-3">
            <ul className="space-y-1 text-[13px] font-medium text-err-300">
              {errors.map((e, i) => (
                <li key={i}>{e}</li>
              ))}
            </ul>
          </div>
        )}

        {/* 1. Queue Identity */}
        <Card>
          <CardHeader
            title="Queue identity"
            subtitle="Visible in the queue switcher, document exports, and audit register."
          />
          <div className="max-w-xl space-y-3.5 p-5">
            <div>
              <Label>Queue name</Label>
              <input
                className={inputCls}
                value={settings.name}
                placeholder="Supplier invoices, Algiers"
                onChange={(e) => update({ name: e.target.value })}
              />
            </div>
            <div>
              <Label>Description</Label>
              <textarea
                rows={3}
                className={cx(inputCls, "h-auto py-2 leading-relaxed")}
                value={settings.description}
                placeholder="Document scope, currency, or compliance notes."
                onChange={(e) => update({ description: e.target.value })}
              />
            </div>
          </div>
        </Card>

        {/* 2. Lifecycle & Danger Zone */}
        <Card>
          <CardHeader
            title="Queue lifecycle"
            subtitle="Summary of stored resources and permanent queue removal."
          />
          <div className="max-w-xl space-y-3.5 p-5">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 rounded-[3px] border border-cf-line bg-cf-well px-4 py-3 text-[13.5px] text-slate-300">
              <span className="inline-flex items-center gap-1.5 font-semibold text-cf-strong">
                <ShieldCheck className="size-4 text-valid-500" /> Local PostgreSQL & Disk
              </span>
              <span className="tabular text-slate-400">{queue.schema_json.length} fields</span>
              <span className="tabular text-slate-400">{queue.rules_json.length} rules</span>
              <span className="tabular text-slate-400">
                {queue.counts.total} document{queue.counts.total === 1 ? "" : "s"}
              </span>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4 rounded-[3px] border border-l-[3px] border-err-500/40 border-l-err-500 bg-cf-well px-4 py-3.5">
              <div>
                <p className="text-[14px] font-semibold text-cf-strong">Delete this queue</p>
                <p className="mt-0.5 text-[12.5px] text-slate-400">
                  Permanently removes this queue, its schema, rules, master data, and all stored files.
                </p>
              </div>
              <Button size="sm" variant="danger" loading={deleting} onClick={removeQueue}>
                <Trash2 className="size-3.5" /> Delete queue
              </Button>
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}
