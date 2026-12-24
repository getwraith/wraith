import type { Metadata, Viewport } from "next";
import { AppShell } from "@/components/AppShell";
import "./globals.css";

export const metadata: Metadata = {
  title: "Wraith — anonymous collection studio",
  description: "MCP-driven, repeatable anonymous web collection. See without a trace.",
  openGraph: {
    title: "Wraith — see without a trace",
    description: "MCP/agent-driven scraping, generic items, anonymous delivery.",
    images: ["/brand/social-card.png"],
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: "Wraith — see without a trace",
    description: "Through your MCP agent, generic items and anonymous delivery.",
    images: ["/brand/social-card.png"],
  },
};

export const viewport: Viewport = {
  themeColor: "#0A1114",
  colorScheme: "dark",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body><AppShell>{children}</AppShell></body>
    </html>
  );
}
