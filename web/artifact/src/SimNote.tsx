// The persistent note that says the back end is simulated (artifact build only). `compact` is the sidebar's two lines.
import { resetApi } from "../api/browser";

export function SimNote({ dark = false, compact = false }: { dark?: boolean; compact?: boolean }) {
  return (
    <p data-testid="sim-note" className={`${compact ? "" : "mt-4"} text-xs ${dark ? "text-white/60" : "text-muted"}`}>
      {compact ? "Demo data, simulated in your browser." : "Demo: the back end is simulated in your browser. Data resets when the page reloads."}
      {compact ? <br /> : " "}<button type="button" className="underline" onClick={() => resetApi()}>Reset data</button>
    </p>
  );
}
