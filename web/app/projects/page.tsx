"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, Project, signOut } from "@/lib/api";
import { useUser } from "@/lib/useUser";
import { useLoad } from "@/lib/useLoad";
import { Badge, Button, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";

export default function Projects() {
  const router = useRouter();
  const user = useUser();
  const { data, error, loading } = useLoad(() => api<Project[]>("/v1/projects"), []);
  const org = useLoad(() => api<{ name: string; billing_mode: string; gpu_quota_total: number; gpu_quota_free: number }>("/v1/organisation"), []);
  return (
    <main className="mx-auto max-w-5xl px-6 py-10">
      <PageHeader title="Projects" subtitle={<>{org.data?.name} · signed in as {user} · {org.data?.billing_mode} billing
        · {org.data ? `${org.data.gpu_quota_free} of ${org.data.gpu_quota_total} GPUs unallocated` : ""}</>}
        actions={<Button variant="secondary" onClick={() => { signOut(); router.push("/"); }}>Sign out</Button>} />
      <ErrorBox error={error} />
      {loading ? <Loading /> : (
        <Table rows={data ?? []} caption="Projects" empty="No projects you can see. An organisation admin creates projects (POST /v1/projects); the demo script creates one."
          columns={[
            { label: "Project", render: (p) => <Link className="font-medium text-teal underline" href={`/p/${p.id}`}>{p.name}</Link> },
            { label: "Environment", render: (p) => p.environment },
            { label: "Status", render: (p) => <Badge value={p.status} /> },
            { label: "Services", render: (p) => p.services.join(", ") },
            { label: "Clusters", render: (p) => p.clusters.map((c) => c.name).join(", ") || "Serverless only" },
            { label: "GPU quota", render: (p) => p.gpu_quota, align: "right" },
          ]} />
      )}
    </main>
  );
}
