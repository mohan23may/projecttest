"use client";
// /data: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Datasets from "../datasets/page";
import Retrieval from "../retrieval/page";

export default function DataHub() {
  return <Hub href="/data" screens={{ datasets: Datasets, retrieval: Retrieval }} />;
}
