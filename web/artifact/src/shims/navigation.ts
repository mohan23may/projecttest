// next/navigation for the artifact build, over the in-memory router.
import { currentSearch, getCurrent, navigate, usePath, useRouteParams } from "../router";

const router = {
  push: (to: string) => navigate(to),
  replace: (to: string) => navigate(to, true),
  back: () => { try { window.history.back(); } catch { /* ignore */ } },
  forward: () => { try { window.history.forward(); } catch { /* ignore */ } },
  refresh: () => navigate(getCurrent(), true),
  prefetch: () => undefined,
};

export function useRouter() {
  return router;
}

export function usePathname(): string {
  return usePath().split("?")[0];
}

export function useParams<T extends Record<string, string> = Record<string, string>>(): T {
  return useRouteParams() as T;
}

export function useSearchParams(): URLSearchParams {
  usePath();
  return new URLSearchParams(currentSearch());
}

export function redirect(to: string): never {
  navigate(to, true);
  throw new Error(`redirect to ${to}`);
}

export function notFound(): never {
  throw new Error("not found");
}
