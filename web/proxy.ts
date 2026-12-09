// Content Security Policy with a fresh nonce per request (docs/SECURITY.md; Next.js guide "Content Security Policy").
// Scripts run only from this origin with the request's nonce ('strict-dynamic' lets them load the chunks they need):
// no 'unsafe-inline' and, in production, no 'unsafe-eval'. Next.js reads the nonce from the request's CSP header and
// puts it on its own scripts and styles; the root layout renders per request (app/layout.tsx) so every page gets one.
// Style attributes written by React into server-rendered HTML need style-src-attr 'unsafe-inline'; they cannot run
// script. Other security headers are set for every path in next.config.ts.
import { NextRequest, NextResponse } from "next/server";

function origin(url: string | undefined): string | null {
  if (!url || !/^https?:\/\//.test(url)) return null;     // empty or relative: the API is on this origin
  try { return new URL(url).origin; } catch { return null; }
}

function csp(nonce: string, dev: boolean): string {
  // Where the browser may connect besides this origin: the API (when it is on another origin; same default as lib/api.ts) and any extra origins,
  // e.g. the object store that pre-signed upload URLs point to (CONSOLE_CSP_CONNECT_SRC, space-separated).
  const connect = ["'self'", origin(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"), ...(process.env.CONSOLE_CSP_CONNECT_SRC ?? "").split(/\s+/),
    ...(dev ? ["ws:"] : [])].filter(Boolean);
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    dev ? "style-src 'self' 'unsafe-inline'" : `style-src 'self' 'nonce-${nonce}'`,
    "style-src-attr 'unsafe-inline'",
    "img-src 'self' blob: data:",
    "font-src 'self'",
    `connect-src ${[...new Set(connect)].join(" ")}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    ...(dev ? [] : ["upgrade-insecure-requests"]),
  ].join("; ");
}

export function proxy(request: NextRequest) {
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const policy = csp(nonce, process.env.NODE_ENV === "development");
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

export const config = {
  matcher: [
    {
      source: "/((?!_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
