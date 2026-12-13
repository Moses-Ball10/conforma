"use client";

import { ChevronLeft, ChevronRight, Crosshair, Eye, EyeOff, Maximize, ZoomIn, ZoomOut } from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { api } from "@/lib/api";
import { cx, FIELD_STATE_META, type FieldState } from "@/lib/format";
import type { PageImage, Word } from "@/lib/types";

export interface CanvasBox {
  name: string;
  label: string;
  page: number | null;
  bbox: [number, number, number, number] | null;
  state: FieldState;
}

export interface CanvasHandle {
  scrollContainer: HTMLDivElement | null;
  boxElement: (name: string) => SVGRectElement | null;
  revealBox: (name: string) => void;
}

interface Props {
  runId: string;
  pages: PageImage[];
  page: number;
  onPageChange: (p: number) => void;
  boxes: CanvasBox[];
  activeField: string | null;
  onBoxClick: (name: string) => void;
  words: Word[];
  wordsSource: string | null;
  snapEnabled: boolean;
  onWordClick: (word: Word, append: boolean) => void;
  placeholder?: React.ReactNode;
}

export const DocumentCanvas = forwardRef<CanvasHandle, Props>(function DocumentCanvas(
  {
    runId,
    pages,
    page,
    onPageChange,
    boxes,
    activeField,
    onBoxClick,
    words,
    wordsSource,
    snapEnabled,
    onWordClick,
    placeholder,
  },
  ref,
) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const boxRefs = useRef<Record<string, SVGRectElement | null>>({});
  const [containerW, setContainerW] = useState(900);
  const [zoom, setZoom] = useState(1);
  const [showWords, setShowWords] = useState(true);
  const [hoverWord, setHoverWord] = useState<number | null>(null);
  const meta = pages.find((p) => p.page === page) ?? pages[0];

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setContainerW(el.clientWidth));
    ro.observe(el);
    setContainerW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      setZoom((z) => {
        const delta = e.deltaY < 0 ? 0.12 : -0.12;
        return Math.min(3, Math.max(0.45, +(z + delta).toFixed(2)));
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const fit = meta ? Math.min((containerW - 84) / meta.width, 1.85) : 1;
  const scale = fit * zoom;
  const w = meta ? meta.width * scale : 0;
  const h = meta ? meta.height * scale : 0;

  useImperativeHandle(
    ref,
    () => ({
      scrollContainer: scrollRef.current,
      boxElement: (name) => boxRefs.current[name] ?? null,
      revealBox: (name) => {
        const box = boxes.find((b) => b.name === name);
        const el = scrollRef.current;
        if (!box?.bbox || !el) return;
        const [x1, y1, x2, y2] = box.bbox;
        const top = y1 * h + 28;
        const bottom = y2 * h + 28;
        const left = x1 * w;
        const right = x2 * w;
        const viewTop = el.scrollTop;
        const viewBottom = viewTop + el.clientHeight;
        if (top < viewTop + 48 || bottom > viewBottom - 48) {
          el.scrollTo({ top: Math.max(0, (top + bottom) / 2 - el.clientHeight / 2), behavior: "smooth" });
        }
        if (left < el.scrollLeft || right > el.scrollLeft + el.clientWidth) {
          el.scrollTo({ left: Math.max(0, (left + right) / 2 - el.clientWidth / 2), behavior: "smooth" });
        }
      },
    }),
    [boxes, h, w],
  );

  const pageBoxes = boxes.filter((b) => b.bbox && b.page === page);
  const activeBox = pageBoxes.find((b) => b.name === activeField) ?? null;

  const placeTagBelow = (() => {
    if (!activeBox?.bbox) return false;
    const [ax1, ay1, ax2] = activeBox.bbox;
    if (ay1 < 0.04) return true;
    return pageBoxes.some((b) => {
      if (b.name === activeBox.name || !b.bbox) return false;
      const [bx1, , bx2, by2] = b.bbox;
      const horizOverlap = bx1 < ax2 + 0.04 && bx2 > ax1 - 0.04;
      return horizOverlap && by2 <= ay1 + 0.01 && ay1 - by2 < 0.036;
    });
  })();

  return (
    <div className="cf-canvas-bg flex min-w-0 flex-1 flex-col">
      {/* Distinct Banded Viewer Toolbar */}
      <div className="flex h-[44px] shrink-0 items-center gap-1.5 border-b border-cf-line bg-cf-header px-4 text-slate-200">
        <button
          aria-label="Previous page"
          className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-cf-hover hover:text-cf-strong disabled:opacity-30"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
        >
          <ChevronLeft className="size-4" />
        </button>
        <select
          aria-label="Page selector"
          value={page}
          onChange={(e) => onPageChange(Number(e.target.value))}
          className="h-[30px] rounded-[3px] border border-cf-line-strong bg-cf-input px-2.5 text-[13px] font-medium text-slate-100 focus:border-cf-500"
        >
          {pages.map((p) => (
            <option key={p.page} value={p.page}>
              Page {p.page} / {pages.length}
            </option>
          ))}
          {!pages.length && <option>No pages</option>}
        </select>
        <button
          aria-label="Next page"
          className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-cf-hover hover:text-cf-strong disabled:opacity-30"
          disabled={page >= pages.length}
          onClick={() => onPageChange(page + 1)}
        >
          <ChevronRight className="size-4" />
        </button>

        <div className="mx-1.5 h-4 w-px bg-cf-line-strong" />

        <button
          aria-label="Zoom out"
          className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-cf-hover hover:text-cf-strong"
          onClick={() => setZoom((z) => Math.max(0.45, +(z - 0.15).toFixed(2)))}
          title="Zoom out"
        >
          <ZoomOut className="size-4" />
        </button>
        <span className="tabular w-12 text-center text-[13px] font-medium text-slate-200">{Math.round(scale * 100)}%</span>
        <button
          aria-label="Zoom in"
          className="rounded-[3px] p-1 text-slate-400 transition-colors hover:bg-cf-hover hover:text-cf-strong"
          onClick={() => setZoom((z) => Math.min(3, +(z + 0.15).toFixed(2)))}
          title="Zoom in"
        >
          <ZoomIn className="size-4" />
        </button>
        <button
          className="ml-0.5 inline-flex items-center gap-1.5 rounded-[3px] px-2.5 py-1 text-[12.5px] font-medium text-slate-300 transition-colors hover:bg-cf-hover hover:text-cf-strong"
          onClick={() => setZoom(1)}
          title="Fit page to width"
        >
          <Maximize className="size-3.5" /> Fit
        </button>

        <div className="ml-auto flex items-center gap-2">
          {snapEnabled && activeField && (
            <span className="hidden items-center gap-1.5 rounded-[3px] border border-cf-outline bg-cf-input px-2.5 py-1 text-[12.5px] font-medium text-slate-200 xl:inline-flex">
              <Crosshair className="size-3.5 text-cf-400" />
              Click word to capture (Shift+click appends)
            </span>
          )}
          <button
            onClick={() => setShowWords((s) => !s)}
            className={cx(
              "inline-flex items-center gap-1.5 rounded-[3px] border px-2.5 py-1 text-[12.5px] font-medium transition-colors",
              showWords
                ? "border-cf-outline bg-cf-input text-slate-100 hover:border-cf-outline-hover"
                : "border-transparent text-slate-400 hover:bg-cf-hover hover:text-cf-strong",
            )}
            title={`Word layer: ${wordsSource ?? "none"}`}
          >
            {showWords ? <Eye className="size-3.5 text-cf-400" /> : <EyeOff className="size-3.5" />}
            OCR Layer{wordsSource ? ` (${wordsSource})` : ""}
          </button>
        </div>
      </div>

      {/* Document Scroll Stage */}
      <div ref={scrollRef} className="cf-scroll relative min-h-0 flex-1 overflow-auto">
        {meta ? (
          <div className="px-10 py-7" style={{ width: Math.max(w + 80, containerW) }}>
            <div
              className="cf-page-shadow relative mx-auto rounded-[4px] bg-white ring-1 ring-cf-900/10"
              style={{ width: w, height: h }}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={api.pageUrl(runId, meta.page)}
                alt={`Page ${meta.page}`}
                width={w}
                height={h}
                draggable={false}
                className="absolute inset-0 h-full w-full select-none rounded-[4px]"
              />
              <svg viewBox="0 0 1 1" preserveAspectRatio="none" className="absolute inset-0 h-full w-full">
                {showWords &&
                  words.map((wd, i) => (
                    <rect
                      key={i}
                      x={wd.b[0]}
                      y={wd.b[1]}
                      width={Math.max(0.002, wd.b[2] - wd.b[0])}
                      height={Math.max(0.002, wd.b[3] - wd.b[1])}
                      vectorEffect="non-scaling-stroke"
                      className={cx(snapEnabled && activeField ? "cursor-crosshair" : "cursor-default")}
                      fill={hoverWord === i ? "rgba(0, 103, 195, 0.18)" : "rgba(0, 103, 195, 0.025)"}
                      stroke={hoverWord === i ? "#0067c3" : "transparent"}
                      strokeWidth={1.2}
                      onMouseEnter={() => setHoverWord(i)}
                      onMouseLeave={() => setHoverWord(null)}
                      onMouseDown={(e) => {
                        if (!snapEnabled || !activeField) return;
                        e.preventDefault();
                        onWordClick(wd, e.shiftKey);
                      }}
                    >
                      <title>{wd.t}</title>
                    </rect>
                  ))}

                {pageBoxes.map((b) => {
                  const [x1, y1, x2, y2] = b.bbox!;
                  const isActive = b.name === activeField;
                  const colors = FIELD_STATE_META[b.state];
                  const pad = 0.003;
                  return (
                    <rect
                      key={b.name}
                      ref={(el) => {
                        boxRefs.current[b.name] = el;
                      }}
                      x={x1 - pad}
                      y={y1 - pad}
                      width={x2 - x1 + 2 * pad}
                      height={y2 - y1 + 2 * pad}
                      rx={0.0025}
                      vectorEffect="non-scaling-stroke"
                      fill={isActive ? colors.activeFill : colors.fill}
                      stroke={isActive ? colors.activeStroke : colors.stroke}
                      strokeWidth={isActive ? 2.5 : 1.5}
                      className="cursor-pointer"
                      style={{ pointerEvents: snapEnabled && activeField ? "none" : "auto" }}
                      onMouseDown={(e) => {
                        e.preventDefault();
                        onBoxClick(b.name);
                      }}
                    >
                      <title>{b.label}</title>
                    </rect>
                  );
                })}
              </svg>

              {/* Floating field badge anchored cleanly outside active box */}
              {activeBox?.bbox && (
                <div
                  className={cx(
                    "pointer-events-none absolute z-10 whitespace-nowrap rounded-[2px] px-2 py-0.5 text-[12px] font-semibold shadow-md",
                    !placeTagBelow && "-translate-y-full",
                    FIELD_STATE_META[activeBox.state].tagCls,
                  )}
                  style={{
                    left: `${Math.max(0, Math.min(86, activeBox.bbox[0] * 100))}%`,
                    top: placeTagBelow
                      ? `calc(${activeBox.bbox[3] * 100}% + 5px)`
                      : `calc(${activeBox.bbox[1] * 100}% - 5px)`,
                  }}
                >
                  {activeBox.label}
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className="grid h-full place-items-center p-10">{placeholder}</div>
        )}
      </div>
    </div>
  );
});
