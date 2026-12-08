"use client";
// /usage: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Usage from "@/components/screens/Usage";
import Billing from "../billing/page";
import Catalogue from "../catalogue/page";

export default function UsageHub() {
  return <Hub href="/usage" screens={{ usage: Usage, invoices: Billing, skus: Catalogue }} />;
}
