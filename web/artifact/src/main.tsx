// Entry point of the artifact build: storage fallback, then the in-browser API behind window.fetch, then the console.
import { installStorage } from "./storage";
import { installApi } from "../api/browser";
import { createRoot } from "react-dom/client";
import { Component, ReactNode, useEffect, useState } from "react";
import { initRouter, navigate, ParamsCtx, usePath } from "./router";
import { match } from "./routes";

installStorage();
installApi();
initRouter();

function NotFound() {
  return (
    <main className="mx-auto max-w-xl px-6 py-16">
      <h1 className="text-2xl font-semibold">Page not found</h1>
      <p className="mt-2 text-sm text-muted">This page does not exist in the console.</p>
      <a className="mt-4 inline-block text-sm text-teal underline" href="#/projects"
        onClick={(e) => { e.preventDefault(); navigate("/projects"); }}>Back to projects</a>
    </main>
  );
}

class Boundary extends Component<{ children: ReactNode; path: string }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidUpdate(prev: { path: string }) { if (prev.path !== this.props.path && this.state.error) this.setState({ error: null }); }
  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="m-8 rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900">
          <strong className="font-semibold">Error</strong>: {this.state.error.message}
        </div>
      );
    }
    return this.props.children;
  }
}

// window.location.reload() in the console sources is rewritten to this at build time: reloading the frame would
// lose the in-memory API, so the current screen is mounted again instead.
let remount: () => void = () => undefined;
(globalThis as Record<string, unknown>).__artifactReload = () => remount();

function App() {
  const path = usePath();
  const [key, setKey] = useState(0);
  useEffect(() => { remount = () => setKey((k) => k + 1); }, []);
  const m = match(path);
  const Page = m.page ?? NotFound;
  const body = m.layouts.reduceRight<ReactNode>((inner, L) => <L>{inner}</L>, <Page />);
  return (
    <Boundary path={path}>
      <ParamsCtx.Provider value={m.params}>
        <div key={`${key}`} className="contents">{body}</div>
      </ParamsCtx.Provider>
    </Boundary>
  );
}

const root = document.getElementById("root")!;
createRoot(root).render(<App />);
