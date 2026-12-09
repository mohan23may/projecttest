"use client";
// /capacity: the old screens of this nav entry, as tabs (docs/REDESIGN.md section 1). Their own routes still work.
import { Hub } from "@/components/Hub";
import Capacity from "@/components/screens/Capacity";
import Forecast from "@/components/screens/Forecast";
import Pipeline from "@/components/screens/Pipeline";
import Regions from "../regions/page";

export default function CapacityHub() {
  return <Hub href="/capacity" screens={{ quotas: Capacity, forecast: Forecast, pipeline: Pipeline, regions: Regions }} />;
}
