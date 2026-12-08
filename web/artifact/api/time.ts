// Strictly increasing timestamps for created_at columns, so "newest first" orders are stable.
import { wall } from "./core";

let last = 0;

export function stamp(): number {
  const t = wall();
  last = t > last ? t : last + 0.000001;
  return last;
}
