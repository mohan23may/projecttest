"use client";
// /settings: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import ProjectSettings from "@/components/screens/ProjectSettings";
import Marketplace from "../marketplace/page";
import Confidential from "../confidential/page";

export default function SettingsHub() {
  return <Hub href="/settings" screens={{ project: ProjectSettings, marketplace: Marketplace, confidential: Confidential }} />;
}
