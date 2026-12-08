"use client";
// Product and SKU catalogue (F.4): what is sold, with the catalogue's version and checksum from Git.
import { useState } from "react";
import { api, qs } from "@/lib/api";
import { Catalogue } from "@/lib/platform";
import { useLoad } from "@/lib/useLoad";
import { Badge, Card, ErrorBox, Loading, PageHeader, Section, Table } from "@/components/ui";

const PRODUCTS = ["", "managed_kubernetes", "managed_slurm", "gpu_instance", "vm_instance", "marketplace", "confidential_ai"];

export default function CataloguePage() {
  const [product, setProduct] = useState("");
  const [retired, setRetired] = useState(false);
  const path = `/v1/platform/catalogue${qs({ product, include_retired: retired ? "true" : "" })}`;
  const cat = useLoad(() => api<Catalogue>(path), [path]);
  const c = cat.data;
  return (
    <>
      <PageHeader title="Catalogue and SKUs" subtitle="The versioned catalogue in Git. A change raises the version and the checksum; Rafay SKU Studio receives the published copy." />
      <ErrorBox error={cat.error} />
      {c && <Card className="mb-6">
        <dl className="grid gap-4 text-sm sm:grid-cols-4">
          <div><dt className="text-xs text-muted">Version</dt><dd className="font-semibold">{c.version}</dd></div>
          <div className="sm:col-span-2"><dt className="text-xs text-muted">SHA-256 checksum</dt><dd><code className="break-all text-xs">{c.checksum}</code></dd></div>
          <div><dt className="text-xs text-muted">Currency</dt><dd>{c.currency}</dd></div>
        </dl>
        <ul className="mt-3 text-xs text-muted">{c.changelog.map((e) => <li key={e.version}>{e.version} · {e.date} · {e.summary}</li>)}</ul>
      </Card>}
      <div className="mb-3 flex flex-wrap items-center gap-4 text-sm">
        <label htmlFor="prod">Product</label>
        <select id="prod" className="rounded-md border border-line bg-white px-2 py-1.5" value={product} onChange={(e) => setProduct(e.target.value)}>
          {PRODUCTS.map((p) => <option key={p} value={p}>{p ? p.replaceAll("_", " ") : "All products"}</option>)}</select>
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={retired} onChange={(e) => setRetired(e.target.checked)} /> Include retired</label>
      </div>
      <Section title="SKUs">
        {cat.loading ? <Loading /> : <Table rows={c?.skus ?? []} caption="SKUs" empty="No SKUs match." columns={[
          { label: "SKU", render: (s) => <><code className="text-xs font-semibold">{s.id}</code><p className="text-xs text-muted">bills as {s.billing_sku}</p></> },
          { label: "Product", render: (s) => s.product.replaceAll("_", " ") },
          { label: "GPU", render: (s) => s.gpu_type ? `${s.gpus ?? ""}${s.gpus ? " × " : ""}${s.gpu_type}${s.gpu_fraction && s.gpu_fraction < 1 ? ` (${s.gpu_fraction} GPU)` : ""}` : "–" },
          { label: "Pricing", render: (s) => <Badge value={s.pricing} /> },
          { label: "List price", render: (s) => `${s.list_price} / ${s.unit}`, align: "right" },
          { label: "Regions", render: (s) => <span className="text-xs">{s.regions.join(", ")}</span> },
          { label: "Status", render: (s) => <Badge value={s.status} /> },
        ]} />}
      </Section>
      {c && <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Cluster shapes">
          <Table rows={c.cluster_shapes} caption="Cluster shapes" columns={[
            { label: "Shape", render: (s) => <code className="text-xs">{s.id}</code> },
            { label: "Type", render: (s) => s.type },
            { label: "Node", render: (s) => `${s.gpus_per_node} × ${s.gpu_type}` },
            { label: "Nodes", render: (s) => `${s.min_nodes}–${s.max_nodes} (default ${s.nodes})` },
          ]} />
          <p className="mt-2 text-xs text-muted">Kubernetes versions: {c.kubernetes_versions.supported.join(", ")} (default {c.kubernetes_versions.default}).</p>
        </Section>
        <Section title="Service levels">
          <Table rows={c.sla_documents} caption="Service levels" empty="No service level documents." columns={[
            { label: "Document", render: (d) => <>{d.title} <Badge value={d.status} /></> },
            { label: "Availability", render: (d) => `${d.availability_percent}%`, align: "right" },
            { label: "Recovery", render: (d) => <span className="text-xs">node {d.node_recovery_minutes} min · region {d.region_failover_minutes} min</span> },
          ]} />
        </Section>
      </div>}
    </>
  );
}
