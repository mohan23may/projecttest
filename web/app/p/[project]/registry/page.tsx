"use client";
// /registry: own models and versions, LoRA adapters, onboarding runs and the inference optimiser, as tabs. Their own routes still work.
import { Hub } from "@/components/Hub";
import { LinkButton } from "@/components/ui";
import { useProject } from "@/lib/project";
import Models from "../models/page";
import Adapters from "../adapters/page";
import Onboarding from "../onboarding/page";
import Optimiser from "../optimiser/page";

export default function RegistryHub() {
  const { project, can } = useProject();
  return <Hub href="/registry" screens={{ models: Models, adapters: Adapters, onboarding: Onboarding, optimiser: Optimiser }}
    action={can(["inference", "serverless"]) ? <LinkButton href={`/p/${project.id}/deployments?tab=new&source=model_version`} icon="deploy">Deploy a version</LinkButton> : undefined} />;
}
