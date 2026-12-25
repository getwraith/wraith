"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { loadSession, logout, setActiveWorkspace, type Session } from "@/lib/api";
import { LogoLoader } from "@/components/State";
import { docsHref } from "@/lib/docs";

const NAV = [
  ["/", "Overview"],
  ["/connect", "Connect"],
  ["/sources", "Sources"],
  ["/jobs", "Jobs"],
  ["/results", "Results"],
  ["/channels", "Delivery"],
];

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const isPublic = pathname === "/login" || pathname === "/setup" || pathname.startsWith("/invite/");

  useEffect(() => {
    if (isPublic) return;
    loadSession().then(async (value) => {
      setSession(value);
      if (!value) {
        try {
          const status = await fetch("/api/v1/setup/status").then((r) => r.json());
          router.replace(status?.needs_setup ? "/setup" : "/login");
        } catch {
          router.replace("/login");
        }
      }
    });
  }, [isPublic, router]);

  if (isPublic) return <>{children}</>;
  if (session === undefined) {
    return (
      <div className="loading-screen">
        <LogoLoader size={86} className="loading-screen-icon" />
        <div>Wraith</div>
        <span>loading workspace…</span>
      </div>
    );
  }
  if (!session) return null;

  return (
    <div className="shell">
      <a className="skip-link" href="#main">Skip to content</a>
      <header className="mast">
        <Link className="wordmark" href="/" aria-label="Wraith overview">
          <img src="/brand/logo-wraith.webp" alt="" width="34" height="34" className="brand-lockup" />
          <span className="brand-name">WRAITH</span>
        </Link>
        <nav>
          {NAV.map(([href, label]) => {
            const active =
              pathname === href ||
              (href !== "/" && pathname.startsWith(href)) ||
              (href === "/results" && (pathname.startsWith("/runs") || pathname.startsWith("/items")));
            return (
              <Link key={href} href={href} className={active ? "active" : ""} aria-current={active ? "page" : undefined}>
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="mast-side">
          {Array.isArray(session.workspaces) && session.workspaces.length > 0 && (
            <label className="workspace-switcher-wrap">
              <span className="sr-only">Active workspace</span>
              <select
                className="workspace-switcher"
                aria-label="Active workspace"
                value={String(session.workspace_id || "")}
                onChange={(event) => {
                  setActiveWorkspace(event.target.value);
                  window.location.assign("/");
                }}
              >
                {session.workspaces.filter((item) => !item.archived).map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}{item.role ? ` · ${item.role}` : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          <span className="user-chip" title={`Signed in as ${session.user}`}>
            <span className="user-avatar" aria-hidden="true">{(session.user || "?").trim().charAt(0).toUpperCase()}</span>
            <span className="user-name">{session.user}</span>
          </span>
          <Link className={`mast-settings ${pathname === "/settings" ? "active" : ""}`} href="/settings" aria-current={pathname === "/settings" ? "page" : undefined}>Settings</Link>
          <button className="link-button" onClick={async () => { await logout(); router.replace("/login"); }}>Sign out</button>
        </div>
      </header>
      <main className="main" id="main" tabIndex={-1}>{children}</main>
      <footer className="foot">
        <span className="foot-brand"><img src="/brand/logo-wraith.webp" alt="" width="18" height="18" /> Wraith</span>
        <span className="foot-links">
          <a href={docsHref()} target="_blank" rel="noreferrer">Documentation</a>
          <span>See without a trace.</span>
        </span>
      </footer>
    </div>
  );
}
