// In-memory router for the artifact build. The page runs in a sandboxed iframe whose URL path is not ours, so the
// current console path lives in memory and is mirrored into the location hash (same-document, no pushState).
import { createContext, useContext, useEffect, useState } from "react";

type Listener = (path: string) => void;
let current = "/";
const listeners = new Set<Listener>();

function normalise(p: string): string {
  if (!p) return "/";
  const i = p.indexOf("#");
  if (i >= 0) p = p.slice(i + 1);
  if (!p.startsWith("/")) p = "/" + p;
  return p;
}

function readHash(): string | null {
  try { const h = window.location.hash; return h && h.length > 1 ? normalise(h.slice(1)) : null; } catch { return null; }
}

function writeHash(path: string) {
  try { if (window.location.hash.slice(1) !== path) window.location.hash = path; } catch { /* not allowed: memory only */ }
}

export function initRouter() {
  current = readHash() ?? "/";
  try {
    window.addEventListener("hashchange", () => {
      const h = readHash();
      if (h && h !== current) { current = h; listeners.forEach((l) => l(current)); }
    });
  } catch { /* ignore */ }
}

export function navigate(to: string, replace = false) {
  const path = normalise(to);
  const changed = path !== current;
  current = path;
  if (!replace && changed) writeHash(path);
  listeners.forEach((l) => l(current));
  if (changed) { try { window.scrollTo(0, 0); } catch { /* ignore */ } }
}

export function getCurrent(): string { return current; }
export function currentSearch(): string { const i = current.indexOf("?"); return i >= 0 ? current.slice(i) : ""; }

export function usePath(): string {
  const [p, setP] = useState(current);
  useEffect(() => {
    const l: Listener = (x) => setP(x);
    listeners.add(l);
    setP(current);
    return () => { listeners.delete(l); };
  }, []);
  return p;
}

export const ParamsCtx = createContext<Record<string, string>>({});
export const useRouteParams = () => useContext(ParamsCtx);
