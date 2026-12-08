"use client";
// Marketplace of partner blueprints (C.11) and the organisation's orders (C.1).
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import { Entitlement, Order, send, Sku } from "@/lib/platform";
import { useAction } from "@/lib/useAction";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, ErrorBox, Loading, PageHeader, Section, Table } from "@/components/ui";

export default function Marketplace() {
  const { access } = useProject();
  const admin = access.is_org_admin;
  const items = useLoad(() => api<{ catalogue_version: string; items: Sku[] }>("/v1/platform/marketplace"), []);
  const ents = useLoad(() => api<{ items: Entitlement[] }>("/v1/platform/marketplace/entitlements"), []);
  const orders = useLoad(() => admin ? api<{ items: Order[] }>("/v1/platform/orders") : Promise.resolve(null), [admin]);
  const act = useAction(() => { ents.reload(); orders.reload(); });
  const owned = new Set((ents.data?.items ?? []).filter((e) => e.status === "active").map((e) => e.sku_id));
  const buy = (sku: Sku) => act.run(() => api("/v1/platform/marketplace/purchases", send("POST", { sku_id: sku.id, region: sku.regions[0] })));

  return (
    <>
      <PageHeader title="Marketplace" subtitle={`Partner blueprints, billed monthly through the billing platform. Catalogue ${items.data?.catalogue_version ?? ""}.`} />
      <ErrorBox error={items.error || ents.error || orders.error || act.error} />
      <Section title="Blueprints">
        {items.loading ? <Loading /> : <Table rows={items.data?.items ?? []} caption="Marketplace" empty="No blueprints on offer." columns={[
          { label: "Blueprint", render: (s) => <><p className="font-medium">{s.blueprint}</p><p className="text-xs text-muted">{s.partner}</p></> },
          { label: "SKU", render: (s) => <code className="text-xs">{s.id}</code> },
          { label: "Price", render: (s) => `${s.list_price} / ${s.unit}`, align: "right" },
          { label: "Regions", render: (s) => s.regions.join(", ") },
          { label: "", render: (s) => owned.has(s.id) ? <Badge value="active" /> : admin
            ? <Button disabled={act.busy} onClick={() => buy(s)}>Subscribe</Button> : <span className="text-xs text-muted">Admins subscribe</span> },
        ]} />}
      </Section>
      <Section title="Entitlements">
        {ents.loading ? <Loading /> : <Table rows={ents.data?.items ?? []} caption="Entitlements" empty="No marketplace subscriptions." columns={[
          { label: "SKU", render: (e) => <code className="text-xs">{e.sku_id}</code> },
          { label: "Region", render: (e) => e.region },
          { label: "Status", render: (e) => <Badge value={e.status} /> },
          { label: "Since", render: (e) => when(e.created_at) },
        ]} />}
      </Section>
      {admin && <Section title="Orders">
        {orders.loading ? <Loading /> : <Table rows={orders.data?.items ?? []} caption="Orders" empty="No orders recorded for the organisation." columns={[
          { label: "Reference", render: (o) => <code className="text-xs">{o.order_ref}</code> },
          { label: "Kind", render: (o) => o.kind },
          { label: "Status", render: (o) => <Badge value={o.status} /> },
          { label: "Detail", render: (o) => <span className="text-xs">{Object.entries(o.detail ?? {}).filter(([, v]) => typeof v !== "object").map(([k, v]) => `${k}: ${v}`).join(" · ")}</span> },
          { label: "Created", render: (o) => `${when(o.created_at)} by ${o.created_by}` },
        ]} />}
      </Section>}
    </>
  );
}
