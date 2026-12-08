"use client";
// /fine-tune: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Jobs from "../jobs/page";
import Training from "../training/page";
import Experiments from "../experiments/page";

export default function FineTuneHub() {
  return <Hub href="/fine-tune" screens={{ jobs: Jobs, templates: Training, experiments: Experiments }} />;
}
