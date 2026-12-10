"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AUTH_MODE, loadMe, SIGN_IN_URL, signIn } from "@/lib/api";
import { Badge, Button, Card, InfoTip, TextLink } from "@/components/ui";
import { Logo } from "@/components/icons";

const USERS = [
  { email: "admin@harbourbank.test", role: "Organisation admin, Harbour Bank" },
  { email: "dev@harbourbank.test", role: "Developer (ML engineering group)" },
  { email: "app@harbourbank.test", role: "Inference user (Applications group)" },
  { email: "admin@northwind.test", role: "Organisation admin, Northwind Labs (contract billing; after the demo script)" },
  { email: "admin@other.test", role: "Organisation admin, another organisation" },
];

export default function SignIn() {
  return AUTH_MODE === "oidc" ? <SingleSignOn /> : <DevSignIn />;
}

// Development sign-in: only when the console is built in mock mode (the default) and the API runs with AUTH_MODE=mock.
function DevSignIn() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const go = (e: string) => { signIn(e); router.push("/projects"); };
  return (
    <main className="mx-auto max-w-[480px] px-6 py-16">
      <p className="flex items-center gap-2 text-sm font-semibold text-ink"><Logo size={24} />AI Cloud console<Badge value="prototype" tone="neutral" label="Prototype" /></p>
      <h1 className="mt-8 text-xl font-semibold">Sign in</h1>
      <div className="mt-1 flex items-center gap-2 text-sm text-muted">
        <p>Development sign-in. Real sign-in is single sign-on.</p>
        <InfoTip label="About sign-in">The API must run with <code>AUTH_MODE=mock</code>. Real sign-in is single sign-on through Keycloak, in a console built with <code>NEXT_PUBLIC_AUTH_MODE=oidc</code>.</InfoTip>
      </div>
      <Card className="mt-6 overflow-hidden" padded={false}>
        <ul className="divide-y divide-line">
          {USERS.map((u) => (
            <li key={u.email} className="flex items-center justify-between gap-4 px-4 py-3">
              <div className="min-w-0"><p className="truncate font-medium text-ink">{u.email}</p><p className="truncate text-xs text-muted">{u.role}</p></div>
              <Button variant="secondary" onClick={() => go(u.email)}>Sign in</Button>
            </li>
          ))}
        </ul>
        <form className="flex gap-2 border-t border-line bg-subtle px-4 py-3" onSubmit={(e) => { e.preventDefault(); if (email) go(email); }}>
          <label className="sr-only" htmlFor="email">Email</label>
          <input id="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="another@email.test"
            className="h-8 min-w-0 flex-1 rounded-md border border-line bg-white px-3 text-sm placeholder:text-slate-400 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20" />
          <Button type="submit">Sign in</Button>
        </form>
      </Card>
      <p className="mt-4 text-sm text-muted" data-testid="sign-in-plan">New to AI Cloud? <TextLink href="/plan">Plan your organisation</TextLink></p>
    </main>
  );
}

// Single sign-on (NEXT_PUBLIC_AUTH_MODE=oidc): oauth2-proxy in front of the console runs the authorisation code flow
// with PKCE against Keycloak, which brokers the customer's identity provider. A signed-in visitor goes to the projects.
function SingleSignOn() {
  const router = useRouter();
  const [checking, setChecking] = useState(true);
  useEffect(() => { loadMe().then((m) => (m ? router.replace("/projects") : setChecking(false))); }, [router]);
  const start = () => window.location.assign(`${SIGN_IN_URL}?rd=${encodeURIComponent("/projects")}`);
  return (
    <main className="mx-auto max-w-[480px] px-6 py-16">
      <p className="flex items-center gap-2 text-sm font-semibold text-ink"><Logo size={24} />AI Cloud console</p>
      <h1 className="mt-8 text-xl font-semibold">Sign in</h1>
      <p className="mt-1 text-sm text-muted">Use your organisation&apos;s account.</p>
      <Card className="mt-6">
        <Button onClick={start} disabled={checking}>Sign in with single sign-on</Button>
      </Card>
      <p className="mt-4 text-sm text-muted" data-testid="sign-in-plan">New to AI Cloud? <TextLink href="/plan">Plan your organisation</TextLink></p>
    </main>
  );
}
