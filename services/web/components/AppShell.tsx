"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Menu, X } from "lucide-react";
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

function isActivePath(pathname: string, href: string): boolean {
  return (
    pathname === href ||
    (href !== "/" && pathname.startsWith(href)) ||
    (href === "/results" && (pathname.startsWith("/runs") || pathname.startsWith("/items")))
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const mobilePanelRef = useRef<HTMLDivElement>(null);
  const isPublic = pathname === "/login" || pathname === "/setup" || pathname.startsWith("/invite/");
  const displayName = session?.display_name || session?.user || "";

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

  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
        menuButtonRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    const firstLink = mobilePanelRef.current?.querySelector<HTMLElement>("a, button, select");
    firstLink?.focus();
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [menuOpen]);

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

  const workspaceOptions = (session.workspaces || []).filter((item) => !item.archived);
  const switchWorkspace = (value: string) => {
    setActiveWorkspace(value);
    window.location.assign("/");
  };
  const signOut = async () => {
    await logout();
    router.replace("/login");
  };

  return (
    <div className="shell">
      <a className="skip-link" href="#main">Skip to content</a>
      <header className="mast">
        <Link className="wordmark" href="/" aria-label="Wraith overview">
          <img src="/brand/logo-wraith.webp" alt="" width={34} height={34} className="brand-lockup" />
          <span className="brand-name">WRAITH</span>
        </Link>
        <nav className="mast-nav" aria-label="Primary">
          {NAV.map(([href, label]) => {
            const active = isActivePath(pathname, href);
            return (
              <Link key={href} href={href} className={active ? "active" : ""} aria-current={active ? "page" : undefined}>
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="mast-side">
          {workspaceOptions.length > 0 && (
            <label className="workspace-switcher-wrap">
              <span className="sr-only">Active workspace</span>
              <select
                className="workspace-switcher"
                aria-label="Active workspace"
                value={String(session.workspace_id || "")}
                onChange={(event) => switchWorkspace(event.target.value)}
              >
                {workspaceOptions.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}{item.role ? ` · ${item.role}` : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          <span className="user-chip" title={`Signed in as ${displayName} (@${session.user})`}>
            <span className="user-avatar" aria-hidden="true">{(displayName || "?").trim().charAt(0).toUpperCase()}</span>
            <span className="user-name">{displayName}</span>
          </span>
          <Link className={`mast-settings ${pathname === "/settings" ? "active" : ""}`} href="/settings" aria-current={pathname === "/settings" ? "page" : undefined}>Settings</Link>
          <button className="link-button" type="button" onClick={signOut}>Sign out</button>
        </div>
        <button
          ref={menuButtonRef}
          className="menu-toggle"
          type="button"
          aria-label={menuOpen ? "Close menu" : "Open menu"}
          aria-expanded={menuOpen}
          aria-controls="mobile-nav"
          onClick={() => setMenuOpen((open) => !open)}
        >
          {menuOpen ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
        </button>
      </header>
      {menuOpen && (
        <div className="mobile-nav" id="mobile-nav" ref={mobilePanelRef}>
          <div className="mobile-nav-user">
            <span className="user-chip" title={`Signed in as ${displayName} (@${session.user})`}>
              <span className="user-avatar" aria-hidden="true">{(displayName || "?").trim().charAt(0).toUpperCase()}</span>
              <span className="user-name">{displayName}</span>
            </span>
          </div>
          {workspaceOptions.length > 0 && (
            <label className="mobile-field">
              <span>Active workspace</span>
              <select
                className="workspace-switcher"
                aria-label="Active workspace (mobile)"
                value={String(session.workspace_id || "")}
                onChange={(event) => switchWorkspace(event.target.value)}
              >
                {workspaceOptions.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}{item.role ? ` · ${item.role}` : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          <nav className="mobile-nav-links" aria-label="Mobile primary">
            {NAV.map(([href, label]) => {
              const active = isActivePath(pathname, href);
              return (
                <Link key={href} href={href} className={active ? "active" : ""} aria-current={active ? "page" : undefined}>
                  {label}
                </Link>
              );
            })}
            <Link href="/settings" className={pathname === "/settings" ? "active" : ""} aria-current={pathname === "/settings" ? "page" : undefined}>Settings</Link>
          </nav>
          <button className="btn" type="button" onClick={signOut}>Sign out</button>
        </div>
      )}
      <main className="main" id="main" tabIndex={-1}>{children}</main>
      <footer className="foot">
        <span className="foot-brand"><img src="/brand/logo-wraith.webp" alt="" width={18} height={18} /> Wraith</span>
        <span className="foot-links">
          <a href={docsHref()} target="_blank" rel="noreferrer">Documentation</a>
          <span>See without a trace.</span>
        </span>
      </footer>
    </div>
  );
}
