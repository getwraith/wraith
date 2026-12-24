"use client";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { LogoLoader } from "@/components/State";
import { Check, ChevronDown, Copy } from "lucide-react";
import { useMinLoading } from "@/lib/useMinLoading";

type McpStatus = {
  url: string;
  transport: string;
  auth: { type: string; header: string; env: string };
  configured: boolean;
  reachable: boolean;
  local?: boolean;
  secure?: boolean;
  oauth?: boolean;
  protectedResourceMetadata?: string;
  authorizationServer?: string;
};

type Provider = {
  id: string;
  name: string;
  client: string;
  note: string;
  language: "bash" | "json" | "toml";
  snippet: (url: string) => string;
};

function providers(token: string): Provider[] {
  return [
    {
      id: "claude-code",
      name: "Claude Code",
      client: "Anthropic · CLI",
      note: "Adds the server to your Claude Code configuration.",
      language: "bash",
      snippet: (url) =>
        `claude mcp add --transport http wraith ${url} \\\n  --header "Authorization: Bearer $${token}"`,
    },
    {
      id: "claude-desktop",
      name: "Claude Desktop",
      client: "Anthropic · desktop app",
      note: "Add to claude_desktop_config.json, then restart the app.",
      language: "json",
      snippet: (url) =>
        JSON.stringify(
          {
            mcpServers: {
              wraith: {
                type: "http",
                url,
                headers: { Authorization: `Bearer <${token}>` },
              },
            },
          },
          null,
          2
        ),
    },
    {
      id: "codex",
      name: "Codex CLI",
      client: "OpenAI · CLI / ChatGPT desktop",
      note: "Add to ~/.codex/config.toml and export WRAITH_PAT with your personal token before starting Codex.",
      language: "toml",
      snippet: (url) =>
        `[mcp_servers.wraith]\nurl = "${url}"\nbearer_token_env_var = "WRAITH_PAT"`,
    },
    {
      id: "opencode",
      name: "OpenCode",
      client: "OpenCode · CLI",
      note: "Add to opencode.jsonc. Export WRAITH_PAT with your personal token; OpenCode expands {env:...}.",
      language: "json",
      snippet: (url) =>
        JSON.stringify(
          {
            $schema: "https://opencode.ai/config.json",
            mcp: {
              servers: {
                wraith: {
                  type: "remote",
                  url,
                  oauth: false,
                  headers: { Authorization: `Bearer {env:${token}}` },
                },
              },
            },
          },
          null,
          2
        ),
    },
    {
      id: "mistral",
      name: "Mistral Vibe",
      client: "Mistral · Vibe CLI",
      note: "Add to ~/.vibe/config.toml (or run vibe mcp add), then export WRAITH_PAT with your personal token.",
      language: "toml",
      snippet: (url) =>
        `[[mcp_servers]]\nname = "wraith"\ntransport = "streamable-http"\nurl = "${url}"\n\n[mcp_servers.auth]\ntype = "static"\napi_key_env = "WRAITH_PAT"\napi_key_header = "Authorization"\napi_key_format = "Bearer {token}"`,
    },
    {
      id: "cursor",
      name: "Cursor",
      client: "Cursor · editor",
      note: "Add to .cursor/mcp.json (project) or ~/.cursor/mcp.json (global).",
      language: "json",
      snippet: (url) =>
        JSON.stringify(
          {
            mcpServers: {
              wraith: {
                url,
                headers: { Authorization: `Bearer \${env:${token}}` },
              },
            },
          },
          null,
          2
        ),
    },
    {
      id: "vscode",
      name: "VS Code / GitHub Copilot",
      client: "Microsoft · VS Code",
      note: "Add to .vscode/mcp.json (or use Chat: Open Customizations → MCP Servers → Add Server → HTTP) and replace the token placeholder.",
      language: "json",
      snippet: (url) =>
        JSON.stringify(
          {
            servers: {
              wraith: {
                type: "http",
                url,
                headers: { Authorization: `Bearer <${token}>` },
              },
            },
          },
          null,
          2
        ),
    },
    {
      id: "gemini",
      name: "Gemini CLI",
      client: "Google · CLI",
      note: "Run this command (or add the server under mcpServers in ~/.gemini/settings.json using httpUrl).",
      language: "bash",
      snippet: (url) =>
        `gemini mcp add --transport http \\\n  --header "Authorization: Bearer $${token}" \\\n  wraith ${url}`,
    },
    {
      id: "windsurf",
      name: "Windsurf",
      client: "Windsurf · Cascade",
      note: "Add to ~/.codeium/windsurf/mcp_config.json, then refresh the MCP panel.",
      language: "json",
      snippet: (url) =>
        JSON.stringify(
          {
            mcpServers: {
              wraith: {
                serverUrl: url,
                headers: { Authorization: `Bearer \${env:${token}}` },
              },
            },
          },
          null,
          2
        ),
    },
    {
      id: "generic",
      name: "Other MCP clients",
      client: "Any Streamable HTTP client",
      note: "Use the endpoint URL with the Authorization header. Some clients need type http or streamable-http.",
      language: "json",
      snippet: (url) =>
        JSON.stringify(
          {
            mcpServers: {
              wraith: {
                type: "http",
                url,
                headers: { Authorization: `Bearer <${token}>` },
              },
            },
          },
          null,
          2
        ),
    },
  ];
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn mcp-copy"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? <Check size={13} strokeWidth={2} aria-hidden="true" /> : <Copy size={13} strokeWidth={2} aria-hidden="true" />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export function McpConnect() {
  const [status, setStatus] = useState<McpStatus | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch("/api/mcp/status")
      .then((response) => {
        if (!response.ok) throw new Error("Could not read MCP status.");
        return response.json();
      })
      .then(setStatus)
      .catch((err) => setError(String(err)));
  }, []);

  const checking = useMinLoading(!status && !error, 500);
  const url = status?.url || "http://localhost:8765/mcp";
  const list = useMemo(() => providers(status?.auth.env || "WRAITH_PAT"), [status?.auth.env]);

  return (
    <section className="panel mcp-panel">
      <div className="panel-head">
        <h2>Connect your agent</h2>
      </div>
      <p className="muted small mcp-intro">
        Wraith is driven by your own agent over MCP. Pick your provider, add the endpoint below, then ask the agent to
        inspect a page, build a recipe and workflow, and run a job. OAuth-capable clients can authenticate with just
        the endpoint URL and sign in through Wraith (including SSO). Static-header clients use a personal token. The
        web UI is only for checking state, exporting data and manual edits.
      </p>
      {checking && (
        <p className="small muted mcp-checking">
          <LogoLoader size={22} /> Checking MCP endpoint…
        </p>
      )}
      {error && <div className="error">{error}</div>}
      {status && !status.reachable && (
        <div className="error">The MCP service is not reachable. Start it with the Compose stack.</div>
      )}
      {status && !status.secure && (
        <div className="error" role="alert">
          This endpoint uses plain HTTP on a non-local address. Put Wraith behind HTTPS so the bearer token is
          encrypted in transit before exposing it outside this machine.
        </div>
      )}

      <div className="mcp-endpoint-row">
        <div>
          <span className="eyebrow">Endpoint</span>
          <div className="mono mcp-endpoint">{url}</div>
        </div>
        <CopyButton text={url} />
      </div>
      <p className="small muted mcp-hint">
        Transport: Streamable HTTP · Auth: OAuth browser sign-in or <code>Authorization: Bearer &lt;personal token&gt;</code>
        {status?.local && status.url.startsWith("http://") && " · Loopback only; use HTTPS when exposing remotely."}
      </p>
      {status?.oauth && (
        <p className="small muted mcp-hint">
          OAuth discovery: <code>{status.protectedResourceMetadata}</code> · authorization server:{" "}
          <code>{status.authorizationServer}</code>. Tokens inherit your effective role and per-user permissions and are
          listed under Settings → Your MCP access tokens, where you can revoke them.
        </p>
      )}

      <div className="mcp-providers">
        {list.map((provider, index) => {
          const code = provider.snippet(url);
          return (
            <details className="mcp-provider" key={provider.id} open={index === 0}>
              <summary>
                <span className="mcp-provider-head">
                  <span>
                    <span className="mcp-provider-name">{provider.name}</span>
                    <span className="muted small mcp-provider-client">{provider.client}</span>
                  </span>
                  <ChevronDown size={15} strokeWidth={2} aria-hidden="true" className="mcp-chevron" />
                </span>
              </summary>
              <p className="small muted mcp-provider-note">{provider.note}</p>
              <pre className="mcp-code">{code}</pre>
              <CopyButton text={code} />
            </details>
          );
        })}
      </div>
      <p className="small muted mcp-provider-foot">
        Create a personal token in <Link href="/settings">Settings → Your MCP access tokens</Link> and use it as
        <code>WRAITH_PAT</code> in these configs. The token inherits your role. Config formats change; if a field
        name differs, check your client&apos;s current MCP docs. Localhost is loopback-only; for remote access use
        the HTTPS setup in the MCP guide.
      </p>
    </section>
  );
}
