"use client";

import { LoaderCircle, X } from "lucide-react";
import { useEffect } from "react";
import { cx, STATUS_META } from "@/lib/format";
import type { RunStatus, Severity } from "@/lib/types";

/**
 * Minimalist dark enterprise buttons: crisp 3px radius, steel-blue outlines (#354c5c),
 * solid primary blue (#0067c3), valid green (#28b45c). No gradients or bubbly corners.
 */
export function Button({
  variant = "primary",
  size = "md",
  className,
  loading,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "valid" | "secondary" | "ghost" | "danger" | "navy";
  size?: "sm" | "md";
  loading?: boolean;
}) {
  const styles = {
    primary:
      "bg-cf-500 text-white border border-cf-500 hover:bg-[#0e76d4] hover:border-[#0e76d4] active:bg-cf-600 disabled:bg-cf-elevated disabled:border-cf-line disabled:text-slate-500",
    valid:
      "bg-valid-500 text-white border border-valid-500 hover:bg-valid-600 active:bg-valid-700 disabled:bg-cf-elevated disabled:border-cf-line disabled:text-slate-500",
    secondary:
      "bg-cf-input text-slate-100 border border-cf-outline hover:border-cf-outline-hover hover:bg-cf-btn-hover disabled:opacity-45",
    ghost: "text-slate-300 border border-transparent hover:bg-cf-hover hover:text-cf-strong disabled:text-slate-600",
    danger:
      "bg-transparent text-err-300 border border-err-500/45 hover:bg-err-500/15 hover:border-err-400 hover:text-err-100 disabled:opacity-45",
    navy: "bg-cf-row text-slate-200 border border-cf-line-strong hover:bg-cf-hover hover:text-cf-strong disabled:opacity-45",
  }[variant];

  return (
    <button
      {...props}
      disabled={props.disabled || loading}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-[3px] font-medium transition-colors disabled:cursor-not-allowed",
        size === "sm" ? "h-[33px] px-3.5 text-[13px]" : "h-[38px] px-4 text-[14px]",
        styles,
        className,
      )}
    >
      {loading && <LoaderCircle className="size-3.5 animate-spin" />}
      {children}
    </button>
  );
}

/** Compact graphite pill status badge with colored dot / hollow ring / spinner ring. */
export function StatusBadge({
  status,
  className,
}: {
  status: RunStatus;
  onDark?: boolean;
  className?: string;
}) {
  const meta = STATUS_META[status];
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-[4px] text-[12.5px] font-medium leading-none whitespace-nowrap",
        meta.cls,
        className,
      )}
    >
      {status === "IMPORTING" ? (
        <LoaderCircle className="size-3.5 animate-spin text-cf-400" />
      ) : (
        <span className={cx("size-[7.5px] shrink-0 rounded-full", meta.dot)} />
      )}
      {meta.label}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  const cls = {
    error: "bg-cf-pill text-err-300",
    warning: "bg-cf-pill text-warn-300",
    info: "bg-cf-pill text-info-300",
  }[severity];
  const dot = {
    error: "bg-err-500",
    warning: "bg-warn-400",
    info: "bg-info-500",
  }[severity];
  const label = { error: "Error", warning: "Warning", info: "Info" }[severity];
  return (
    <span className={cx("inline-flex items-center gap-1.5 rounded-full px-2.5 py-[3px] text-[12px] font-medium", cls)}>
      <span className={cx("size-[7px] rounded-full", dot)} />
      {label}
    </span>
  );
}

export function Card({ className, children }: { className?: string; children: React.ReactNode }) {
  return <section className={cx("cf-card-depth overflow-hidden rounded-[3px] border border-cf-line bg-cf-row", className)}>{children}</section>;
}

export function CardHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-cf-line bg-cf-header px-5 py-3.5">
      <div className="min-w-0">
        <h2 className="text-[15px] font-semibold text-cf-strong">{title}</h2>
        {subtitle && <p className="mt-0.5 text-[13px] text-slate-400">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

/**
 * Full-width workspace page shelf separating page identity & primary controls
 * from the recessed canvas and content cards below.
 */
export function PageHeader({
  icon,
  title,
  subtitle,
  actions,
  children,
  sticky,
  highlight,
  maxWidth = "max-w-[1440px]",
}: {
  icon?: React.ReactNode;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  children?: React.ReactNode;
  sticky?: boolean;
  highlight?: boolean;
  maxWidth?: string;
}) {
  return (
    <div
      className={cx(
        "border-b transition-colors",
        sticky && "sticky top-0 z-20",
        highlight
          ? "border-cf-500 bg-cf-active"
          : "border-cf-line bg-cf-page-header",
      )}
    >
      <div className={cx("mx-auto px-6 py-4 lg:px-7", maxWidth)}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3.5">
            {icon && (
              <div className="grid size-9 shrink-0 place-items-center rounded-[3px] border border-cf-line-strong bg-cf-header text-cf-400">
                {icon}
              </div>
            )}
            <div className="min-w-0">
              <div className="text-[19px] font-bold tracking-[-0.015em] text-cf-strong">{title}</div>
              {subtitle && <p className="mt-0.5 text-[13.5px] text-slate-400">{subtitle}</p>}
            </div>
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
        {children}
      </div>
    </div>
  );
}

export function Modal({
  open,
  onClose,
  title,
  subtitle,
  children,
  footer,
  wide,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/70 p-4" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        className={cx(
          "flex max-h-[90vh] w-full flex-col overflow-hidden rounded-[4px] border border-cf-line-strong bg-cf-panel text-slate-100",
          wide ? "max-w-4xl" : "max-w-lg",
        )}
        style={{ boxShadow: "var(--shadow-modal)" }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-cf-line bg-cf-header px-5 py-4">
          <div className="min-w-0">
            <h3 className="text-[16px] font-semibold text-cf-strong">{title}</h3>
            {subtitle && <p className="mt-0.5 text-[13px] text-slate-400">{subtitle}</p>}
          </div>
          <button
            onClick={onClose}
            aria-label="Close"
            className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-cf-hover hover:text-cf-strong"
          >
            <X className="size-4" />
          </button>
        </div>
        <div className="cf-scroll overflow-y-auto px-5 py-4">{children}</div>
        {footer && (
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-cf-line bg-cf-header px-5 py-3">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

export function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={cx(
        "relative inline-flex h-[18px] w-8 shrink-0 items-center rounded-full border transition-colors",
        checked ? "border-cf-500 bg-cf-500" : "border-cf-line-strong bg-cf-bg",
      )}
    >
      <span
        className={cx(
          "inline-block size-3 rounded-full bg-white transition-transform",
          checked ? "translate-x-[15px]" : "translate-x-[2px]",
        )}
      />
    </button>
  );
}

export const inputCls =
  "h-[36px] w-full rounded-[3px] border border-cf-line-strong bg-cf-input px-3 text-[14px] text-slate-100 placeholder:text-slate-500 transition-colors hover:border-cf-input-hover focus:border-cf-500 focus:outline-none";

export function Label({ children }: { children: React.ReactNode }) {
  return <label className="mb-1.5 block text-[13px] font-medium text-slate-300">{children}</label>;
}

export function EmptyState({
  icon,
  title,
  body,
  action,
}: {
  icon: React.ReactNode;
  title: string;
  body?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
      <div className="mb-3 grid size-10 place-items-center rounded-[3px] border border-cf-line bg-cf-panel text-slate-400">
        {icon}
      </div>
      <h3 className="text-[15px] font-semibold text-slate-100">{title}</h3>
      {body && <p className="mt-1 max-w-md text-[13.5px] leading-relaxed text-slate-400">{body}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
