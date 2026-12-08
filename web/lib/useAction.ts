"use client";
import { useState } from "react";

// Runs a change against the API: tracks busy and the last error, then calls `after` (usually a reload) on success.
export function useAction(after?: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async <T,>(f: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    try { const r = await f(); setError(null); after?.(); return r; }
    catch (e) { setError(e); return undefined; }
    finally { setBusy(false); }
  };
  return { busy, error, run, setError };
}
