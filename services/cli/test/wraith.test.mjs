import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  applyJsonClient,
  callMcpTool,
  probeMcp,
  clientConfigPath,
  deriveMcpUrl,
  detectClient,
  parseJsonc,
  patchJsonc,
  removeJsonClient,
  removeJsoncPath,
  removeMistralToml,
  removeTomlTable,
  upsertTomlTable,
  upsertInstructions,
  formatErrorDetails,
  WRAITH_INSTRUCTIONS,
} from "../wraith.mjs";

const CLI = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "bin", "wraith.mjs");

function run(args, env = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [CLI, ...args], {
      env: { ...process.env, ...env },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    const timer = setTimeout(() => { child.kill("SIGKILL"); reject(new Error("CLI timed out")); }, 15000);
    child.on("close", (status) => { clearTimeout(timer); resolve({ status, stdout, stderr }); });
    child.on("error", (error) => { clearTimeout(timer); reject(error); });
  });
}

function toolPayload(name, args) {
  if (name === "wraith_capabilities") return {
    capability_version: "2026.12.1",
    extractors: { http: { description: "Static HTML" }, browser: { description: "Browser" } },
    transforms: { trim: { description: "Trim" }, extract_lines: { description: "Lines", options: true, option_schema: { pattern: { type: "string", required: true, description: "Regex" } } } },
    workflow_step_types: ["filter", "dedupe", "limit"],
    formats: { archives: ["zip"], documents: ["pdf"] },
    egress: { modes: { tor: "Anonymous", proxies: "Pool", direct: "Direct" } },
    resources: { "wraith://guide/canonical-flow": { title: "Canonical flow" } },
    examples: { http_recipe: "steps: []" },
  };
  if (name === "validate_recipe") return {
    ok: true, errors: [], normalized_recipe: {}, warnings: ["files source has no throttle."],
    suggestions: [{ code: "archive_throttle", severity: "warning", field: "throttle", message: "Add throttle.", docs_resource: "wraith://guide/recipes" }],
    available_extractors: ["http", "feed"], available_transforms: ["trim", "extract_lines"], docs_resource: "wraith://guide/recipes",
  };
  if (name === "probe_recipe") return { count: 2, route: ["tor"], warnings: [], samples: [{ title: "Sample" }] };
  if (name === "validate_workflow") return {
    ok: true, errors: [], normalized_workflow: {}, warnings: ["Workflow has no filter step."],
    suggestions: [{ code: "workflow_filter", severity: "warning", field: "steps", message: "Start with a filter.", docs_resource: "wraith://guide/workflows" }],
    available_step_types: ["filter", "dedupe", "limit"], docs_resource: "wraith://guide/workflows",
  };
  if (name === "preview_workflow") return { ok: true, counts: [{ id: "keep", in: 2, out: 1 }], count: 1, warnings: [], sample_stale_sources: [1] };
  if (name === "list_sources") return { sources: [{ id: 1, name: "Example", engine: "http", egress_mode: "tor", enabled: true }] };
  if (name === "list_jobs") return { jobs: [{ id: 7, name: "Jobs", enabled: true, latest_run: { id: 12, status: "success" } }] };
  if (name === "run_job") return { queued: { ok: true }, run: args.wait ? { id: 13, status: "success", items_found: 5, items_selected: 2 } : null };
  if (name === "list_job_results") return { job_id: args.job_id, run_id: 12, count: 1, items: [{ title: "Nurse", url: "https://example.com/1", fields: { salary_range: "€ 4.000" } }] };
  if (name === "export_job_results") return { job_id: args.job_id, run_id: 12, format: args.format, content: args.format === "json" ? "{\"run_id\":12}" : "title,url\nNurse,https://example.com/1\n" };
  return { ok: false, error: `unknown tool ${name}` };
}

const MOCK_TOOLS = [
  { name: "wraith_overview" },
  { name: "wraith_capabilities" },
  { name: "list_sources" },
  { name: "fetch_page" },
  { name: "validate_recipe" },
  { name: "probe_recipe" },
  { name: "create_source" },
  { name: "refresh_sample" },
  { name: "validate_workflow" },
  { name: "preview_workflow" },
  { name: "list_jobs" },
  { name: "create_job" },
  { name: "run_job" },
  { name: "list_job_results" },
  { name: "export_job_results" },
];

async function mockServer({ legacy = false } = {}) {
  const requests = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      requests.push({ method: req.method, url: req.url, headers: req.headers, body });
      res.setHeader("content-type", "application/json");
      if (req.url === "/api/v1/auth/login") {
        const parsed = JSON.parse(body || "{}");
        if (parsed.username === "admin" && parsed.password === "correct horse") {
          res.setHeader("set-cookie", "scraper_session=signed-session; HttpOnly; Path=/");
          res.end(JSON.stringify({ ok: true, user: "admin", csrf: "csrf-value" }));
        } else {
          res.statusCode = 401;
          res.end(JSON.stringify({ detail: "Invalid username or password." }));
        }
        return;
      }
      if (req.url === "/api/v1/tokens" && req.method === "POST") {
        if (req.headers.cookie !== "scraper_session=signed-session" || req.headers["x-csrf-token"] !== "csrf-value") {
          res.statusCode = 403;
          res.end(JSON.stringify({ detail: "Invalid CSRF token." }));
          return;
        }
        res.statusCode = 201;
        res.end(JSON.stringify({ token: "wraith_pat_mock_token_123", record: { id: 1 } }));
        return;
      }
      if (req.url === "/api/v1/health") { res.end(JSON.stringify({ ok: true, service: "wraith-api" })); return; }
      if (req.url === "/healthz") { res.end(JSON.stringify({ ok: true, service: "wraith-mcp", auth: "account-token" })); return; }
      if (req.url === "/mcp" && req.method === "DELETE") { res.statusCode = 204; res.end(); return; }
      if (req.url === "/mcp" && req.method === "POST") {
        if (req.headers.authorization !== "Bearer wraith_pat_mock_token_123") {
          res.statusCode = 401;
          res.end(JSON.stringify({ detail: "Invalid or missing personal MCP token." }));
          return;
        }
        let message = {};
        try { message = JSON.parse(body || "{}"); } catch { /* ignore */ }
        const protocolHeader = req.headers["mcp-protocol-version"] || "";
        const metaVersion = message.params?._meta?.["io.modelcontextprotocol/protocolVersion"] || "";
        if (legacy && (protocolHeader === "2026-07-28" || metaVersion === "2026-07-28")) {
          // Legacy server behavior: reject modern requests without a recognized modern JSON-RPC error.
          res.statusCode = 400;
          res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id ?? null, error: { code: -32600, message: "Bad Request: Missing session ID" } }));
          return;
        }
        const modern = !legacy && protocolHeader === "2026-07-28" && metaVersion === "2026-07-28";
        if (modern) {
          if (message.method === "server/discover") {
            res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: {
              supportedVersions: ["2026-07-28"],
              capabilities: { tools: {} },
              resultType: "complete",
              _meta: { "io.modelcontextprotocol/serverInfo": { name: "wraith", version: "0.1.0" } },
            } }));
            return;
          }
          if (message.method === "tools/list") {
            res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { tools: MOCK_TOOLS, resultType: "complete" } }));
            return;
          }
          if (message.method === "tools/call") {
            const name = message.params?.name;
            const args = message.params?.arguments || {};
            const isError = name === "validate_recipe" && args.recipe === "boom";
            const payload = isError
              ? { ok: false, error: "Invalid recipe.", error_type: "validation_error", field: "recipe", hint: "Fix the recipe.", docs_resource: "wraith://guide/recipes", retryable: false }
              : toolPayload(name, args);
            res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: {
              structuredContent: payload,
              content: [{ type: "text", text: JSON.stringify(payload) }],
              isError,
              resultType: "complete",
            } }));
            return;
          }
        }
        if (message.method === "resources/list") {
          res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { resources: [{ uri: "wraith://guide/canonical-flow", title: "Canonical flow", description: "Flow" }, { uri: "wraith://capabilities", title: "Capabilities" }] } }));
          return;
        }
        if (message.method === "resources/read") {
          const uri = message.params?.uri;
          res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { contents: [{ uri, mimeType: "text/markdown", text: `# Guide for ${uri}` }] } }));
          return;
        }
        if (message.method === "initialize") {
          res.setHeader("mcp-session-id", "mock-session");
          res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: {
            protocolVersion: message.params?.protocolVersion || "2025-03-26",
            capabilities: { tools: {} },
            serverInfo: { name: "wraith", version: "0.1.0" },
          } }));
          return;
        }
        if (message.method === "notifications/initialized") { res.statusCode = 202; res.end(); return; }
        if (message.method === "tools/list") {
          res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { tools: MOCK_TOOLS } }));
          return;
        }
        if (message.method === "tools/call") {
          const name = message.params?.name;
          const args = message.params?.arguments || {};
          const isError = name === "validate_recipe" && args.recipe === "boom";
          const payload = isError
            ? { ok: false, error: "Invalid recipe.", error_type: "validation_error", field: "recipe", hint: "Fix the recipe.", docs_resource: "wraith://guide/recipes", retryable: false }
            : toolPayload(name, args);
          res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: {
            structuredContent: { result: payload },
            content: [{ type: "text", text: JSON.stringify(payload) }],
            isError,
          } }));
          return;
        }
        res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { serverInfo: { name: "wraith" } } }));
        return;
      }
      res.statusCode = 404;
      res.end(JSON.stringify({ detail: "Not found." }));
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  return { server, port, url: `http://127.0.0.1:${port}`, requests };
}

test("parseJsonc tolerates comments and trailing commas", () => {
  const parsed = parseJsonc('{\n  // note\n  "mcp": {"servers": {"keep": {"type": "local",},},},\n}');
  assert.equal(parsed.mcp.servers.keep.type, "local");
});

test("applyJsonClient merges without dropping unrelated config", () => {
  const existing = JSON.stringify({ theme: "dark", mcp: { servers: { other: { type: "local" } } } });
  const result = applyJsonClient("opencode", existing, { url: "http://localhost:8765/mcp", token: "wraith_pat_abc" });
  const parsed = JSON.parse(result);
  assert.equal(parsed.theme, "dark");
  assert.ok(parsed.mcp.servers.other);
  assert.deepEqual(parsed.mcp.servers.wraith, {
    type: "remote",
    url: "http://localhost:8765/mcp",
    oauth: false,
    headers: { Authorization: "Bearer wraith_pat_abc" },
  });
});

test("client shapes match each provider", () => {
  const token = "wraith_pat_abc";
  const url = "https://wraith.example.com/mcp";
  const desktop = JSON.parse(applyJsonClient("claude-desktop", "", { url, token }));
  assert.equal(desktop.mcpServers.wraith.type, "http");
  const vscode = JSON.parse(applyJsonClient("vscode", "", { url, token }));
  assert.equal(vscode.servers.wraith.url, url);
  const windsurf = JSON.parse(applyJsonClient("windsurf", "", { url, token }));
  assert.equal(windsurf.mcpServers.wraith.serverUrl, url);
  const gemini = JSON.parse(applyJsonClient("gemini", "", { url, token }));
  assert.equal(gemini.mcpServers.wraith.httpUrl, url);
});

test("upsertTomlTable is idempotent and preserves other sections", () => {
  const block = '[mcp_servers.wraith]\nurl = "http://localhost:8765/mcp"\nbearer_token_env_var = "WRAITH_PAT"';
  const first = upsertTomlTable('model = "x"\n', "[mcp_servers.wraith]", block);
  const second = upsertTomlTable(first, "[mcp_servers.wraith]", block);
  assert.equal(second, first);
  assert.match(second, /model = "x"/);
  assert.equal((second.match(/\[mcp_servers\.wraith\]/g) || []).length, 1);
});

test("deriveMcpUrl handles loopback and TLS origins", () => {
  assert.equal(deriveMcpUrl("http://localhost:3000", {}), "http://localhost:8765/mcp");
  assert.equal(deriveMcpUrl("https://wraith.example.com", {}), "https://wraith.example.com/mcp");
  assert.equal(deriveMcpUrl("http://localhost:3100", { WRAITH_MCP_URL: "http://localhost:9999/mcp" }), "http://localhost:9999/mcp");
  assert.equal(deriveMcpUrl("http://localhost:8080", {}), "http://localhost:8080/mcp");
});

test("setup mints a token and writes a JSON client config with backup", async (t) => {
  const { server, url, requests } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-"));
  const configPath = path.join(dir, "opencode.jsonc");
  fs.writeFileSync(configPath, '{\n  // keep this comment\n  "theme": "dark",\n}\n');
  const result = await run([
    "setup", "--client", "opencode", "--config", configPath,
    "--app-url", url, "--mcp-url", `${url}/mcp`,
    "--username", "admin", "--password", "correct horse", "--yes",
  ]);
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /Personal token created and stored/);
  const rawWritten = fs.readFileSync(configPath, "utf8");
  assert.match(rawWritten, /keep this comment/);
  const written = parseJsonc(rawWritten);
  assert.equal(written.theme, "dark");
  assert.equal(written.mcp.servers.wraith.url, `${url}/mcp`);
  assert.equal(written.mcp.servers.wraith.headers.Authorization, "Bearer wraith_pat_mock_token_123");
  assert.ok(!result.stdout.includes("wraith_pat_mock_token_123"));
  const backups = fs.readdirSync(dir).filter((name) => name.includes(".bak-"));
  assert.equal(backups.length, 1);
  const login = requests.find((req) => req.url === "/api/v1/auth/login");
  const tokenReq = requests.find((req) => req.url === "/api/v1/tokens");
  assert.equal(JSON.parse(login.body).password, "correct horse");
  assert.equal(tokenReq.headers.cookie, "scraper_session=signed-session");
  assert.equal(tokenReq.headers["x-csrf-token"], "csrf-value");
});

test("setup with --token skips login and --print does not write", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-"));
  const configPath = path.join(dir, "cursor.json");
  const result = await run([
    "setup", "--client", "cursor", "--config", configPath,
    "--app-url", "http://127.0.0.1:9", "--mcp-url", "https://wraith.example.com/mcp",
    "--token", "wraith_pat_existing", "--print",
  ]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(fs.existsSync(configPath), false);
  assert.match(result.stdout, /"url": "https:\/\/wraith\.example\.com\/mcp"/);
  const result2 = await run([
    "setup", "--client", "cursor", "--config", configPath,
    "--mcp-url", "https://wraith.example.com/mcp",
    "--token", "wraith_pat_existing", "--yes",
  ]);
  assert.equal(result2.status, 0, result2.stderr);
  const written = JSON.parse(fs.readFileSync(configPath, "utf8"));
  assert.equal(written.mcpServers.wraith.headers.Authorization, "Bearer wraith_pat_existing");
});

test("setup codex writes TOML and reports the env export", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-"));
  const configPath = path.join(dir, "config.toml");
  const result = await run([
    "setup", "--client", "codex", "--config", configPath,
    "--mcp-url", "http://localhost:8765/mcp", "--token", "wraith_pat_toml", "--yes",
  ]);
  assert.equal(result.status, 0, result.stderr);
  const written = fs.readFileSync(configPath, "utf8");
  assert.match(written, /\[mcp_servers\.wraith\]/);
  assert.match(written, /bearer_token_env_var = "WRAITH_PAT"/);
  assert.match(result.stdout, /export WRAITH_PAT='wraith_pat_toml'/);
});

test("status reports healthy app and MCP", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-status-home-"));
  const result = await run(["status", "--app-url", url, "--mcp-url", `${url}/mcp`], { HOME: home, XDG_CONFIG_HOME: path.join(home, "xdg") });
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /\[ok\] app/);
  assert.match(result.stdout, /\[ok\] mcp/);
  assert.match(result.stdout, /auth: account-token/);
});

test("setup rejects invalid credentials without writing config", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-"));
  const configPath = path.join(dir, "cursor.json");
  const result = await run([
    "setup", "--client", "cursor", "--config", configPath,
    "--app-url", url, "--mcp-url", `${url}/mcp`,
    "--username", "admin", "--password", "wrong", "--yes",
  ]);
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Sign-in failed/);
  assert.equal(fs.existsSync(configPath), false);
});


test("setup reuses an existing token unless --rotate is passed", async (t) => {
  const { server, url, requests } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-"));
  const configPath = path.join(dir, "cursor.json");
  const args = [
    "setup", "--client", "cursor", "--config", configPath,
    "--app-url", url, "--mcp-url", `${url}/mcp`,
    "--username", "admin", "--password", "correct horse", "--yes",
  ];
  const first = await run(args);
  assert.equal(first.status, 0, first.stderr);
  const tokenRequestsAfterFirst = requests.filter((req) => req.url === "/api/v1/tokens").length;
  assert.equal(tokenRequestsAfterFirst, 1);
  const second = await run(args);
  assert.equal(second.status, 0, second.stderr);
  assert.match(second.stdout, /Reusing existing Wraith token/);
  assert.equal(requests.filter((req) => req.url === "/api/v1/tokens").length, 1);
  const rotated = await run([...args, "--rotate"]);
  assert.equal(rotated.status, 0, rotated.stderr);
  assert.equal(requests.filter((req) => req.url === "/api/v1/tokens").length, 2);
});

test("status validates a personal MCP token", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const ok = await run(["status", "--app-url", url, "--mcp-url", `${url}/mcp`, "--token", "wraith_pat_mock_token_123"]);
  assert.equal(ok.status, 0, ok.stderr);
  assert.match(ok.stdout, /\[ok\] token: accepted/);
  const bad = await run(["status", "--app-url", url, "--mcp-url", `${url}/mcp`, "--token", "wraith_pat_wrong"]);
  assert.notEqual(bad.status, 0);
  assert.match(bad.stdout, /\[fail\] token: rejected/);
});


test("applyJsonClient preserves JSONC comments and formatting in place", () => {
  const existing = `{
  // top-level note
  "theme": "dark",
  /* servers block */
  "mcp": {
    "servers": {
      "other": { "type": "local" } // keep inline comment
    }
  }
}
`;
  const updated = applyJsonClient("opencode", existing, { url: "http://localhost:8765/mcp", token: "wraith_pat_abc" });
  assert.match(updated, /\/\/ top-level note/);
  assert.match(updated, /\/\* servers block \*\//);
  assert.match(updated, /\/\/ keep inline comment/);
  const parsed = parseJsonc(updated);
  assert.equal(parsed.theme, "dark");
  assert.equal(parsed.mcp.servers.other.type, "local");
  assert.equal(parsed.mcp.servers.wraith.url, "http://localhost:8765/mcp");
  assert.equal(parsed.$schema, "https://opencode.ai/config.json");
  // Updating the same client again is idempotent and keeps comments.
  const again = applyJsonClient("opencode", updated, { url: "https://wraith.example.com/mcp", token: "wraith_pat_def" });
  assert.match(again, /\/\/ top-level note/);
  assert.equal((again.match(/"wraith"/g) || []).length, 1);
  assert.equal(parseJsonc(again).mcp.servers.wraith.headers.Authorization, "Bearer wraith_pat_def");
});

test("JSONC patch and removal work with trailing commas and nested paths", () => {
  const existing = '{\n  "a": 1,\n  "wraith": {"x": 1,},\n}\n';
  const removed = removeJsoncPath(existing, ["wraith"]);
  assert.equal(parseJsonc(removed).a, 1);
  assert.equal(parseJsonc(removed).wraith, undefined);
  const patched = patchJsonc(existing, ["new", "nested"], { ok: true });
  const parsed = parseJsonc(patched);
  assert.equal(parsed.new.nested.ok, true);
  assert.equal(parsed.wraith.x, 1);
  assert.equal(removed.startsWith("{\n  \"a\": 1"), true);
});

test("removeJsonClient and TOML removers remove only Wraith entries", () => {
  const jsonConfig = '{\n  // keep\n  "mcpServers": {\n    "other": {"url": "http://other"},\n    "wraith": {"url": "http://wraith"}\n  }\n}\n';
  const removedJson = removeJsonClient("cursor", jsonConfig);
  assert.match(removedJson, /\/\/ keep/);
  assert.equal(parseJsonc(removedJson).mcpServers.other.url, "http://other");
  assert.equal(parseJsonc(removedJson).mcpServers.wraith, undefined);

  const toml = 'model = "x"\n\n[mcp_servers.wraith]\nurl = "http://wraith"\n\n[mcp_servers.other]\nurl = "http://other"\n';
  const withoutWraith = removeTomlTable(toml, "[mcp_servers.wraith]");
  assert.match(withoutWraith, /model = "x"/);
  assert.doesNotMatch(withoutWraith, /mcp_servers\.wraith/);
  assert.match(withoutWraith, /mcp_servers\.other/);

  const mistral = '[[mcp_servers]]\nname = "other"\nurl = "http://other"\n\n[[mcp_servers]]\nname = "wraith"\ntransport = "streamable-http"\n\n[mcp_servers.auth]\ntype = "static"\n';
  const cleaned = removeMistralToml(mistral);
  assert.match(cleaned, /name = "other"/);
  assert.doesNotMatch(cleaned, /name = "wraith"/);
});

test("client config paths and auto detection are cross-platform", () => {
  const linuxEnv = { HOME: "/home/u", XDG_CONFIG_HOME: "/home/u/.config" };
  assert.equal(clientConfigPath("opencode", linuxEnv, "linux"), "/home/u/.config/opencode/opencode.jsonc");
  assert.equal(clientConfigPath("vscode", linuxEnv, "linux"), "/home/u/.config/Code/User/mcp.json");
  const macEnv = { HOME: "/Users/u" };
  assert.equal(clientConfigPath("claude-desktop", macEnv, "darwin"), "/Users/u/Library/Application Support/Claude/claude_desktop_config.json");
  assert.equal(clientConfigPath("vscode", macEnv, "darwin"), "/Users/u/Library/Application Support/Code/User/mcp.json");
  const winEnv = { HOME: "C:\\Users\\u", APPDATA: "C:\\Users\\u\\AppData\\Roaming" };
  assert.equal(clientConfigPath("claude-desktop", winEnv, "win32"), "C:\\Users\\u\\AppData\\Roaming\\Claude\\claude_desktop_config.json");
  assert.equal(clientConfigPath("vscode", winEnv, "win32"), "C:\\Users\\u\\AppData\\Roaming\\Code\\User\\mcp.json");

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-detect-"));
  const env = { HOME: dir, XDG_CONFIG_HOME: path.join(dir, "xdg") };
  assert.equal(detectClient(env, "linux"), "");
  const cursorPath = clientConfigPath("cursor", env, "linux");
  fs.mkdirSync(path.dirname(cursorPath), { recursive: true });
  fs.writeFileSync(cursorPath, "{}");
  assert.equal(detectClient(env, "linux"), "cursor");
});

test("callMcpTool uses modern stateless protocol, headers and structured content", async (t) => {
  const { server, url, requests } = await mockServer();
  t.after(() => server.close());
  const data = await callMcpTool(`${url}/mcp`, "wraith_pat_mock_token_123", "list_jobs", {});
  assert.equal(data.jobs[0].name, "Jobs");
  assert.equal(requests.length, 1);
  const call = requests[0];
  assert.equal(call.method, "POST");
  assert.equal(call.headers["mcp-protocol-version"], "2026-07-28");
  assert.equal(call.headers["mcp-method"], "tools/call");
  assert.equal(call.headers["mcp-name"], "list_jobs");
  assert.equal(call.headers["mcp-session-id"], undefined);
  const message = JSON.parse(call.body);
  assert.equal(message.params._meta["io.modelcontextprotocol/protocolVersion"], "2026-07-28");
  assert.equal(message.params._meta["io.modelcontextprotocol/clientInfo"].name, "wraith-cli");
});

test("callMcpTool falls back to legacy initialize, protocol header and session cleanup", async (t) => {
  const { server, url, requests } = await mockServer({ legacy: true });
  t.after(() => server.close());
  const data = await callMcpTool(`${url}/mcp`, "wraith_pat_mock_token_123", "list_jobs", {});
  assert.equal(data.jobs[0].name, "Jobs");
  const modernAttempt = requests[0];
  assert.equal(modernAttempt.headers["mcp-protocol-version"], "2026-07-28");
  const init = requests.find((r) => JSON.parse(r.body || "{}").method === "initialize");
  const notified = requests.find((r) => JSON.parse(r.body || "{}").method === "notifications/initialized");
  const call = requests.find((r) => JSON.parse(r.body || "{}").method === "tools/call" && r.headers["mcp-session-id"] === "mock-session");
  const deleted = requests.find((r) => r.method === "DELETE");
  assert.ok(init && notified && call && deleted);
  assert.equal(init.headers["mcp-session-id"], undefined);
  assert.equal(notified.headers["mcp-session-id"], "mock-session");
  assert.equal(notified.headers["mcp-protocol-version"], "2025-06-18");
  assert.equal(call.headers["mcp-session-id"], "mock-session");
  assert.equal(call.headers["mcp-protocol-version"], "2025-06-18");
  assert.equal(deleted.headers["mcp-session-id"], "mock-session");
  assert.equal(deleted.headers["mcp-protocol-version"], "2025-06-18");
});

test("probeMcp reports modern and legacy server modes", async (t) => {
  const modern = await mockServer();
  const legacy = await mockServer({ legacy: true });
  t.after(() => { modern.server.close(); legacy.server.close(); });
  const modernProbe = await probeMcp(`${modern.url}/mcp`, "wraith_pat_mock_token_123");
  assert.equal(modernProbe.mode, "modern");
  assert.equal(modernProbe.protocolVersion, "2026-07-28");
  assert.equal(modernProbe.tools.length, MOCK_TOOLS.length);
  assert.equal(modernProbe.serverInfo.name, "wraith");
  const legacyProbe = await probeMcp(`${legacy.url}/mcp`, "wraith_pat_mock_token_123");
  assert.equal(legacyProbe.mode, "legacy");
  assert.equal(legacyProbe.protocolVersion, "2025-06-18");
  assert.equal(legacyProbe.tools.length, MOCK_TOOLS.length);
  assert.ok(legacy.requests.some((r) => r.method === "DELETE"));
});

test("operational commands read sources/jobs/results and export via token", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const env = { WRAITH_PAT: "wraith_pat_mock_token_123" };
  const args = ["--app-url", url, "--mcp-url", `${url}/mcp`];
  const sources = await run(["sources", ...args], env);
  assert.equal(sources.status, 0, sources.stderr);
  assert.match(sources.stdout, /Example/);
  const jobs = await run(["jobs", "--json", ...args], env);
  assert.equal(jobs.status, 0, jobs.stderr);
  assert.equal(JSON.parse(jobs.stdout).jobs[0].id, 7);
  const results = await run(["results", "7", ...args], env);
  assert.equal(results.status, 0, results.stderr);
  assert.match(results.stdout, /Nurse/);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-export-"));
  const outPath = path.join(dir, "results.csv");
  const exported = await run(["export", "7", "--format", "csv", "--output", outPath, ...args], env);
  assert.equal(exported.status, 0, exported.stderr);
  assert.match(fs.readFileSync(outPath, "utf8"), /Nurse,https:\/\/example.com\/1/);
  const emptyHome = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-no-token-"));
  const missingToken = await run(["jobs", "--app-url", url, "--mcp-url", `${url}/mcp`], {
    WRAITH_PAT: "",
    WRAITH_CLIENT: "",
    HOME: emptyHome,
    XDG_CONFIG_HOME: path.join(emptyHome, "xdg"),
  });
  assert.notEqual(missingToken.status, 0);
  assert.match(missingToken.stderr, /personal token is required/i);
});

test("uninstall removes only the Wraith entry and preserves comments", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-uninstall-"));
  const configPath = path.join(dir, "opencode.jsonc");
  fs.writeFileSync(configPath, '{\n  // keep me\n  "theme": "dark",\n  "mcp": {\n    "servers": {\n      "other": {"type": "local"},\n      "wraith": {"type": "remote", "url": "http://wraith"}\n    }\n  }\n}\n');
  const result = await run(["uninstall", "--client", "opencode", "--config", configPath, "--yes"]);
  assert.equal(result.status, 0, result.stderr);
  const text = fs.readFileSync(configPath, "utf8");
  assert.match(text, /\/\/ keep me/);
  const parsed = parseJsonc(text);
  assert.equal(parsed.mcp.servers.other.type, "local");
  assert.equal(parsed.mcp.servers.wraith, undefined);
  const backups = fs.readdirSync(dir).filter((name) => name.includes(".bak-"));
  assert.equal(backups.length, 1);
});

test("uninstall --print does not write and unknown entry is a no-op", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-uninstall-print-"));
  const configPath = path.join(dir, "cursor.json");
  const original = '{\n  "mcpServers": {\n    "other": {"url": "http://other"}\n  }\n}\n';
  fs.writeFileSync(configPath, original);
  const result = await run(["uninstall", "--client", "cursor", "--config", configPath, "--print"]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(fs.readFileSync(configPath, "utf8"), original);
});


test("setup and uninstall support --client auto with an isolated HOME", async (t) => {
  const { server, url, requests } = await mockServer();
  t.after(() => server.close());
  const homeDir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-auto-"));
  const env = { HOME: homeDir, XDG_CONFIG_HOME: path.join(homeDir, "xdg") };
  const opencodePath = clientConfigPath("opencode", env, process.platform);
  fs.mkdirSync(path.dirname(opencodePath), { recursive: true });
  fs.writeFileSync(opencodePath, '{\n  // auto detected\n  "theme": "dark"\n}\n');
  const setup = await run([
    "setup", "--client", "auto", "--app-url", url, "--mcp-url", `${url}/mcp`,
    "--username", "admin", "--password", "correct horse", "--yes",
  ], env);
  assert.equal(setup.status, 0, setup.stderr);
  assert.match(setup.stdout, /Detected OpenCode/);
  assert.equal(requests.filter((req) => req.url === "/api/v1/tokens").length, 1);
  const written = fs.readFileSync(opencodePath, "utf8");
  assert.match(written, /auto detected/);
  assert.equal(parseJsonc(written).mcp.servers.wraith.url, `${url}/mcp`);
  const removed = await run(["uninstall", "--client", "auto", "--yes"], env);
  assert.equal(removed.status, 0, removed.stderr);
  const cleaned = fs.readFileSync(opencodePath, "utf8");
  assert.match(cleaned, /auto detected/);
  assert.equal(parseJsonc(cleaned).mcp.servers.wraith, undefined);
});


test("CLI version matches package.json and defaults to the all-in-one port", async () => {
  const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
  const version = await run(["--version"]);
  assert.equal(version.status, 0, version.stderr);
  assert.equal(version.stdout.trim(), pkg.version);
  const help = await run(["--help"]);
  assert.match(help.stdout, /default http:\/\/localhost:8080/);
});

test("setup replaces a stale token from another instance", async (t) => {
  const { server, url, requests } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-stale-"));
  const configPath = path.join(dir, "cursor.json");
  fs.writeFileSync(configPath, JSON.stringify({
    mcpServers: {
      wraith: { url: "http://other-instance/mcp", headers: { Authorization: "Bearer wraith_pat_stale_token" } },
    },
  }, null, 2));
  const result = await run([
    "setup", "--client", "cursor", "--config", configPath,
    "--app-url", url, "--mcp-url", `${url}/mcp`,
    "--username", "admin", "--password", "correct horse", "--yes",
  ]);
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /was rejected by/);
  assert.match(result.stdout, /Personal token created and stored/);
  assert.equal(requests.filter((req) => req.url === "/api/v1/tokens").length, 1);
  const written = JSON.parse(fs.readFileSync(configPath, "utf8"));
  assert.equal(written.mcpServers.wraith.headers.Authorization, "Bearer wraith_pat_mock_token_123");
});


test("status reads the saved token from a client config with --client", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-status-client-"));
  const configPath = path.join(dir, "cursor.json");
  fs.writeFileSync(configPath, JSON.stringify({
    mcpServers: {
      wraith: { url: `${url}/mcp`, headers: { Authorization: "Bearer wraith_pat_mock_token_123" } },
    },
  }, null, 2));
  const result = await run([
    "status", "--client", "cursor", "--config", configPath,
    "--app-url", url, "--mcp-url", `${url}/mcp`,
  ]);
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /\[ok\] token: accepted/);
});


test("operational commands read the saved token from a client config", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-op-client-"));
  const configPath = path.join(dir, "cursor.json");
  fs.writeFileSync(configPath, JSON.stringify({
    mcpServers: {
      wraith: { url: `${url}/mcp`, headers: { Authorization: "Bearer wraith_pat_mock_token_123" } },
    },
  }, null, 2));
  const explicit = await run([
    "jobs", "--json", "--client", "cursor", "--config", configPath,
    "--app-url", url, "--mcp-url", `${url}/mcp`,
  ], { WRAITH_PAT: "", WRAITH_CLIENT: "", HOME: dir, XDG_CONFIG_HOME: path.join(dir, "xdg") });
  assert.equal(explicit.status, 0, explicit.stderr);
  assert.equal(JSON.parse(explicit.stdout).jobs[0].id, 7);
  // Automatic client detection also resolves a saved token when no env token is set.
  const cursorPath = clientConfigPath("cursor", { HOME: dir, XDG_CONFIG_HOME: path.join(dir, "xdg") }, process.platform);
  fs.mkdirSync(path.dirname(cursorPath), { recursive: true });
  fs.copyFileSync(configPath, cursorPath);
  const auto = await run(["jobs", "--json", "--app-url", url, "--mcp-url", `${url}/mcp`], {
    WRAITH_PAT: "", WRAITH_CLIENT: "", HOME: dir, XDG_CONFIG_HOME: path.join(dir, "xdg"),
  });
  assert.equal(auto.status, 0, auto.stderr);
  assert.equal(JSON.parse(auto.stdout).jobs[0].id, 7);
});

test("status reports protocol and supports --json", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-status-json-"));
  const result = await run([
    "status", "--json", "--token", "wraith_pat_mock_token_123",
    "--app-url", url, "--mcp-url", `${url}/mcp`,
  ], { HOME: home, XDG_CONFIG_HOME: path.join(home, "xdg") });
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.ok, true);
  assert.equal(report.token.ok, true);
  assert.equal(report.protocol.mode, "modern");
  assert.equal(report.protocol.protocolVersion, "2026-07-28");
  assert.equal(report.protocol.toolCount, MOCK_TOOLS.length);
});


test("upsertInstructions preserves existing content and updates idempotently", () => {
  const first = upsertInstructions("# Project\n\nKeep this.\n");
  assert.match(first, /Keep this\./);
  assert.match(first, /Wraith MCP/);
  const second = upsertInstructions(first);
  assert.equal(second, first);
  assert.equal((first.match(/wraith:instructions:start/g) || []).length, 1);
  assert.match(WRAITH_INSTRUCTIONS, /canonical-flow/);
});

test("setup --write-instructions creates AGENTS.md with Wraith guidance", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-instructions-"));
  const configPath = path.join(dir, "cursor.json");
  const instructionsPath = path.join(dir, "AGENTS.md");
  fs.writeFileSync(instructionsPath, "# Existing\n");
  const result = await run([
    "setup", "--client", "cursor", "--config", configPath,
    "--mcp-url", `${url}/mcp`, "--token", "wraith_pat_existing",
    "--write-instructions", "--instructions-path", instructionsPath, "--yes",
  ]);
  assert.equal(result.status, 0, result.stderr);
  const text = fs.readFileSync(instructionsPath, "utf8");
  assert.match(text, /# Existing/);
  assert.match(text, /Wraith MCP/);
  assert.match(text, /wraith:\/\/guide\/canonical-flow/);
  assert.match(result.stdout, /Wrote Wraith instructions/);
});

test("guide and capabilities commands read MCP resources and schemas", async (t) => {
  const { server, url, requests } = await mockServer();
  t.after(() => server.close());
  const env = { WRAITH_PAT: "wraith_pat_mock_token_123" };
  const args = ["--app-url", url, "--mcp-url", `${url}/mcp`];
  const listed = await run(["guide", ...args], env);
  assert.equal(listed.status, 0, listed.stderr);
  assert.match(listed.stdout, /wraith:\/\/guide\/canonical-flow/);
  const topic = await run(["guide", "recipes", ...args], env);
  assert.equal(topic.status, 0, topic.stderr);
  assert.match(topic.stdout, /# Guide for wraith:\/\/guide\/recipes/);
  const readReq = requests.find((r) => JSON.parse(r.body || "{}").method === "resources/read");
  assert.equal(readReq.headers["mcp-name"], "wraith://guide/recipes");
  const caps = await run(["capabilities", ...args], env);
  assert.equal(caps.status, 0, caps.stderr);
  assert.match(caps.stdout, /Capability version: 2026.12.1/);
  assert.match(caps.stdout, /extract_lines/);
  const capsJson = await run(["capabilities", "--json", ...args], env);
  assert.equal(JSON.parse(capsJson.stdout).capability_version, "2026.12.1");
});

test("recipe and workflow validate/probe/preview commands report coaching", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const env = { WRAITH_PAT: "wraith_pat_mock_token_123" };
  const args = ["--app-url", url, "--mcp-url", `${url}/mcp`];
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-validate-"));
  const recipePath = path.join(dir, "recipe.yml");
  const workflowPath = path.join(dir, "workflow.yml");
  fs.writeFileSync(recipePath, "steps: []\n");
  fs.writeFileSync(workflowPath, "version: 1\nsteps: []\n");
  const recipe = await run(["recipe", "validate", recipePath, ...args], env);
  assert.equal(recipe.status, 0, recipe.stderr);
  assert.match(recipe.stdout, /Recipe is valid/);
  assert.match(recipe.stdout, /archive_throttle/);
  assert.match(recipe.stdout, /wraith:\/\/guide\/recipes/);
  const probe = await run(["recipe", "probe", "--url", "https://example.com", "--engine", "http", recipePath, ...args], env);
  assert.equal(probe.status, 0, probe.stderr);
  assert.match(probe.stdout, /2 item\(s\)/);
  const workflow = await run(["workflow", "validate", workflowPath, ...args], env);
  assert.equal(workflow.status, 0, workflow.stderr);
  assert.match(workflow.stdout, /workflow_filter/);
  const preview = await run(["workflow", "preview", "--source-ids", "1,2", workflowPath, ...args], env);
  assert.equal(preview.status, 0, preview.stderr);
  assert.match(preview.stdout, /keep: 2 -> 1/);
  assert.match(preview.stdout, /stale samples: 1/);
});

test("CLI tool errors include field, hint and docs explanations", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const env = { WRAITH_PAT: "wraith_pat_mock_token_123" };
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-error-"));
  const recipePath = path.join(dir, "recipe.yml");
  fs.writeFileSync(recipePath, "boom");
  const result = await run(["recipe", "validate", recipePath, "--app-url", url, "--mcp-url", `${url}/mcp`], env);
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Invalid recipe/);
  assert.match(result.stderr, /field: recipe/);
  assert.match(result.stderr, /hint: Fix the recipe/);
  assert.match(result.stderr, /docs: wraith:\/\/guide\/recipes/);
  const error = Object.assign(new Error("bad"), { field: "egress_mode", expected: ["tor"], hint: "Ask.", docsResource: "wraith://guide/egress", retryable: false });
  assert.match(formatErrorDetails(error), /expected: tor/);
});

test("status --json reports versions, compatibility and capabilities", async (t) => {
  const { server, url } = await mockServer();
  t.after(() => server.close());
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "wraith-cli-status-compat-"));
  const result = await run([
    "status", "--json", "--token", "wraith_pat_mock_token_123",
    "--app-url", url, "--mcp-url", `${url}/mcp`,
  ], { HOME: home, XDG_CONFIG_HOME: path.join(home, "xdg") });
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.versions.cli, JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8")).version);
  assert.equal(report.compatibility.ok, true);
  assert.deepEqual(report.compatibility.missingTools, []);
  assert.equal(report.capabilities.version, "2026.12.1");
  assert.deepEqual(report.capabilities.extractors, ["http", "browser"]);
});
