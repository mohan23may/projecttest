"use client";
// The signed-in user, read so that the server render and the first client render agree (null), then updated:
// in mock mode from localStorage (development sign-in), in oidc mode from GET /v1/me (kept in memory, never stored).
import { useEffect, useSyncExternalStore } from "react";
import { AUTH_MODE, currentUser, loadMe, onUserChange } from "./api";

let requested = false;

const subscribe = (onChange: () => void) => {
  if (AUTH_MODE === "oidc") return onUserChange(onChange);
  window.addEventListener("storage", onChange);
  return () => window.removeEventListener("storage", onChange);
};

export function useUser(): string | null {
  useEffect(() => {
    if (AUTH_MODE === "oidc" && !requested) { requested = true; void loadMe(); }
  }, []);
  return useSyncExternalStore(subscribe, currentUser, () => null);
}
