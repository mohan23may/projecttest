"use client";
// /clusters: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Clusters from "@/components/screens/Clusters";
import Slurm from "../slurm/page";
import Instances from "../instances/page";

export default function ClustersHub() {
  return <Hub href="/clusters" screens={{ kubernetes: Clusters, slurm: Slurm, instances: Instances }} />;
}
