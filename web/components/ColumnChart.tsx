"use client";
// Single-series column chart: thin columns with a 4px rounded top, one baseline, hairline grid, hover tooltip,
// the highest value labelled, and a table view for screen readers and for reading exact values.
import { useState } from "react";

export type Point = { key: string; label: string; value: number };

function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

export function ColumnChart({ points, format, title, valueLabel }: {
  points: Point[]; format: (v: number) => string; title: string; valueLabel: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const W = 720, H = 220, left = 80, right = 12, top = 18, bottom = 28;
  const max = niceMax(Math.max(0, ...points.map((p) => p.value)));
  const band = (W - left - right) / Math.max(points.length, 1);
  const barW = Math.min(24, band - 2);
  const y = (v: number) => top + (H - top - bottom) * (1 - v / max);
  const ticks = [0, max / 2, max];
  const peak = points.reduce((best, p, i) => (p.value > (points[best]?.value ?? -1) ? i : best), 0);

  return (
    <figure>
      <div className="mb-2 flex items-center justify-between">
        <figcaption className="text-sm font-semibold text-ink">{title}</figcaption>
        <button className="text-xs text-teal underline" onClick={() => setAsTable(!asTable)}>{asTable ? "Show chart" : "Show table"}</button>
      </div>
      {asTable ? (
        <table className="w-full text-sm"><thead><tr className="text-left text-xs text-muted"><th className="py-1">Day</th><th className="py-1 text-right">{valueLabel}</th></tr></thead>
          <tbody>{points.map((p) => <tr key={p.key} className="border-t border-line"><td className="py-1">{p.label}</td><td className="py-1 text-right tabular">{format(p.value)}</td></tr>)}</tbody></table>
      ) : (
        <div className="relative">
          <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={`${title}. Highest ${points[peak]?.label}: ${format(points[peak]?.value ?? 0)}`}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={W - right} y1={y(t)} y2={y(t)} stroke="var(--color-grid)" strokeWidth={1} />
                <text x={left - 8} y={y(t) + 4} textAnchor="end" fontSize={11} fill="var(--color-muted)">{format(t)}</text>
              </g>
            ))}
            {points.map((p, i) => {
              const x = left + band * i + (band - barW) / 2;
              const h = Math.max(0, H - bottom - y(p.value));
              const r = Math.min(4, h);
              const showLabel = i % Math.ceil(points.length / 10) === 0 || i === points.length - 1;
              return (
                <g key={p.key} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                  <rect x={left + band * i} y={top} width={band} height={H - top - bottom} fill="transparent" />
                  {h > 0 && <path d={`M${x},${H - bottom} v${-(h - r)} q0,${-r} ${r},${-r} h${barW - 2 * r} q${r},0 ${r},${r} v${h - r} z`}
                    fill="var(--color-mark)" opacity={hover === null || hover === i ? 1 : 0.55} />}
                  {i === peak && p.value > 0 && <text x={x + barW / 2} y={y(p.value) - 5} textAnchor="middle" fontSize={11} fill="var(--color-body)">{format(p.value)}</text>}
                  {showLabel && <text x={x + barW / 2} y={H - 9} textAnchor="middle" fontSize={11} fill="var(--color-muted)">{p.label}</text>}
                </g>
              );
            })}
            <line x1={left} x2={W - right} y1={H - bottom} y2={H - bottom} stroke="var(--color-line)" strokeWidth={1} />
          </svg>
          {hover !== null && points[hover] && (
            <div className="pointer-events-none absolute -translate-x-1/2 rounded-md border border-line bg-white px-3 py-2 text-xs shadow-sm"
              style={{ left: `${((left + band * hover + band / 2) / W) * 100}%`, top: 0 }}>
              <div className="font-medium text-ink">{points[hover].label}</div>
              <div className="tabular text-body">{valueLabel}: {format(points[hover].value)}</div>
            </div>
          )}
        </div>
      )}
    </figure>
  );
}

export function BarList({ rows, format }: { rows: { key: string; value: number; note?: string }[]; format: (v: number) => string }) {
  const max = Math.max(0, ...rows.map((r) => r.value)) || 1;
  return (
    <ul className="space-y-2.5">
      {rows.map((r) => (
        <li key={r.key} className="grid grid-cols-[minmax(0,14rem)_1fr_auto] items-center gap-3 text-sm" title={r.note}>
          <span className="truncate text-body" title={r.key}>{r.key}</span>
          <span className="h-2.5 rounded-r bg-grid" aria-hidden>
            <span className="block h-2.5 rounded-r bg-mark" style={{ width: `${(r.value / max) * 100}%` }} />
          </span>
          <span className="tabular text-body">{format(r.value)}</span>
        </li>
      ))}
    </ul>
  );
}
