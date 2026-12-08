"use client";
// /workloads: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Queues from "../queues/page";
import Workspaces from "../workspaces/page";

export default function WorkloadsHub() {
  return <Hub href="/workloads" screens={{ queues: Queues, workspaces: Workspaces }} />;
}
