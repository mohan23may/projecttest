// Downloads are refused inside the artifact frame, so an export opens in a panel instead, with the file's text
// selected for copying. lib/api.ts's `download` is rewritten at build time to call showDownload.
import { createRoot, Root } from "react-dom/client";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function close() {
  root?.render(<></>);
}

function Panel({ filename, text }: { filename: string; text: string }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-6" role="dialog" aria-modal="true"
      aria-label={filename} onClick={close}>
      <div className="flex max-h-full w-full max-w-4xl flex-col rounded-lg border border-line bg-white p-5" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold">{filename}</h2>
            <p className="text-xs text-muted">Downloads are not available in this demo; the file&apos;s contents are shown here to copy.</p>
          </div>
          <button type="button" onClick={close} className="rounded-md border border-line px-3 py-1.5 text-sm font-medium text-ink hover:border-teal">Close</button>
        </div>
        <textarea readOnly value={text} aria-label={`${filename} contents`} onFocus={(e) => e.currentTarget.select()}
          className="min-h-[50vh] w-full flex-1 rounded-md border border-line p-3 font-mono text-xs" />
      </div>
    </div>
  );
}

export async function showDownload(blob: Blob, filename: string) {
  const text = await blob.text();
  if (!host) {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  }
  root!.render(<Panel filename={filename} text={text} />);
}
