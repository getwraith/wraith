import Link from "next/link";

export function Tabs({ tabs, active }: { tabs: Array<{ href: string; label: string; active?: boolean }>; active: string }) {
  return (
    <nav className="tabs" aria-label="Section views">
      {tabs.map((tab) => {
        const isActive = tab.active ?? tab.label === active;
        return (
          <Link
            key={tab.href}
            href={tab.href}
            className={isActive ? "active" : ""}
            aria-current={isActive ? "page" : undefined}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
