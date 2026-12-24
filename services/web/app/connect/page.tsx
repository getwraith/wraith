"use client";
import { McpConnect } from "@/components/McpConnect";

export default function ConnectPage() {
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Connect</h1>
          <p>Connect your own agent to Wraith, then build and run scrapers from it. Create a personal token in Settings and use the setup for your client below.</p>
        </div>
      </header>
      <McpConnect />
    </>
  );
}
