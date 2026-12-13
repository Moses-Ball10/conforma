"use client";

import { CheckCircle2, CircleX, Info, X } from "lucide-react";
import { createContext, useCallback, useContext, useState } from "react";
import { cx } from "@/lib/format";

type Kind = "success" | "error" | "info";
interface ToastItem {
  id: number;
  kind: Kind;
  title: string;
  body?: string;
}

const ToastCtx = createContext<(kind: Kind, title: string, body?: string) => void>(() => {});

export function useToast() {
  return useContext(ToastCtx);
}

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const push = useCallback((kind: Kind, title: string, body?: string) => {
    const id = Date.now() + Math.random();
    setItems((xs) => [...xs.slice(-3), { id, kind, title, body }]);
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), kind === "error" ? 7000 : 4200);
  }, []);

  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed bottom-4 right-4 z-[100] flex w-88 max-w-[calc(100vw-2rem)] flex-col gap-2"
      >
        {items.map((t) => (
          <div
            key={t.id}
            style={{ boxShadow: "var(--shadow-toast)" }}
            className={cx(
              "pointer-events-auto flex gap-2.5 rounded-[3px] border border-l-[3px] border-cf-line-strong bg-cf-panel px-3.5 py-2.5",
              t.kind === "error"
                ? "border-l-err-500"
                : t.kind === "success"
                  ? "border-l-valid-500"
                  : "border-l-cf-500",
            )}
          >
            {t.kind === "success" && <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-valid-500" />}
            {t.kind === "error" && <CircleX className="mt-0.5 size-4 shrink-0 text-err-500" />}
            {t.kind === "info" && <Info className="mt-0.5 size-4 shrink-0 text-cf-400" />}
            <div className="min-w-0 flex-1">
              <p className="text-[13.5px] font-semibold text-cf-strong">{t.title}</p>
              {t.body && <p className="mt-0.5 break-words text-[12.5px] leading-snug text-slate-300">{t.body}</p>}
            </div>
            <button
              aria-label="Dismiss"
              onClick={() => setItems((xs) => xs.filter((x) => x.id !== t.id))}
              className="self-start rounded-[2px] p-0.5 text-slate-400 hover:bg-cf-hover hover:text-cf-strong"
            >
              <X className="size-3.5" />
            </button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
