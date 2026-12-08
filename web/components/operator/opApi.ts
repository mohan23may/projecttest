// Operator routes (/v1/internal/...) are behind the operator key, not a tenant role. The key is sent as X-Operator-Key.
import { api } from "@/lib/api";

export type OpApi = <T>(path: string, init?: RequestInit) => Promise<T>;

export const opApi = (key: string): OpApi => (path, init) =>
  api(path, { ...init, headers: { ...(init?.headers ?? {}), "X-Operator-Key": key } });
