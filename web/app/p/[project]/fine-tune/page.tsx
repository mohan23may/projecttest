"use client";
// /fine-tune: managed fine-tuning (docs/FINE-TUNING.md) plus the old screens of this nav entry, as tabs
// (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import FineTuneList from "@/components/finetune/FineTuneList";
import LaunchForm from "@/components/finetune/LaunchForm";
import WeightsImport from "@/components/finetune/WeightsImport";
import Jobs from "../jobs/page";
import Training from "../training/page";
import Experiments from "../experiments/page";

export default function FineTuneHub() {
  return <Hub href="/fine-tune" screens={{ "fine-tunes": FineTuneList, new: LaunchForm, weights: WeightsImport, jobs: Jobs, templates: Training, experiments: Experiments }} />;
}
