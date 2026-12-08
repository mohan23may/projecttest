"use client";
// /utilisation: GPU utilisation of the project's resources and the token economics of its deployments (docs/FLEET.md).
import { Hub } from "@/components/Hub";
import { TokenEconomics, UtilisationOverview } from "@/components/screens/Utilisation";

export default function UtilisationHub() {
  return <Hub href="/utilisation" screens={{ overview: UtilisationOverview, tokens: TokenEconomics }} />;
}
