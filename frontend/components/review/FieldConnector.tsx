"use client";

import { useEffect, useRef, useState } from "react";

interface Props {
  active: string | null;
  color?: string;
  getFrom: () => HTMLElement | null;
  getTo: () => Element | null;
  getClip: () => HTMLElement | null;
}

interface Geometry {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/**
 * Viewport-space Bezier connector linking the active extracted field row
 * directly to its grounded bounding box on the document scan.
 */
export function FieldConnector({ active, color = "#2BD18A", getFrom, getTo, getClip }: Props) {
  const [geo, setGeo] = useState<Geometry | null>(null);
  const last = useRef("");
  const getters = useRef({ getFrom, getTo, getClip });
  getters.current = { getFrom, getTo, getClip };

  useEffect(() => {
    if (!active) {
      setGeo(null);
      last.current = "";
      return;
    }
    let raf = 0;
    const measure = () => {
      const from = getters.current.getFrom();
      const to = getters.current.getTo();
      const clip = getters.current.getClip();
      let next: Geometry | null = null;
      if (from && to) {
        const a = from.getBoundingClientRect();
        const b = to.getBoundingClientRect();
        const c = clip?.getBoundingClientRect();
        const visible = !c || (b.right > c.left && b.left < c.right && b.bottom > c.top && b.top < c.bottom);
        if (visible && a.height > 0 && b.width > 0) {
          next = {
            x1: a.right,
            y1: a.top + a.height / 2,
            x2: Math.max(c ? c.left + 2 : b.left, b.left),
            y2: b.top + b.height / 2,
          };
        }
      }
      const key = next ? `${next.x1.toFixed(1)},${next.y1.toFixed(1)},${next.x2.toFixed(1)},${next.y2.toFixed(1)}` : "none";
      if (key !== last.current) {
        last.current = key;
        setGeo(next);
      }
      raf = requestAnimationFrame(measure);
    };
    raf = requestAnimationFrame(measure);
    return () => cancelAnimationFrame(raf);
  }, [active]);

  if (!geo) return null;
  const { x1, y1, x2, y2 } = geo;
  const dx = Math.max(46, (x2 - x1) * 0.44);
  const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;

  return (
    <svg className="pointer-events-none fixed inset-0 z-40 h-screen w-screen" aria-hidden>
      <path d={d} fill="none" stroke={color} strokeOpacity={0.22} strokeWidth={7} strokeLinecap="round" />
      <path d={d} fill="none" stroke={color} strokeWidth={2.25} strokeLinecap="round" />
      <path
        d={d}
        fill="none"
        stroke="#ffffff"
        strokeOpacity={0.6}
        strokeWidth={1}
        strokeDasharray="2 7"
        className="cf-connector-flow"
      />
      <circle cx={x1} cy={y1} r={4.5} fill={color} stroke="#ffffff" strokeWidth={1.75} />
      <circle cx={x2} cy={y2} r={4.5} fill={color} stroke="#ffffff" strokeWidth={1.75} />
    </svg>
  );
}
