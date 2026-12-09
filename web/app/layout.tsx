import type { Metadata } from "next";
import { connection } from "next/server";
import "./globals.css";

export const metadata: Metadata = { title: "AI Cloud console (prototype)" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // Render per request, so Next.js can put the request's CSP nonce (proxy.ts) on its scripts and styles.
  await connection();
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
