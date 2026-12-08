// The persistent note that says the back end is simulated (artifact build only).
import { resetApi } from "../api/browser";

export function SimNote({ dark = false }: { dark?: boolean }) {
  return (
    <p data-testid="sim-note" className={`mt-3 text-xs ${dark ? "text-white/60" : "text-muted"}`}>
      Demo: the back end is simulated in your browser. Data is kept in memory and resets when the page reloads.
      {" "}<button type="button" className="underline" onClick={() => resetApi()}>Reset data</button>
    </p>
  );
}
