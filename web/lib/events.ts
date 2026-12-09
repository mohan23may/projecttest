// The commit signal: lib/api.ts announces every successful change, so the assistant panel re-plans and marks the step
// it belongs to as done (docs/ASSISTANT.md). Only the method and the path are sent, never a body.
export const MUTATED = "console:mutated";

export function announceMutation(method: string, path: string) {
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent(MUTATED, { detail: { method, path: path.split("?")[0] } }));
}
