import { NextRequest, NextResponse } from "next/server";

const API = process.env.WRAITH_API_INTERNAL_URL || "http://127.0.0.1:8000";
const MCP = process.env.WRAITH_MCP_INTERNAL_URL || "http://mcp:8765";

export async function GET(request: NextRequest) {
  const cookie = request.headers.get("cookie") || "";
  const session = await fetch(`${API}/api/v1/auth/session`, { headers: { cookie }, cache: "no-store" });
  if (!session.ok) return NextResponse.json({ error: "Sign in again." }, { status: 401 });

  let reachable = false;
  let configured = false;
  try {
    const upstream = await fetch(`${MCP}/healthz`, { cache: "no-store" });
    if (upstream.ok) {
      const health = await upstream.json();
      reachable = true;
      configured = Boolean(health.configured);
    }
  } catch {
    reachable = false;
  }

  const url = process.env.WRAITH_MCP_PUBLIC_URL || "http://localhost:8765/mcp";
  let local = false;
  let secure = false;
  let protectedResourceMetadata = "";
  let authorizationServer = process.env.WRAITH_PUBLIC_URL || "http://localhost:3000";
  try {
    const parsed = new URL(url);
    local = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(parsed.hostname.toLowerCase());
    secure = parsed.protocol === "https:" || local;
    protectedResourceMetadata = `${parsed.origin}/.well-known/oauth-protected-resource`;
  } catch {
    secure = false;
  }
  try {
    authorizationServer = (process.env.WRAITH_PUBLIC_URL || "http://localhost:3000").replace(/\/+$/, "");
  } catch {
    authorizationServer = "http://localhost:3000";
  }

  return NextResponse.json({
    url,
    transport: "streamable-http",
    authMode: "account-token",
    auth: { type: "bearer", header: "Authorization", env: "WRAITH_PAT" },
    oauth: true,
    protectedResourceMetadata,
    authorizationServer,
    ssoEnabled: Boolean(process.env.OIDC_ENABLED && process.env.OIDC_ENABLED !== "0"),
    configured: reachable ? true : configured,
    reachable,
    local,
    secure,
  });
}
