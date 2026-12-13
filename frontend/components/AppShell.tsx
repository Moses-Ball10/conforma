"use client";

import {
  ArrowUpDown,
  BarChart3,
  ChevronDown,
  Cpu,
  Database,
  FileText,
  LoaderCircle,
  Menu,
  Plus,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { cx } from "@/lib/format";
import { usePolling } from "@/lib/hooks";
import type { Health, Preset, Queue } from "@/lib/types";
import { Button, inputCls, Label, Modal } from "./ui/primitives";
import { ThemeToggle } from "./ui/ThemeProvider";
import { useToast } from "./ui/Toast";

export type Tab = "documents" | "config" | "master-data" | "stats" | "settings";

interface ShellCtx {
  queues: Queue[];
  queue: Queue | null;
  refreshQueues: () => Promise<Queue[] | undefined>;
}

const Ctx = createContext<ShellCtx>({
  queues: [],
  queue: null,
  refreshQueues: async () => undefined,
});

export const useShell = () => useContext(Ctx);

export const LAST_QUEUE_KEY = "conforma.lastQueue";

export function tabHref(tab: Tab, queueId: string) {
  return tab === "documents" ? `/?queue=${queueId}` : `/queues/${queueId}/${tab}`;
}

export function AppShell({
  queueId,
  tab,
  children,
}: {
  queueId: string | null;
  tab: Tab;
  children: React.ReactNode;
}) {
  const { data: queues, refresh } = usePolling(() => api.queues(), [], () => 5000);
  const { data: health } = usePolling<Health>(() => api.health(), [], () => 30000);
  const queue = queues?.find((q) => q.id === queueId) ?? null;
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    if (queueId) localStorage.setItem(LAST_QUEUE_KEY, queueId);
  }, [queueId]);

  useEffect(() => {
    setDrawerOpen(false);
  }, [queueId, tab]);

  return (
    <Ctx.Provider value={{ queues: queues ?? [], queue, refreshQueues: refresh }}>
      <div className="flex h-screen flex-col overflow-hidden bg-cf-bg text-slate-100">
        {/* Top Charcoal Bar (#28292d) */}
        <TopBar
          queue={queue}
          tab={tab}
          health={health}
          onOpenMenu={() => setDrawerOpen(true)}
        />

        <div className="flex min-h-0 flex-1 overflow-hidden">
          {/* Desktop Left Charcoal Sidebar (#242529) */}
          <div className="hidden lg:flex">
            <QueueSidebar
              queues={queues ?? []}
              loaded={!!queues}
              activeId={queueId}
              tab={tab}
              health={health}
              onCreated={refresh}
            />
          </div>

          {/* Mobile Drawer */}
          {drawerOpen && (
            <div className="fixed inset-0 z-40 flex lg:hidden" onMouseDown={() => setDrawerOpen(false)}>
              <div className="fixed inset-0 bg-black/70" />
              <div className="relative z-10 flex h-full" onMouseDown={(e) => e.stopPropagation()}>
                <QueueSidebar
                  queues={queues ?? []}
                  loaded={!!queues}
                  activeId={queueId}
                  tab={tab}
                  health={health}
                  onCreated={refresh}
                  onClose={() => setDrawerOpen(false)}
                />
              </div>
            </div>
          )}

          {/* Main Near-Black Content Area (#151518) */}
          <main className="cf-scroll relative min-h-0 min-w-0 flex-1 overflow-y-auto bg-cf-bg">
            {children}
          </main>
        </div>
      </div>
    </Ctx.Provider>
  );
}

function TopBar({
  queue,
  tab,
  health,
  onOpenMenu,
}: {
  queue: Queue | null;
  tab: Tab;
  health?: Health;
  onOpenMenu: () => void;
}) {
  const tabs: { key: Tab; label: string; icon: React.ReactNode }[] = [
    { key: "documents", label: "Documents", icon: <FileText className="size-4" /> },
    { key: "config", label: "Fields & Rules", icon: <SlidersHorizontal className="size-4" /> },
    { key: "master-data", label: "Master Data", icon: <Database className="size-4" /> },
    { key: "stats", label: "Statistics", icon: <BarChart3 className="size-4" /> },
    { key: "settings", label: "Settings", icon: <Settings className="size-4" /> },
  ];

  const ollama = health?.ollama;
  const engineOk = !!(health?.database && ollama?.reachable && ollama?.model_available);
  const blocked = ollama?.cloud_models_blocked?.length ?? 0;

  return (
    <header className="flex h-[52px] shrink-0 items-stretch border-b border-cf-topbar-border bg-cf-topbar px-4 text-cf-topbar-text">
      <div className="flex items-center gap-2.5 pr-5">
        <button
          onClick={onOpenMenu}
          aria-label="Open queues menu"
          className="rounded-[3px] p-1 text-cf-topbar-muted transition-colors hover:bg-cf-topbar-hover hover:text-cf-topbar-text lg:hidden"
        >
          <Menu className="size-4" />
        </button>

        <Link
          href={queue ? `/?queue=${queue.id}` : "/"}
          className="flex shrink-0 items-center py-1"
          aria-label="Conforma home"
        >
          {/* Official white Conforma logo on Conforma Navy crown (both dark & white themes) */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/brand/conforma-logo-horizontal-white.svg"
            alt="Conforma"
            className="h-[22px] w-auto select-none"
          />
        </Link>
      </div>

      {/* Distinct Conforma Navy Navigation Tabs */}
      {queue ? (
        <nav aria-label="Queue sections" className="flex items-stretch overflow-x-auto">
          {tabs.map((t) => {
            const active = tab === t.key;
            return (
              <Link
                key={t.key}
                href={tabHref(t.key, queue.id)}
                aria-current={active ? "page" : undefined}
                className={cx(
                  "flex items-center gap-2 whitespace-nowrap border-b-2 px-4 pt-[2px] text-[13.5px] font-medium transition-colors",
                  active
                    ? "border-cf-topbar-active bg-white/[0.06] text-cf-topbar-text"
                    : "border-transparent text-cf-topbar-muted hover:bg-cf-topbar-hover hover:text-cf-topbar-text",
                )}
              >
                <span className={cx(active ? "text-cf-topbar-active" : "text-cf-topbar-muted/80")}>{t.icon}</span>
                <span>{t.label}</span>
              </Link>
            );
          })}
        </nav>
      ) : (
        <div className="flex items-center text-[13.5px] text-cf-topbar-muted">Select or create a queue</div>
      )}

      {/* Right Compact Status Indicators & Theme Toggle */}
      <div className="ml-auto flex items-center gap-2">
        <div className="hidden items-center gap-2 xl:flex">
          <div
            className="inline-flex h-[30px] items-center gap-1.5 rounded-[3px] border border-cf-topbar-ctrl-border bg-cf-topbar-ctrl px-3 text-[12.5px] font-medium text-cf-topbar-text"
            title={
              ollama?.error ||
              `Local Ollama loopback${blocked ? ` (${blocked} cloud model${blocked > 1 ? "s" : ""} blocked)` : ""}`
            }
          >
            <span
              className={cx(
                "size-2 rounded-full",
                engineOk ? "bg-[#2bd18a]" : health ? "bg-[#f0b643]" : "bg-slate-400",
              )}
            />
            <span className="max-w-[155px] truncate">{engineOk ? ollama?.model : health ? "Engine offline" : "Checking"}</span>
          </div>
          <span
            className="inline-flex items-center gap-1 px-1 text-[12.5px] font-medium text-cf-topbar-text"
            title="100% local processing — documents never leave this machine"
          >
            <ShieldCheck className="size-4 text-[#2bd18a]" />
            Local
          </span>
        </div>

        <ThemeToggle />
      </div>
    </header>
  );
}

function QueueSidebar({
  queues,
  loaded,
  activeId,
  tab,
  health,
  onCreated,
  onClose,
}: {
  queues: Queue[];
  loaded: boolean;
  activeId: string | null;
  tab: Tab;
  health?: Health;
  onCreated: () => void;
  onClose?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [alphaSort, setAlphaSort] = useState(false);
  const [expanded, setExpanded] = useState(true);

  const sortedQueues = useMemo(() => {
    if (!alphaSort) return queues;
    return [...queues].sort((a, b) => a.name.localeCompare(b.name));
  }, [queues, alphaSort]);

  const totalPending = useMemo(
    () => queues.reduce((acc, q) => acc + (q.counts.to_review || 0), 0),
    [queues],
  );

  const ollama = health?.ollama;
  const engineOk = !!(health?.database && ollama?.reachable && ollama?.model_available);
  const blocked = ollama?.cloud_models_blocked?.length ?? 0;

  return (
    <aside className="flex h-full w-[230px] shrink-0 flex-col border-r border-cf-chrome-line bg-cf-panel">
      {/* Top Sidebar Bar: A-Z sort + circular blue + Add */}
      <div className="flex items-center justify-between border-b border-cf-chrome-line bg-cf-header/55 px-3.5 py-3">
        <button
          type="button"
          onClick={() => setAlphaSort((s) => !s)}
          className={cx(
            "inline-flex items-center gap-1.5 rounded-[3px] px-1.5 py-0.5 text-[13px] font-medium transition-colors",
            alphaSort ? "bg-cf-elevated text-cf-strong" : "text-slate-400 hover:text-slate-100",
          )}
          title={alphaSort ? "Sorted A–Z" : "Sort queues A–Z"}
        >
          <ArrowUpDown className="size-3.5" />
          <span>A–Z</span>
        </button>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setOpen(true)}
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-cf-400 transition-colors hover:text-cf-strong"
          >
            <span className="grid size-[16px] place-items-center rounded-full bg-cf-500/15 text-cf-400">
              <Plus className="size-3 stroke-[3]" />
            </span>
            Add
          </button>
          {onClose && (
            <button
              onClick={onClose}
              aria-label="Close queues drawer"
              className="rounded-[3px] p-1 text-slate-400 hover:bg-cf-hover hover:text-cf-strong lg:hidden"
            >
              <X className="size-4" />
            </button>
          )}
        </div>
      </div>

      {/* Collapsible Queue Tree */}
      <div className="cf-scroll flex-1 overflow-y-auto py-2">
        <button
          type="button"
          onClick={() => setExpanded((e) => !e)}
          className="flex w-full items-center gap-2 px-3.5 py-2 text-left text-[13.5px] font-semibold text-slate-100 transition-colors hover:bg-cf-hover/60"
        >
          <ChevronDown className={cx("size-4 text-cf-400 transition-transform", !expanded && "-rotate-90")} />
          <span className="flex-1 truncate">Queues</span>
          <span className="tabular rounded-full bg-cf-badge px-2 py-[2.5px] text-[11.5px] font-semibold leading-none text-slate-200">
            {totalPending > 0 ? totalPending : queues.length}
          </span>
        </button>

        {expanded && (
          <nav aria-label="Document queues" className="mt-0.5">
            {sortedQueues.map((q) => {
              const active = q.id === activeId;
              const badgeCount = q.counts.to_review > 0 ? q.counts.to_review : q.counts.total;
              return (
                <Link
                  key={q.id}
                  href={tabHref(tab, q.id)}
                  aria-current={active ? "page" : undefined}
                  className={cx(
                    "group flex items-center gap-2 py-[8px] pl-8 pr-3.5 text-[13.5px] transition-colors",
                    active
                      ? "bg-cf-500 font-medium text-white"
                      : "font-normal text-slate-300 hover:bg-cf-hover hover:text-cf-strong",
                  )}
                >
                  <span className="min-w-0 flex-1 truncate">{q.name}</span>
                  {q.counts.importing > 0 && (
                    <LoaderCircle
                      className={cx("size-3.5 shrink-0 animate-spin", active ? "text-white" : "text-cf-400")}
                      aria-label="Importing"
                    />
                  )}
                  <span
                    className={cx(
                      "tabular min-w-[24px] rounded-full px-2 py-[2.5px] text-center text-[11.5px] font-semibold leading-none",
                      active
                        ? "bg-white text-cf-500"
                        : "bg-cf-badge text-slate-300",
                    )}
                    title={
                      q.counts.to_review > 0
                        ? `${q.counts.to_review} waiting for review`
                        : `${q.counts.total} total documents`
                    }
                  >
                    {badgeCount}
                  </span>
                </Link>
              );
            })}

            {!loaded &&
              [0, 1, 2].map((i) => <div key={i} className="mx-3.5 my-1.5 h-7 animate-pulse rounded-[2px] bg-cf-elevated" />)}

            {loaded && queues.length === 0 && (
              <p className="px-7 py-3 text-[13px] text-slate-400">No queues yet. Click Add above.</p>
            )}
          </nav>
        )}
      </div>

      {/* Bottom Steel-Blue Outlined Footer Strip */}
      <div className="border-t border-cf-chrome-line bg-cf-header/45 p-3">
        <div className="rounded-[3px] border border-cf-outline bg-cf-row px-3 py-2.5">
          <div className="flex items-center gap-2 text-[12.5px] font-medium text-slate-200">
            <Cpu className={cx("size-4 shrink-0", engineOk ? "text-valid-500" : "text-warn-400")} />
            <span className="truncate">{engineOk ? ollama?.model : health ? "Model offline" : "Checking engine"}</span>
          </div>
          <p className="mt-0.5 text-[11.5px] text-slate-400">
            Localhost Ollama{blocked > 0 ? `, ${blocked} cloud blocked` : ", offline"}
          </p>
        </div>
      </div>

      <NewQueueModal open={open} onClose={() => setOpen(false)} onCreated={onCreated} />
    </aside>
  );
}

function NewQueueModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: () => void;
}) {
  const router = useRouter();
  const toast = useToast();
  const [name, setName] = useState("");
  const [preset, setPreset] = useState<string>("algerian_invoice");
  const [presets, setPresets] = useState<Preset[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) api.presets().then(setPresets).catch(() => setPresets([]));
  }, [open]);

  const submit = async () => {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const q = await api.createQueue(name.trim(), preset || null);
      onCreated();
      onClose();
      setName("");
      toast("success", "Queue created", q.name);
      router.push(preset ? `/?queue=${q.id}` : `/queues/${q.id}/config`);
    } catch (e) {
      toast("error", "Could not create queue", (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New queue"
      subtitle="Create a queue with its own extraction fields, validation rules, and retention policy."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button onClick={submit} loading={busy} disabled={!name.trim()}>Create queue</Button>
        </>
      }
    >
      <div className="space-y-4">
        <div>
          <Label>Queue name</Label>
          <input
            autoFocus
            className={inputCls}
            value={name}
            placeholder="Supplier invoices, Algiers"
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && submit()}
          />
        </div>
        <div>
          <Label>Starter configuration</Label>
          <div className="space-y-1.5">
            {[
              {
                key: "",
                name: "Blank queue",
                description: "Define the fields and rules yourself.",
                meta: "Custom",
              },
              ...presets.map((p) => ({
                key: p.key,
                name: p.name,
                description: p.description,
                meta: `${p.field_count} fields, ${p.rule_count} rules`,
              })),
            ].map((p) => {
              const selected = preset === p.key;
              return (
                <label
                  key={p.key}
                  className={cx(
                    "flex cursor-pointer gap-2.5 rounded-[3px] border p-3 transition-colors",
                    selected
                      ? "border-cf-500 bg-cf-active/45"
                      : "border-cf-line bg-cf-row hover:border-cf-line-strong",
                  )}
                >
                  <input
                    type="radio"
                    className="mt-1 accent-cf-500"
                    checked={selected}
                    onChange={() => setPreset(p.key)}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-[14px] font-semibold text-cf-strong">{p.name}</p>
                      <span className="tabular text-[12px] text-slate-400">{p.meta}</span>
                    </div>
                    <p className="mt-0.5 text-[13px] leading-snug text-slate-400">{p.description}</p>
                  </div>
                </label>
              );
            })}
          </div>
        </div>
      </div>
    </Modal>
  );
}
