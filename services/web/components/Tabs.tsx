import Link from "next/link";

export function Tabs({ tabs, active }: { tabs: Array<{ href: string; label: string; active?: boolean }>; active: string }) {
  return (
    <nav className="tabs" aria-label="Section views">
      {tabs.map((tab) => (
        <Link key={tab.href} href={tab.href} className={tab.label === active ? "active" : ""}>
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}
