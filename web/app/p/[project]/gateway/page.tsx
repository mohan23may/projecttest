"use client";
// AI gateway (docs/AI-GATEWAY.md): the Token Router in front of every deployment. Overview with traffic analytics, then
// one tab per programme item: keys and policies (A1.3), service tiers and reserved throughput (A1.17, A1.18), routing
// and fallback (A1.19), prompt caching (A1.14), NeMo Guardrails, and Connect (A1.20).
import { useProject } from "@/lib/project";
import { Hub } from "@/components/Hub";
import { LinkButton } from "@/components/ui";
import Overview from "@/components/gateway/Overview";
import KeysPolicies from "@/components/gateway/KeysPolicies";
import Tiers from "@/components/gateway/Tiers";
import Routing from "@/components/gateway/Routing";
import Caching from "@/components/gateway/Caching";
import Guardrails from "@/components/gateway/Guardrails";
import Connect from "@/components/gateway/Connect";

export default function GatewayHub() {
  const { project } = useProject();
  return <Hub href="/gateway" screens={{ overview: Overview, keys: KeysPolicies, tiers: Tiers, routing: Routing, caching: Caching, guardrails: Guardrails, connect: Connect }}
    action={(tab) => <>
      {tab !== "connect" && <LinkButton href={`/p/${project.id}/gateway?tab=connect`} variant="secondary" icon="external">Connect</LinkButton>}
      <LinkButton href={`/p/${project.id}/playground`} icon="playground">Open playground</LinkButton>
    </>} />;
}
