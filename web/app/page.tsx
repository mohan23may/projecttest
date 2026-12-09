"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AUTH_MODE, loadMe, SIGN_IN_URL, signIn } from "@/lib/api";
import { Button, Card, TextLink } from "@/components/ui";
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
    <main className="mx-auto max-w-xl px-6 py-16">
      <p className="flex items-center gap-2 text-sm font-medium text-accent"><Logo size={22} />AI Cloud console · prototype</p>
      <h1 className="mt-1 text-3xl font-semibold">Sign in</h1>
      <p className="mt-2 text-sm text-muted">
        Development sign-in: the API must run with <code>AUTH_MODE=mock</code>. Real sign-in is single sign-on through Keycloak (console built with <code>NEXT_PUBLIC_AUTH_MODE=oidc</code>).
      </p>
      <Card className="mt-6">
        <ul className="divide-y divide-line">
          {USERS.map((u) => (
            <li key={u.email} className="flex items-center justify-between gap-4 py-3">
              <div><p className="font-medium text-ink">{u.email}</p><p className="text-xs text-muted">{u.role}</p></div>
              <Button variant="secondary" onClick={() => go(u.email)}>Sign in</Button>
            </li>
          ))}
        </ul>
        <form className="mt-4 flex gap-2 border-t border-line pt-4" onSubmit={(e) => { e.preventDefault(); if (email) go(email); }}>
          <label className="sr-only" htmlFor="email">Email</label>
          <input id="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="another@email.test"
            className="h-9 flex-1 rounded-lg border border-line px-3 text-sm" />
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
    <main className="mx-auto max-w-xl px-6 py-16">
      <p className="flex items-center gap-2 text-sm font-medium text-accent"><Logo size={22} />AI Cloud console</p>
      <h1 className="mt-1 text-3xl font-semibold">Sign in</h1>
      <p className="mt-2 text-sm text-muted">
        Sign in with your organisation&apos;s account. Your organisation&apos;s identity provider decides how: password,
        security key or authenticator app.
      </p>
      <Card className="mt-6">
        <Button onClick={start} disabled={checking}>Sign in with single sign-on</Button>
      </Card>
      <p className="mt-4 text-sm text-muted" data-testid="sign-in-plan">New to AI Cloud? <TextLink href="/plan">Plan your organisation</TextLink></p>
    </main>
  );
}
