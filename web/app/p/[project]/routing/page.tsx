"use client";
// The old /routing address: the AI gateway's Routing and fallback tab on its own.
import { PageHeader } from "@/components/ui";
import RoutingTab from "@/components/gateway/Routing";

export default function Routing() {
  return <><PageHeader title="Routing and fallback" subtitle="Routes give clients one model name and pick a chain of targets by task and price." /><RoutingTab /></>;
}
