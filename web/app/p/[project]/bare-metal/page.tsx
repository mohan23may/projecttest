"use client";
// /bare-metal: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import BareMetal from "@/components/screens/BareMetal";
import Operator from "../operator/page";

export default function BareMetalHub() {
  return <Hub href="/bare-metal" screens={{ servers: BareMetal, operator: Operator }} />;
}
