"use client";
// The signed-in development user, read so that the server render and the first client render agree (null), then
// updated from localStorage. Reading localStorage during render causes a hydration mismatch.
import { useSyncExternalStore } from "react";
import { currentUser } from "./api";

const subscribe = (onChange: () => void) => {
  window.addEventListener("storage", onChange);
  return () => window.removeEventListener("storage", onChange);
};

export function useUser(): string | null {
  return useSyncExternalStore(subscribe, currentUser, () => null);
}
