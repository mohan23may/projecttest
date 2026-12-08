"use client";
// Single-series column chart: thin columns with a 4px rounded top, one baseline, hairline grid, hover tooltip,
// the highest value labelled, and a table view for screen readers and for reading exact values.
import { useEffect, useRef, useState } from "react";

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
        <button className="rounded-md px-2 py-1 text-xs font-medium text-muted hover:bg-slate-100 hover:text-ink" onClick={() => setAsTable(!asTable)}>{asTable ? "Show chart" : "Show table"}</button>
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

// Stacked columns for two or three series on one axis (never a second axis), with a legend, a 2px surface gap between
// segments, a hover tooltip listing every series and a table view.
export type Series = { key: string; label: string; color: string };
export type StackPoint = { key: string; label: string; values: number[] };

export function StackedColumns({ points, series, format, title, height = 220, compactAxis, bare }: {
  points: StackPoint[]; series: Series[]; format: (v: number) => string; title: string; height?: number; compactAxis?: (v: number) => string; bare?: boolean }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  // Drawn at the container's real width, so text keeps its size at every layout width.
  const box = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(720);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(240, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, [asTable, points.length]);
  const H = height, left = 48, right = 8, top = 14, bottom = 26;
  const totals = points.map((p) => p.values.reduce((a, b) => a + b, 0));
  const max = niceMax(Math.max(0, ...totals));
  const band = (W - left - right) / Math.max(points.length, 1);
  const barW = Math.max(4, Math.min(28, band * 0.55));
  const y = (v: number) => top + (H - top - bottom) * (1 - v / max);
  const ticks = [0, max / 2, max];
  const axis = compactAxis ?? format;
  return (
    <figure>
      <div className={`mb-3 flex flex-wrap items-center gap-2 ${bare ? "justify-end" : "justify-between"}`}>
        <figcaption className={bare ? "sr-only" : "text-[13px] font-semibold text-ink"}>{title}</figcaption>
        <div className="flex items-center gap-3">
          {series.length > 1 && <ul className="flex items-center gap-3 text-xs text-muted" aria-label="Legend">
            {series.map((s) => <li key={s.key} className="flex items-center gap-1.5"><span aria-hidden className="h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />{s.label}</li>)}
          </ul>}
          <button className="rounded-md px-2 py-1 text-xs font-medium text-muted hover:bg-slate-100 hover:text-ink" onClick={() => setAsTable(!asTable)}>{asTable ? "Chart" : "Table"}</button>
        </div>
      </div>
      {asTable ? (
        <div className="max-h-64 overflow-auto"><table className="w-full text-[13px]"><thead><tr className="text-left text-xs text-muted"><th className="py-1 font-medium">Day</th>
          {series.map((s) => <th key={s.key} className="py-1 text-right font-medium">{s.label}</th>)}</tr></thead>
          <tbody>{points.map((p) => <tr key={p.key} className="border-t border-line"><td className="py-1">{p.label}</td>
            {p.values.map((v, i) => <td key={i} className="py-1 text-right tabular">{format(v)}</td>)}</tr>)}</tbody></table></div>
      ) : !points.length ? (
        <div className="grid place-items-center rounded-lg bg-slate-50 text-[13px] text-muted" style={{ height: H * 0.8 }}>No traffic in this window yet.</div>
      ) : (
        <div className="relative" ref={box}>
          <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} className="block w-full" role="img" aria-label={title}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={W - right} y1={y(t)} y2={y(t)} stroke="var(--color-grid)" strokeWidth={1} />
                <text x={left - 8} y={y(t) + 4} textAnchor="end" fontSize={11} fill="var(--color-muted)">{axis(t)}</text>
              </g>
            ))}
            {points.map((p, i) => {
              const x = left + band * i + (band - barW) / 2;
              let acc = 0;
              const showLabel = i % Math.ceil(points.length / Math.max(2, Math.floor(W / 70))) === 0;
              const lastNonZero = p.values.map((v, k) => (v > 0 ? k : -1)).reduce((a, b) => Math.max(a, b), -1);
              return (
                <g key={p.key} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                  <rect x={left + band * i} y={top} width={band} height={H - top - bottom} fill="transparent" />
                  {p.values.map((v, k) => {
                    if (v <= 0) return null;
                    const y0 = y(acc), y1 = y(acc + v);
                    acc += v;
                    const h = Math.max(1, y0 - y1 - (k > 0 ? 2 : 0));
                    const yy = y0 - (k > 0 ? 2 : 0) - h;
                    const r = k === lastNonZero ? Math.min(4, h, barW / 2) : 0;
                    const d = r ? `M${x},${yy + h} v${-(h - r)} q0,${-r} ${r},${-r} h${barW - 2 * r} q${r},0 ${r},${r} v${h - r} z` : `M${x},${yy + h} v${-h} h${barW} v${h} z`;
                    return <path key={k} d={d} fill={series[k].color} opacity={hover === null || hover === i ? 1 : 0.5} />;
                  })}
                  {showLabel && <text x={x + barW / 2} y={H - 8} textAnchor="middle" fontSize={11} fill="var(--color-muted)">{p.label}</text>}
                </g>
              );
            })}
            <line x1={left} x2={W - right} y1={H - bottom} y2={H - bottom} stroke="var(--color-line)" strokeWidth={1} />
          </svg>
          {hover !== null && points[hover] && (
            <div className="pointer-events-none absolute z-10 min-w-36 -translate-x-1/2 rounded-lg border border-line bg-white px-3 py-2 text-xs shadow-[var(--shadow-pop)]"
              style={{ left: `${Math.min(88, Math.max(12, ((left + band * hover + band / 2) / W) * 100))}%`, top: 0 }}>
              <div className="mb-1 font-medium text-ink">{points[hover].label}</div>
              {series.map((s, k) => <div key={s.key} className="flex items-center justify-between gap-4 text-body">
                <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />{s.label}</span>
                <span className="tabular">{format(points[hover].values[k])}</span></div>)}
              {series.length > 1 && <div className="mt-1 flex justify-between gap-4 border-t border-line pt-1 font-medium text-ink"><span>Total</span><span className="tabular">{format(totals[hover])}</span></div>}
            </div>
          )}
        </div>
      )}
    </figure>
  );
}

// Series colours: the accent first, then aqua (validated pair, docs: dataviz skill). Text never wears them.
export const SERIES = ["#4f46e5", "#00b894", "#f2a600"];

export function Sparkline({ values, color = SERIES[0], height = 28 }: { values: number[]; color?: string; height?: number }) {
  if (values.length < 2) return null;
  const W = 120, max = Math.max(...values, 1);
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * W},${height - 2 - (v / max) * (height - 4)}`).join(" ");
  return <svg viewBox={`0 0 ${W} ${height}`} className="h-7 w-full" aria-hidden preserveAspectRatio="none">
    <polyline points={pts} fill="none" stroke={color} strokeWidth={2} vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round" /></svg>;
}
