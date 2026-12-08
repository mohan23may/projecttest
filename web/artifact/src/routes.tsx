// The app router's route table, generated at build time from the files under web/app (build.mjs, module
// "artifact:routes"): every page.tsx, with the layout.tsx files of its folders around it (the root layout, which
// renders <html> and <body>, is left out). Folders named [x] are dynamic segments, [...x] catch-alls and (x) route
// groups, as in Next.js. A static segment wins over a dynamic one.
import { ComponentType, ReactNode } from "react";
// @ts-expect-error: virtual module made by build.mjs
import { ROUTE_FILES } from "artifact:routes";

type Layout = ComponentType<{ children: ReactNode }>;
type RouteFile = { path: string; page: ComponentType; layouts: Layout[] };
export type Match = { layouts: Layout[]; page: ComponentType | null; params: Record<string, string> };

const routes = (ROUTE_FILES as RouteFile[]).map((r) => ({ ...r, segs: r.path.split("/").filter(Boolean) }));
export const ROUTES = routes.map((r) => r.path);

function tryMatch(segs: string[], parts: string[]): { params: Record<string, string>; score: number[] } | null {
  const params: Record<string, string> = {};
  const score: number[] = [];
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    const catchAll = s.match(/^\[\[?\.\.\.(\w+)\]?\]$/);
    if (catchAll) {
      if (i >= parts.length && !s.startsWith("[[")) return null;
      params[catchAll[1]] = parts.slice(i).map(decodeURIComponent).join("/");
      score.push(0);
      return { params, score };
    }
    if (i >= parts.length) return null;
    const dyn = s.match(/^\[(\w+)\]$/);
    if (dyn) { params[dyn[1]] = decodeURIComponent(parts[i]); score.push(1); }
    else if (s === parts[i]) score.push(2);
    else return null;
  }
  return parts.length === segs.length ? { params, score } : null;
}

const better = (a: number[], b: number[]) => { for (let i = 0; i < Math.max(a.length, b.length); i++) { const d = (a[i] ?? -1) - (b[i] ?? -1); if (d) return d > 0; } return false; };

// The layouts that would wrap a page at this path (used for "not found" inside a section, e.g. /p/x/unknown).
function layoutsFor(parts: string[]): [Layout[], Record<string, string>] {
  let best: Layout[] = [], params: Record<string, string> = {}, depth = -1;
  for (const r of routes) {
    const prefix = r.segs.slice(0, -1);
    const m = prefix.length > depth && prefix.length <= parts.length ? tryMatch(prefix, parts.slice(0, prefix.length)) : null;
    if (m && r.layouts.length) { best = r.layouts; params = m.params; depth = prefix.length; }
  }
  return [best, params];
}

export function match(path: string): Match {
  const parts = (path.split("?")[0].split("#")[0]).split("/").filter(Boolean);
  let found: { r: (typeof routes)[number]; params: Record<string, string>; score: number[] } | null = null;
  for (const r of routes) {
    const m = tryMatch(r.segs, parts);
    if (m && (!found || better(m.score, found.score))) found = { r, ...m };
  }
  if (found) return { layouts: found.r.layouts, page: found.r.page, params: found.params };
  const [layouts, params] = layoutsFor(parts);
  return { layouts, page: null, params };
}
