"use client";
// /evaluate: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Evaluations from "../evaluations/page";
import FineTunes from "../fine-tunes/page";

export default function EvaluateHub() {
  return <Hub href="/evaluate" screens={{ evaluations: Evaluations, promote: FineTunes }} />;
}
