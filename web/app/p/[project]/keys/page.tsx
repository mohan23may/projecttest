"use client";
// The old /keys address: the AI gateway's Keys and policies tab on its own.
import { PageHeader } from "@/components/ui";
import KeysPolicies from "@/components/gateway/KeysPolicies";

export default function Keys() {
  return <><PageHeader title="Keys and policies" subtitle="API keys, rate limits, token budgets and approved models the gateway enforces." /><KeysPolicies /></>;
}
