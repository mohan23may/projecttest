// Web Storage for the artifact build. In a sandboxed iframe without allow-same-origin, reading window.localStorage
// throws; elsewhere it may be missing or full. Each store is tried once and replaced by an in-memory one if it fails.
class MemoryStorage implements Storage {
  private m = new Map<string, string>();
  get length() { return this.m.size; }
  clear() { this.m.clear(); }
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null; }
  key(i: number) { return Array.from(this.m.keys())[i] ?? null; }
  removeItem(k: string) { this.m.delete(k); }
  setItem(k: string, v: string) { this.m.set(k, String(v)); }
}

function usable(name: "localStorage" | "sessionStorage"): Storage | null {
  try {
    const s = window[name];
    const probe = "__artifact_probe__";
    s.setItem(probe, "1");
    s.removeItem(probe);
    return s;
  } catch {
    return null;
  }
}

export function installStorage() {
  for (const name of ["localStorage", "sessionStorage"] as const) {
    if (usable(name)) continue;
    const mem = new MemoryStorage();
    try {
      Object.defineProperty(window, name, { configurable: true, enumerable: true, get: () => mem });
    } catch { /* the bundle also reads storage through safeStorage() */ }
    (globalThis as Record<string, unknown>)[`__artifact_${name}`] = mem;
  }
}

// Used by the build-time rewrite of `window.localStorage` / `window.sessionStorage` in the console sources, so a
// browser that does not let the property be replaced still works.
export function safeStorage(name: "localStorage" | "sessionStorage"): Storage {
  const fallback = (globalThis as Record<string, unknown>)[`__artifact_${name}`] as Storage | undefined;
  if (fallback) return fallback;
  return usable(name) ?? installed(name);
}

function installed(name: "localStorage" | "sessionStorage"): Storage {
  const mem = new MemoryStorage();
  (globalThis as Record<string, unknown>)[`__artifact_${name}`] = mem;
  return mem;
}
