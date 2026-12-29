#!/usr/bin/env node
/** Zero-dependency companion CLI for Wraith. */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import readline from "node:readline/promises";
import { spawnSync } from "node:child_process";

const VERSION = (() => {
  try {
    return JSON.parse(fs.readFileSync(new URL("./package.json", import.meta.url), "utf8")).version || "0.0.0";
  } catch {
    return "0.0.0";
  }
})();
const DEFAULT_APP_URL = "http://localhost:8080";
const TOKEN_ENV = "WRAITH_PAT";
const CLIENT_INFO = { name: "wraith-cli", version: VERSION };
const MODERN_PROTOCOL = "2026-07-28";
const LEGACY_PROTOCOL = "2025-06-18";
const MODERN_ERROR_CODES = new Set([-32020, -32021, -32022]);
const DEFAULT_MCP_TIMEOUT_MS = 180000;
const CORE_TOOLS = [
  "wraith_overview", "list_sources", "fetch_page", "validate_recipe",
  "create_source", "refresh_sample", "validate_workflow", "create_job", "run_job",
];

const CLIENT_ORDER = [
  "opencode",
  "claude-code",
  "claude-desktop",
  "codex",
  "cursor",
  "vscode",
  "windsurf",
  "gemini",
  "mistral",
];

function home(env = process.env) {
  return env.HOME || env.USERPROFILE || os.homedir();
}

function joinForPlatform(platform, ...parts) {
  return platform === "win32" ? path.win32.join(...parts) : path.posix.join(...parts);
}

function jsonClient(label, configPath, apply) {
  return { label, kind: "json", configPath, apply };
}

const CLIENTS = {
  opencode: jsonClient(
    "OpenCode",
    (env, platform = process.platform) => joinForPlatform(platform, env.XDG_CONFIG_HOME || joinForPlatform(platform, home(env), ".config"), "opencode", "opencode.jsonc"),
    (config, { url, token }) => {
      config.$schema = config.$schema || "https://opencode.ai/config.json";
      config.mcp = config.mcp || {};
      config.mcp.servers = config.mcp.servers || {};
      config.mcp.servers.wraith = {
        type: "remote",
        url,
        oauth: false,
        headers: { Authorization: `Bearer ${token}` },
      };
      return config;
    }
  ),
  "claude-desktop": jsonClient(
    "Claude Desktop",
    (env, platform = process.platform) => {
      if (platform === "darwin") return joinForPlatform(platform, home(env), "Library", "Application Support", "Claude", "claude_desktop_config.json");
      if (platform === "win32") return joinForPlatform(platform, env.APPDATA || joinForPlatform(platform, home(env), "AppData", "Roaming"), "Claude", "claude_desktop_config.json");
      return joinForPlatform(platform, env.XDG_CONFIG_HOME || joinForPlatform(platform, home(env), ".config"), "Claude", "claude_desktop_config.json");
    },
    (config, { url, token }) => {
      config.mcpServers = config.mcpServers || {};
      config.mcpServers.wraith = { type: "http", url, headers: { Authorization: `Bearer ${token}` } };
      return config;
    }
  ),
  cursor: jsonClient(
    "Cursor",
    (env, platform = process.platform) => joinForPlatform(platform, home(env), ".cursor", "mcp.json"),
    (config, { url, token }) => {
      config.mcpServers = config.mcpServers || {};
      config.mcpServers.wraith = { url, headers: { Authorization: `Bearer ${token}` } };
      return config;
    }
  ),
  vscode: jsonClient(
    "VS Code",
    (env, platform = process.platform) => {
      if (platform === "darwin") return joinForPlatform(platform, home(env), "Library", "Application Support", "Code", "User", "mcp.json");
      if (platform === "win32") return joinForPlatform(platform, env.APPDATA || joinForPlatform(platform, home(env), "AppData", "Roaming"), "Code", "User", "mcp.json");
      return joinForPlatform(platform, env.XDG_CONFIG_HOME || joinForPlatform(platform, home(env), ".config"), "Code", "User", "mcp.json");
    },
    (config, { url, token }) => {
      config.servers = config.servers || {};
      config.servers.wraith = { type: "http", url, headers: { Authorization: `Bearer ${token}` } };
      return config;
    }
  ),
  windsurf: jsonClient(
    "Windsurf",
    (env, platform = process.platform) => joinForPlatform(platform, home(env), ".codeium", "windsurf", "mcp_config.json"),
    (config, { url, token }) => {
      config.mcpServers = config.mcpServers || {};
      config.mcpServers.wraith = { serverUrl: url, headers: { Authorization: `Bearer ${token}` } };
      return config;
    }
  ),
  gemini: jsonClient(
    "Gemini CLI",
    (env, platform = process.platform) => joinForPlatform(platform, home(env), ".gemini", "settings.json"),
    (config, { url, token }) => {
      config.mcpServers = config.mcpServers || {};
      config.mcpServers.wraith = { httpUrl: url, headers: { Authorization: `Bearer ${token}` } };
      return config;
    }
  ),
  codex: {
    label: "Codex CLI",
    kind: "toml",
    configPath: (env, platform = process.platform) => joinForPlatform(platform, home(env), ".codex", "config.toml"),
    tokenMode: "env",
    render({ url }) {
      return `[mcp_servers.wraith]\nurl = ${JSON.stringify(url)}\nbearer_token_env_var = "${TOKEN_ENV}"`;
    },
    applyToml(content, { url }) {
      return upsertTomlTable(content, "[mcp_servers.wraith]", `[mcp_servers.wraith]\nurl = ${JSON.stringify(url)}\nbearer_token_env_var = "${TOKEN_ENV}"`);
    },
    removeToml(content) {
      return removeTomlTable(content, "[mcp_servers.wraith]");
    },
  },
  mistral: {
    label: "Mistral Vibe",
    kind: "toml",
    configPath: (env, platform = process.platform) => joinForPlatform(platform, home(env), ".vibe", "config.toml"),
    tokenMode: "env",
    render({ url }) {
      return `[[mcp_servers]]\nname = "wraith"\ntransport = "streamable-http"\nurl = ${JSON.stringify(url)}\n\n[mcp_servers.auth]\ntype = "static"\napi_key_env = "${TOKEN_ENV}"\napi_key_header = "Authorization"\napi_key_format = "Bearer {token}"`;
    },
    applyToml(content, { url }) {
      return upsertMistralToml(content, this.render({ url }));
    },
    removeToml(content) {
      return removeMistralToml(content);
    },
  },
  "claude-code": {
    label: "Claude Code",
    kind: "command",
    command({ url, token }) {
      return {
        executable: "claude",
        args: ["mcp", "add", "--transport", "http", "wraith", url, "--header", `Authorization: Bearer ${token}`],
      };
    },
    removeCommand() {
      return { executable: "claude", args: ["mcp", "remove", "wraith"] };
    },
  },
};

export function clientConfigPath(clientId, env = process.env, platform = process.platform) {
  const client = CLIENTS[clientId];
  if (!client || !client.configPath) return null;
  return client.configPath(env, platform);
}

/** Remove JSONC comments and trailing commas outside strings. */
export function parseJsonc(text) {
  let output = "";
  let inString = false;
  let escaped = false;
  let lineComment = false;
  let blockComment = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    const next = text[i + 1];
    if (lineComment) {
      if (ch === "\n") { lineComment = false; output += ch; }
      continue;
    }
    if (blockComment) {
      if (ch === "*" && next === "/") { blockComment = false; i += 1; }
      continue;
    }
    if (inString) {
      output += ch;
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') { inString = true; output += ch; continue; }
    if (ch === "/" && next === "/") { lineComment = true; i += 1; continue; }
    if (ch === "/" && next === "*") { blockComment = true; i += 1; continue; }
    output += ch;
  }
  // Remove trailing commas before } or ] outside strings.
  let cleaned = "";
  inString = false; escaped = false;
  for (let i = 0; i < output.length; i += 1) {
    const ch = output[i];
    if (inString) {
      cleaned += ch;
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') { inString = true; cleaned += ch; continue; }
    if (ch === ",") {
      let j = i + 1;
      while (j < output.length && /\s/.test(output[j])) j += 1;
      if (output[j] === "}" || output[j] === "]") continue;
    }
    cleaned += ch;
  }
  return JSON.parse(cleaned);
}

export function upsertTomlTable(content, header, block) {
  const lines = content ? content.split(/\r?\n/) : [];
  const start = lines.findIndex((line) => line.trim() === header);
  const blockLines = block.split("\n");
  if (start === -1) {
    const trimmed = content.trimEnd();
    return `${trimmed ? `${trimmed}\n\n` : ""}${block}\n`;
  }
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i += 1) {
    if (/^\s*\[/.test(lines[i])) { end = i; break; }
  }
  const before = lines.slice(0, start);
  const after = lines.slice(end);
  const merged = [...before, ...blockLines, ...(after.length ? [""] : []), ...after];
  return `${merged.join("\n").trimEnd()}\n`;
}

function upsertMistralToml(content, block) {
  // Remove an existing Wraith entry (including its [mcp_servers.auth] table) before appending.
  if (!content.trim()) return `${block}\n`;
  const lines = content.split(/\r?\n/);
  const kept = [];
  let skip = false;
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (trimmed === "[[mcp_servers]]") {
      let end = i + 1;
      let isWraith = false;
      while (end < lines.length && !lines[end].trim().startsWith("[[")) {
        if (/^\s*name\s*=\s*"wraith"/.test(lines[end])) isWraith = true;
        if (lines[end].trim().startsWith("[") && !lines[end].trim().startsWith("[mcp_servers.auth]")) {
          if (end > i) break;
        }
        end += 1;
      }
      if (isWraith) { i = end - 1; skip = true; continue; }
      skip = false;
    }
    if (skip && trimmed.startsWith("[")) skip = false;
    if (!skip) kept.push(lines[i]);
  }
  const cleaned = kept.join("\n").trim();
  return `${cleaned ? `${cleaned}\n\n` : ""}${block}\n`;
}

export function removeTomlTable(content, header) {
  if (!content || !content.trim()) return content || "";
  const lines = content.split(/\r?\n/);
  const start = lines.findIndex((line) => line.trim() === header);
  if (start === -1) return content;
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i += 1) {
    if (/^\s*\[/.test(lines[i])) { end = i; break; }
  }
  const kept = [...lines.slice(0, start), ...lines.slice(end)];
  return `${kept.join("\n").trimEnd()}\n`;
}

export function removeMistralToml(content) {
  if (!content || !content.trim()) return content || "";
  const lines = content.split(/\r?\n/);
  const kept = [];
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (trimmed === "[[mcp_servers]]") {
      let end = i + 1;
      let isWraith = false;
      while (end < lines.length && !lines[end].trim().startsWith("[[")) {
        if (/^\s*name\s*=\s*"wraith"/.test(lines[end])) isWraith = true;
        if (lines[end].trim().startsWith("[") && !lines[end].trim().startsWith("[mcp_servers.auth]")) break;
        end += 1;
      }
      if (isWraith) { i = end - 1; continue; }
    }
    kept.push(lines[i]);
  }
  return `${kept.join("\n").trimEnd()}\n`;
}

function skipJsoncTrivia(text, index) {
  let i = index;
  while (i < text.length) {
    const ch = text[i];
    const next = text[i + 1];
    if (/\s/.test(ch)) { i += 1; continue; }
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < text.length && text[i] !== "\n") i += 1;
      continue;
    }
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < text.length && !(text[i] === "*" && text[i + 1] === "/")) i += 1;
      i += 2;
      continue;
    }
    break;
  }
  return i;
}

function scanJsonStringEnd(text, start) {
  let i = start + 1;
  while (i < text.length) {
    if (text[i] === "\\") { i += 2; continue; }
    if (text[i] === '"') return i + 1;
    i += 1;
  }
  return -1;
}

function scanJsonValueEnd(text, start) {
  let i = skipJsoncTrivia(text, start);
  if (text[i] === '"') return scanJsonStringEnd(text, i);
  if (text[i] === "{" || text[i] === "[") {
    const open = text[i];
    const close = open === "{" ? "}" : "]";
    let depth = 0;
    while (i < text.length) {
      const ch = text[i];
      if (ch === '"') {
        const end = scanJsonStringEnd(text, i);
        if (end < 0) return text.length;
        i = end;
        continue;
      }
      if (ch === "/" && (text[i + 1] === "/" || text[i + 1] === "*")) {
        i = skipJsoncTrivia(text, i);
        continue;
      }
      if (ch === open) depth += 1;
      else if (ch === close) {
        depth -= 1;
        if (depth === 0) return i + 1;
      }
      i += 1;
    }
    return i;
  }
  while (i < text.length && !/[\s,\]}]/.test(text[i])) i += 1;
  return i;
}

function parseObjectProperties(objectText) {
  const props = [];
  let i = 1;
  let closeIndex = -1;
  while (i < objectText.length) {
    i = skipJsoncTrivia(objectText, i);
    if (i >= objectText.length) break;
    if (objectText[i] === "}") { closeIndex = i; break; }
    if (objectText[i] === ",") { i += 1; continue; }
    if (objectText[i] !== '"') return { props, closeIndex: objectText.length - 1, invalid: true };
    const keyStart = i;
    const keyEnd = scanJsonStringEnd(objectText, i);
    if (keyEnd < 0) return { props, closeIndex: objectText.length - 1, invalid: true };
    let key;
    try { key = JSON.parse(objectText.slice(keyStart, keyEnd)); } catch { return { props, closeIndex: objectText.length - 1, invalid: true }; }
    i = skipJsoncTrivia(objectText, keyEnd);
    if (objectText[i] !== ":") return { props, closeIndex: objectText.length - 1, invalid: true };
    const valueStart = skipJsoncTrivia(objectText, i + 1);
    const valueEnd = scanJsonValueEnd(objectText, valueStart);
    props.push({ key, keyStart, keyEnd, valueStart, valueEnd });
    i = skipJsoncTrivia(objectText, valueEnd);
    if (objectText[i] === ",") i += 1;
  }
  return { props, closeIndex, invalid: closeIndex === -1 };
}

function lineIndentAt(text, index) {
  const lineStart = text.lastIndexOf("\n", index - 1) + 1;
  const prefix = text.slice(lineStart, index);
  return /^[ \t]*$/.test(prefix) ? prefix : "";
}

function formatJsonValue(value, indent) {
  const raw = JSON.stringify(value, null, 2);
  if (raw === undefined) return "null";
  const lines = raw.split("\n");
  if (lines.length === 1) return raw;
  return [lines[0], ...lines.slice(1).map((line) => indent + line)].join("\n");
}

function buildNestedValue(path, value) {
  let nested = value;
  for (let i = path.length - 1; i >= 0; i -= 1) nested = { [path[i]]: nested };
  return nested;
}

function insertJsonProperty(objectText, parsed, key, value, baseIndent) {
  const keyIndent = parsed.props.length
    ? (lineIndentAt(objectText, parsed.props[parsed.props.length - 1].keyStart) || `${baseIndent}  `)
    : `${baseIndent}  `;
  const entry = `${JSON.stringify(key)}: ${formatJsonValue(value, keyIndent)}`;
  if (!parsed.props.length) {
    const close = parsed.closeIndex;
    const inner = objectText.slice(1, close);
    if (!inner.trim()) {
      return `{\n${keyIndent}${entry}\n${baseIndent}${objectText.slice(close)}`;
    }
    return `${objectText.slice(0, close)}${keyIndent}${entry}\n${baseIndent}${objectText.slice(close)}`;
  }
  const last = parsed.props[parsed.props.length - 1];
  const after = skipJsoncTrivia(objectText, last.valueEnd);
  const hasComma = objectText[after] === ",";
  const insertionIndex = hasComma ? after + 1 : last.valueEnd;
  const prefix = hasComma ? "" : ",";
  return `${objectText.slice(0, insertionIndex)}${prefix}\n${keyIndent}${entry}${objectText.slice(insertionIndex)}`;
}

function patchJsoncObject(objectText, path, value, baseIndent) {
  const parsed = parseObjectProperties(objectText);
  if (parsed.invalid) throw new Error("Existing client config could not be edited safely; refusing to rewrite it.");
  const key = path[0];
  const prop = parsed.props.find((entry) => entry.key === key);
  if (path.length === 1) {
    if (!prop) return insertJsonProperty(objectText, parsed, key, value, baseIndent);
    const indent = lineIndentAt(objectText, prop.keyStart) || `${baseIndent}  `;
    return `${objectText.slice(0, prop.valueStart)}${formatJsonValue(value, indent)}${objectText.slice(prop.valueEnd)}`;
  }
  const rest = path.slice(1);
  if (!prop) {
    return insertJsonProperty(objectText, parsed, key, buildNestedValue(rest, value), baseIndent);
  }
  const child = objectText.slice(prop.valueStart, prop.valueEnd);
  const indent = lineIndentAt(objectText, prop.keyStart) || `${baseIndent}  `;
  const replacement = child.trim().startsWith("{") && child.trim().endsWith("}")
    ? patchJsoncObject(child, rest, value, indent)
    : formatJsonValue(buildNestedValue(rest, value), indent);
  return `${objectText.slice(0, prop.valueStart)}${replacement}${objectText.slice(prop.valueEnd)}`;
}

export function patchJsonc(existingText, path, value) {
  if (!existingText || !existingText.trim()) {
    return `${JSON.stringify(buildNestedValue(path, value), null, 2)}\n`;
  }
  const rootStart = skipJsoncTrivia(existingText, 0);
  if (existingText[rootStart] !== "{") throw new Error("Existing client config is not a JSON object; refusing to overwrite it.");
  const rootEnd = scanJsonValueEnd(existingText, rootStart);
  const root = existingText.slice(rootStart, rootEnd);
  const updated = patchJsoncObject(root, path, value, "");
  return `${existingText.slice(0, rootStart)}${updated}${existingText.slice(rootEnd)}`;
}

function removeJsonProperty(objectText, path, baseIndent) {
  const parsed = parseObjectProperties(objectText);
  if (parsed.invalid) throw new Error("Existing client config could not be edited safely; refusing to rewrite it.");
  const key = path[0];
  const prop = parsed.props.find((entry) => entry.key === key);
  if (!prop) return objectText;
  if (path.length > 1) {
    const child = objectText.slice(prop.valueStart, prop.valueEnd);
    if (!child.trim().startsWith("{") || !child.trim().endsWith("}")) return objectText;
    const indent = lineIndentAt(objectText, prop.keyStart) || `${baseIndent}  `;
    const replacement = removeJsonProperty(child, path.slice(1), indent);
    return `${objectText.slice(0, prop.valueStart)}${replacement}${objectText.slice(prop.valueEnd)}`;
  }
  let start = prop.keyStart;
  const lineStart = objectText.lastIndexOf("\n", prop.keyStart - 1) + 1;
  if (/^[ \t]*$/.test(objectText.slice(lineStart, prop.keyStart))) start = lineStart;
  let end = prop.valueEnd;
  const after = skipJsoncTrivia(objectText, end);
  if (objectText[after] === ",") {
    end = after + 1;
    if (objectText[end] === "\n") end += 1;
    else if (objectText[end] === "\r" && objectText[end + 1] === "\n") end += 2;
  } else {
    let prev = start - 1;
    while (prev >= 0 && /\s/.test(objectText[prev])) prev -= 1;
    if (objectText[prev] === ",") start = prev;
  }
  return `${objectText.slice(0, start)}${objectText.slice(end)}`;
}

export function removeJsoncPath(existingText, path) {
  const rootStart = skipJsoncTrivia(existingText, 0);
  if (existingText[rootStart] !== "{") throw new Error("Existing client config is not a JSON object.");
  const rootEnd = scanJsonValueEnd(existingText, rootStart);
  const root = existingText.slice(rootStart, rootEnd);
  const updated = removeJsonProperty(root, path, "");
  return `${existingText.slice(0, rootStart)}${updated}${existingText.slice(rootEnd)}`;
}

function clientEntryPath(clientId) {
  if (clientId === "opencode") return ["mcp", "servers", "wraith"];
  if (clientId === "vscode") return ["servers", "wraith"];
  return ["mcpServers", "wraith"];
}

function getPathValue(config, path) {
  let current = config;
  for (const key of path) current = current?.[key];
  return current;
}

export function applyJsonClient(clientId, existingText, values) {
  const client = CLIENTS[clientId];
  let config = {};
  if (existingText && existingText.trim()) config = parseJsonc(existingText);
  if (config === null || typeof config !== "object" || Array.isArray(config)) {
    throw new Error("Existing client config is not a JSON object; refusing to overwrite it.");
  }
  const hadExisting = Boolean(existingText && existingText.trim());
  config = client.apply(JSON.parse(JSON.stringify(config)), values);
  if (!hadExisting) {
    const newline = existingText && existingText.endsWith("\n") ? "" : "\n";
    return `${JSON.stringify(config, null, 2)}${newline}`;
  }
  const entryPath = clientEntryPath(clientId);
  let updated = existingText;
  if (clientId === "opencode" && config.$schema && getPathValue(parseJsonc(updated), ["$schema"]) === undefined) {
    updated = patchJsonc(updated, ["$schema"], config.$schema);
  }
  updated = patchJsonc(updated, entryPath, getPathValue(config, entryPath));
  return updated;
}

export function removeJsonClient(clientId, existingText) {
  if (!existingText || !existingText.trim()) return existingText || "";
  const config = parseJsonc(existingText);
  if (config === null || typeof config !== "object" || Array.isArray(config)) {
    throw new Error("Existing client config is not a JSON object; refusing to overwrite it.");
  }
  return removeJsoncPath(existingText, clientEntryPath(clientId));
}

export function detectClient(env = process.env, platform = process.platform) {
  for (const id of CLIENT_ORDER) {
    const client = CLIENTS[id];
    if (!client.configPath) continue;
    const configPath = client.configPath(env, platform);
    if (fs.existsSync(configPath)) return id;
    const parent = path.dirname(configPath);
    if (id === "opencode" && fs.existsSync(parent)) return id;
    if (id === "claude-desktop" && fs.existsSync(parent)) return id;
  }
  if (fs.existsSync(joinForPlatform(platform, home(env), ".claude"))) return "claude-code";
  return "";
}
export function extractExistingToken(clientId, text) {
  const client = CLIENTS[clientId];
  if (!client || client.kind !== "json" || !text || !text.trim()) return "";
  try {
    const config = parseJsonc(text);
    let entry;
    if (clientId === "opencode") entry = config?.mcp?.servers?.wraith;
    else if (clientId === "vscode") entry = config?.servers?.wraith;
    else entry = config?.mcpServers?.wraith;
    const header = entry?.headers?.Authorization || entry?.headers?.authorization || "";
    const match = String(header).match(/^Bearer\s+(wraith_pat_\S+)$/);
    return match ? match[1] : "";
  } catch {
    return "";
  }
}

export function deriveMcpUrl(appUrl, env = process.env) {
  if (env.WRAITH_MCP_URL) return env.WRAITH_MCP_URL;
  try {
    const parsed = new URL(appUrl);
    const local = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(parsed.hostname);
    if (local && parsed.protocol === "http:" && (parsed.port === "" || parsed.port === "80" || parsed.port === "3000")) {
      return `${parsed.protocol}//${parsed.hostname}:8765/mcp`;
    }
    return `${parsed.origin}/mcp`;
  } catch {
    return "http://localhost:8765/mcp";
  }
}

function parseArgs(argv) {
  const args = { _: [] };
  const booleans = new Set(["yes", "print", "help", "version", "rotate", "doctor", "json", "wait", "write-instructions"]);
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (!arg.startsWith("--")) { args._.push(arg); continue; }
    const eq = arg.indexOf("=");
    const key = eq === -1 ? arg.slice(2) : arg.slice(2, eq);
    if (booleans.has(key)) { args[key] = true; continue; }
    const value = eq === -1 ? argv[++i] : arg.slice(eq + 1);
    if (value === undefined) throw new Error(`Missing value for --${key}`);
    args[key] = value;
  }
  return args;
}

function helpText() {
  return `Wraith companion CLI ${VERSION}

Usage:
  wraith setup [options]
  wraith status [options] [--json]
  wraith doctor [options] [--json]
  wraith uninstall [options]
  wraith sources [--json]
  wraith jobs [--json]
  wraith run <job_id> [--wait] [--timeout 120] [--json]
  wraith results <job_id> [--limit 50] [--json]
  wraith export <job_id> [--format csv|json] [--output file] [--json]
  wraith guide [topic] [--json]
  wraith capabilities [--json]
  wraith recipe validate [file] [--json]
  wraith recipe probe --url <url> [file] [--engine http|browser] [--egress-mode tor|proxies|direct] [--json]
  wraith workflow validate [file] [--json]
  wraith workflow preview --source-ids 1,2 [file] [--inputs JSON] [--sample-limit 100] [--json]

Setup options:
  --client <id>        ${CLIENT_ORDER.join(", ")}, or auto
  --config <path>      Override the client config file path
  --app-url <url>      Wraith app URL (default ${DEFAULT_APP_URL})
  --mcp-url <url>      MCP endpoint (default derived from app URL)
  --username <name>    Local username (or WRAITH_USERNAME)
  --password <value>   Local password (or WRAITH_PASSWORD / hidden prompt)
  --token <pat>        Use an existing personal token (or WRAITH_PAT) instead of logging in
  --token-label <str>  Label for the minted token (default "wraith setup")
  --rotate             Mint a new token even if the client config already has one
  --write-instructions Write/update AGENTS.md with Wraith usage guidance for coding agents
  --instructions-path  Override the instructions file path (default ./AGENTS.md)
  --yes                Do not ask for confirmation
  --print              Print the config instead of writing it

Common options:
  --app-url <url>      Wraith app URL (default ${DEFAULT_APP_URL})
  --mcp-url <url>      MCP endpoint (default derived from app URL)
  --token <pat>        Personal token (or WRAITH_PAT)
  --client <id|auto>   Read the saved token from this client's config (status, doctor and operational commands)
  --config <path>      Override the client config path used with --client
  --json               Machine-readable output for status/doctor and operational commands

Uninstall options:
  --client <id|auto>   Client to remove the Wraith entry from
  --config <path>      Override the client config file path
  --yes                Do not ask for confirmation
  --print              Print the resulting config instead of writing it

Operational commands use the MCP endpoint with modern protocol (2026-07-28) and legacy fallback.
  sources              List sources
  jobs                 List jobs
  run <job_id>         Start a job run (add --wait to poll to completion)
  results <job_id>     Show the latest selected results for a job
  export <job_id>      Export latest selected results as CSV or JSON
  guide [topic]        Read MCP guidance resources (canonical-flow, recipes, transforms, workflows, formats, egress, delivery, capabilities)
  capabilities         Show supported extractors, transforms, formats, limits and examples
  recipe validate      Validate a recipe with lint warnings and suggestions
  recipe probe         Test a recipe against a URL without creating a source
  workflow validate    Validate a workflow with lint warnings and suggestions
  workflow preview     Preview a workflow against cached source samples

Examples:
  node services/cli/wraith.mjs setup --client auto
  node services/cli/wraith.mjs setup --client claude-desktop --token $WRAITH_PAT
  node services/cli/wraith.mjs status
  node services/cli/wraith.mjs jobs --client opencode
  WRAITH_PAT=wraith_pat_… node services/cli/wraith.mjs jobs
`;
}

async function askVisible(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  try { return (await rl.question(question)).trim(); } finally { rl.close(); }
}

async function askHidden(question) {
  if (!process.stdin.isTTY) throw new Error("A password is required. Set WRAITH_PASSWORD or pass --password.");
  process.stdout.write(question);
  return new Promise((resolve, reject) => {
    const stdin = process.stdin;
    let value = "";
    const cleanup = () => {
      stdin.setRawMode(false);
      stdin.pause();
      stdin.off("data", onData);
    };
    const onData = (chunk) => {
      for (const ch of String(chunk)) {
        if (ch === "\u0003") { cleanup(); process.stdout.write("\n"); reject(new Error("Cancelled.")); return; }
        if (ch === "\r" || ch === "\n") { cleanup(); process.stdout.write("\n"); resolve(value); return; }
        if (ch === "\u007f" || ch === "\b") { value = value.slice(0, -1); continue; }
        value += ch;
      }
    };
    stdin.setRawMode(true);
    stdin.resume();
    stdin.on("data", onData);
  });
}

function cookieFromResponse(response) {
  const raw = typeof response.headers.getSetCookie === "function"
    ? response.headers.getSetCookie()
    : (response.headers.get("set-cookie") ? [response.headers.get("set-cookie")] : []);
  return raw.map((line) => line.split(";", 1)[0]).filter(Boolean).join("; ");
}

async function apiError(response) {
  let detail = "";
  try {
    const body = await response.json();
    detail = body.detail || body.error || "";
  } catch { /* ignore */ }
  return `${response.status}${detail ? `: ${typeof detail === "string" ? detail : JSON.stringify(detail)}` : ""}`;
}

export async function mintToken({ appUrl, username, password, label }) {
  const base = appUrl.replace(/\/$/, "");
  const login = await fetch(`${base}/api/v1/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!login.ok) throw new Error(`Sign-in failed (${await apiError(login)}).`);
  const session = await login.json();
  const cookie = cookieFromResponse(login);
  const created = await fetch(`${base}/api/v1/tokens`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      ...(cookie ? { cookie } : {}),
      "X-CSRF-Token": session.csrf,
    },
    body: JSON.stringify({ label: label || "wraith setup" }),
  });
  if (!created.ok) throw new Error(`Token creation failed (${await apiError(created)}).`);
  const data = await created.json();
  return data.token;
}

function backupPath(filePath) {
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  return `${filePath}.bak-${stamp}`;
}

export function writeConfigFile(filePath, content, { print = false } = {}) {
  if (print) return { written: false, backup: null };
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  let backup = null;
  if (fs.existsSync(filePath)) {
    backup = backupPath(filePath);
    fs.copyFileSync(filePath, backup);
    try { fs.chmodSync(backup, 0o600); } catch { /* best effort */ }
  }
  fs.writeFileSync(filePath, content, { mode: 0o600 });
  try { fs.chmodSync(filePath, 0o600); } catch { /* best effort */ }
  return { written: true, backup };
}

async function setup(args) {
  const env = process.env;
  const appUrl = (args["app-url"] || env.WRAITH_URL || DEFAULT_APP_URL).replace(/\/$/, "");
  const mcpUrl = args["mcp-url"] || deriveMcpUrl(appUrl, env);
  let clientId = args.client || env.WRAITH_CLIENT;
  if (clientId === "auto") {
    clientId = detectClient(env, process.platform);
    if (!clientId) throw new Error("Could not detect an installed MCP client. Pass --client explicitly.");
    console.log(`Detected ${CLIENTS[clientId].label} (${clientId}).`);
  }
  if (!clientId) {
    if (!process.stdin.isTTY) throw new Error(`Pick a client with --client (${CLIENT_ORDER.join(", ")}).`);
    console.log("Choose an MCP client:");
    CLIENT_ORDER.forEach((id, index) => console.log(`  ${index + 1}. ${CLIENTS[id].label} (${id})`));
    const answer = await askVisible("Client number or id: ");
    clientId = /^\d+$/.test(answer) ? CLIENT_ORDER[Number(answer) - 1] : answer;
  }
  const client = CLIENTS[clientId];
  if (!client) throw new Error(`Unknown client "${clientId}". Choose one of: ${CLIENT_ORDER.join(", ")}.`);
  if (client.kind === "command" && args.config) throw new Error(`${client.label} is configured through its CLI command; --config is not supported.`);

  let filePath = null;
  let existing = "";
  if (client.kind === "json" || client.kind === "toml") {
    filePath = args.config ? path.resolve(args.config) : client.configPath(env, process.platform);
    existing = fs.existsSync(filePath) ? fs.readFileSync(filePath, "utf8") : "";
  }
  let token = args.token || env.WRAITH_PAT || "";
  let tokenMinted = false;
  let tokenReused = false;
  if (!token && !args.rotate && client.kind === "json") {
    const existingToken = extractExistingToken(clientId, existing);
    if (existingToken) {
      const check = await checkMcpToken(mcpUrl, existingToken);
      if (check.ok) {
        token = existingToken;
        tokenReused = true;
        console.log(`Reusing existing Wraith token from ${clientId} config (use --rotate to mint a new one).`);
      } else {
        console.log(`Existing Wraith token in ${clientId} config was rejected by ${mcpUrl}; minting a new one.`);
      }
    }
  }
  if (!token) {
    const username = args.username || env.WRAITH_USERNAME || (process.stdin.isTTY ? await askVisible("Wraith username: ") : "");
    if (!username) throw new Error("A username is required (use --username or WRAITH_USERNAME), or pass --token / WRAITH_PAT.");
    const password = args.password || env.WRAITH_PASSWORD || await askHidden("Wraith password: ");
    if (!password) throw new Error("A password is required (use --password or WRAITH_PASSWORD), or pass --token / WRAITH_PAT.");
    token = await mintToken({ appUrl, username, password, label: args["token-label"] || "wraith setup" });
    tokenMinted = true;
  }
  if (!token.startsWith("wraith_pat_")) throw new Error("That does not look like a Wraith personal token (wraith_pat_…).");

  const values = { url: mcpUrl, token };
  let content = "";
  let preview = "";
  if (client.kind === "json") {
    content = applyJsonClient(clientId, existing, values);
    preview = content;
  } else if (client.kind === "toml") {
    content = client.applyToml(existing, values);
    preview = content;
  } else {
    const cmd = client.command(values);
    if (args.print) {
      preview = `${cmd.executable} ${cmd.args.map((a) => (/[\s"]/.test(a) ? JSON.stringify(a) : a)).join(" ")}`;
    } else {
      if (!args.yes && process.stdin.isTTY) {
        const answer = await askVisible(`Run ${cmd.executable} ${cmd.args.slice(0, 4).join(" ")} … ? [Y/n] `);
        if (/^n/i.test(answer)) { console.log("Cancelled. Token was created but not written to any client config."); return; }
      }
      const result = spawnSync(cmd.executable, cmd.args, { stdio: "inherit" });
      if (result.error && result.error.code === "ENOENT") {
        if (!tokenMinted) console.error(`Could not find "${cmd.executable}" on PATH.`);
        throw new Error(`"${cmd.executable}" was not found. Install it or run: wraith setup --client ${clientId} --token <personal-token> --print`);
      }
      if (result.status !== 0) throw new Error(`${cmd.executable} exited with status ${result.status}.`);
      console.log(`Configured ${client.label} for ${mcpUrl}. Restart the client to use Wraith.`);
      if (tokenMinted) console.log("Personal token created and stored by the client; it was not printed here.");
      return;
    }
  }

  if (client.kind !== "command") {
    if (args.print) {
      console.log(preview);
    } else {
      if (!args.yes) {
        if (!process.stdin.isTTY) throw new Error("Refusing to edit client config without --yes in non-interactive mode. Use --print or --yes.");
        console.log(`Plan: configure ${client.label} at ${filePath}\nEndpoint: ${mcpUrl}\n${tokenMinted ? "A new personal token was created and will be stored in the config." : "Using the provided personal token."}`);
        const answer = await askVisible("Apply this configuration? [Y/n] ");
        if (/^n/i.test(answer)) { console.log("Cancelled."); return; }
      }
      const result = writeConfigFile(filePath, content);
      console.log(`Configured ${client.label} at ${filePath}.`);
      if (result.backup) console.log(`Backup: ${result.backup}`);
      console.log("Restart the client to use Wraith.");
      if (tokenMinted) console.log("Personal token created and stored in the config (not printed).");
      if (client.kind === "json") console.log(`Check the stored token with: wraith status --client ${clientId}`);
      if (client.kind === "toml" && (client.tokenMode === "env")) {
        console.log(`\nExport the token in the shell that starts ${client.label}:\n  export ${TOKEN_ENV}=${shellQuote(token)}`);
      }
    }
  } else if (args.print) {
    console.log(preview);
  }
}

const INSTRUCTIONS_START = "<!-- wraith:instructions:start -->";
const INSTRUCTIONS_END = "<!-- wraith:instructions:end -->";
export const WRAITH_INSTRUCTIONS = `## Wraith MCP

Wraith collects public web data anonymously through MCP resources, tools and prompts. Talk about sources, jobs, runs, items, channels, delivery, samples and workflows.

Before building or changing anything, read the MCP resource \`wraith://guide/canonical-flow\` (and \`wraith://capabilities\` when you need schemas, formats, limits or examples).

1. Inspect the workspace with \`wraith_overview\`, then list sources and jobs to avoid duplicates.
2. Inspect a target URL with \`fetch_page\` or \`browser_render\`, then \`analyze_page\`. Validate and probe recipes before creating a source.
3. Confirm the access mode with the operator (Tor, proxy pool or direct) unless they already stated it; pass \`egress_mode\` explicitly and never switch modes silently.
4. Create the source, refresh its sample, and check that the sample count is non-zero and fresh before previewing workflows.
5. Validate and preview workflows before creating or running a job. Workflows are collection-only; there is no AI step.
6. Prefer \`run_job\` with \`wait=true\` (or poll runs) so you report the actual outcome.
7. Create, test or delete channels and rotate secrets only when the operator explicitly asks.
8. After any recipe or workflow edit, re-validate and refresh stale samples before relying on previews.`;

export function upsertInstructions(existing = "", block = WRAITH_INSTRUCTIONS) {
  const wrapped = `${INSTRUCTIONS_START}\n${block.trim()}\n${INSTRUCTIONS_END}`;
  const text = existing || "";
  const start = text.indexOf(INSTRUCTIONS_START);
  const end = text.indexOf(INSTRUCTIONS_END);
  if (start !== -1 && end !== -1 && end > start) {
    return `${text.slice(0, start)}${wrapped}${text.slice(end + INSTRUCTIONS_END.length)}`;
  }
  const trimmed = text.trimEnd();
  return `${trimmed ? `${trimmed}\n\n` : ""}${wrapped}\n`;
}

async function writeInstructions(args) {
  if (args.print) { console.log(WRAITH_INSTRUCTIONS); return; }
  const filePath = path.resolve(args["instructions-path"] || "AGENTS.md");
  const existing = fs.existsSync(filePath) ? fs.readFileSync(filePath, "utf8") : "";
  const content = upsertInstructions(existing);
  if (!args.yes) {
    if (!process.stdin.isTTY) throw new Error("Refusing to write instructions without --yes in non-interactive mode. Use --print or --yes.");
    const answer = await askVisible(`Update Wraith instructions in ${filePath}? [Y/n] `);
    if (/^n/i.test(answer)) { console.log("Cancelled."); return; }
  }
  const result = writeConfigFile(filePath, content);
  console.log(`Wrote Wraith instructions to ${filePath}.`);
  if (result.backup) console.log(`Backup: ${result.backup}`);
}

function shellQuote(value) {
  return `'${String(value).replace(/'/g, `'\\''`)}'`;
}

function modernMeta() {
  return {
    "io.modelcontextprotocol/protocolVersion": MODERN_PROTOCOL,
    "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
    "io.modelcontextprotocol/clientCapabilities": {},
  };
}

function encodeMcpHeaderValue(value) {
  const text = String(value ?? "");
  const safe = /^[\x21-\x7e](?:[\x20-\x7e\t]*[\x21-\x7e])?$/.test(text);
  if (safe && !(text.startsWith("=?base64?") && text.endsWith("?="))) return text;
  return `=?base64?${Buffer.from(text, "utf8").toString("base64")}?=`;
}

function parseMcpResponse(text, contentType) {
  if (!text || !text.trim()) return null;
  if ((contentType || "").includes("text/event-stream")) {
    let last = null;
    for (const block of text.split(/\r?\n\r?\n/)) {
      const data = block.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
      if (!data) continue;
      try {
        const message = JSON.parse(data);
        if (message && (message.result !== undefined || message.error !== undefined)) last = message;
      } catch { /* ignore keepalive or partial event */ }
    }
    if (!last) throw new Error("MCP endpoint returned an unreadable event stream.");
    return last;
  }
  return JSON.parse(text);
}

async function mcpPost(url, token, body, options = {}) {
  const timeoutMs = Math.max(1000, Number(options.timeoutMs || DEFAULT_MCP_TIMEOUT_MS));
  const headers = {
    "content-type": "application/json",
    accept: "application/json, text/event-stream",
    authorization: `Bearer ${token}`,
  };
  if (options.sessionId) headers["mcp-session-id"] = options.sessionId;
  if (options.protocolVersion) headers["MCP-Protocol-Version"] = options.protocolVersion;
  if (options.method) headers["Mcp-Method"] = options.method;
  if (options.toolName) headers["Mcp-Name"] = encodeMcpHeaderValue(options.toolName);
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    const reason = error?.name === "TimeoutError" || error?.name === "AbortError"
      ? `timed out after ${Math.round(timeoutMs / 1000)}s`
      : (error?.cause?.code || error?.message || "network error");
    throw new Error(`Could not reach MCP endpoint ${url} (${reason}). Check --mcp-url and that Wraith is running.`);
  }
  const text = await response.text();
  const contentType = response.headers.get("content-type") || "";
  let message = null;
  if (text && text.trim()) {
    try { message = parseMcpResponse(text, contentType); } catch { message = null; }
  }
  return {
    ok: response.ok,
    status: response.status,
    headers: response.headers,
    message,
    text,
    sessionId: response.headers.get("mcp-session-id") || options.sessionId || "",
  };
}

function mcpResponseError(response, context) {
  const rpc = response.message?.error;
  let detail = rpc?.message || "";
  if (!detail) {
    try {
      const parsed = JSON.parse(response.text || "{}");
      const raw = parsed.detail ?? parsed.error ?? parsed.message ?? "";
      detail = typeof raw === "string" ? raw : JSON.stringify(raw);
    } catch {
      detail = String(response.text || "").trim().slice(0, 200);
    }
  }
  const retryAfter = response.headers?.get?.("retry-after");
  let message;
  if (response.status === 401) {
    message = "MCP endpoint rejected the personal token (HTTP 401). Check it with `wraith status` or create a token with `wraith setup`.";
  } else if (response.status === 403) {
    message = `MCP endpoint refused the request (HTTP 403)${detail ? `: ${detail}` : ""}.`;
  } else if (response.status === 404) {
    message = `MCP endpoint not found at ${context} (HTTP 404)${detail ? `: ${detail}` : ""}. Check --mcp-url.`;
  } else if (response.status === 429) {
    message = `MCP endpoint rate limit reached (HTTP 429)${retryAfter ? `; retry after ${retryAfter}s` : ""}.`;
  } else {
    message = `MCP request failed (HTTP ${response.status})${detail ? `: ${detail}` : ""}.`;
  }
  const error = new Error(message);
  error.status = response.status;
  if (retryAfter) error.retryAfter = retryAfter;
  return error;
}

function modernRpcError(error) {
  const message = error?.message || "MCP protocol error.";
  const result = new Error(message);
  result.rpcCode = error?.code;
  result.data = error?.data;
  return result;
}

function toolResultError(message, payload) {
  const error = new Error(message);
  if (payload && typeof payload === "object") {
    error.errorType = payload.error_type;
    error.hint = payload.hint;
    error.docsResource = payload.docs_resource;
    error.retryable = payload.retryable;
    error.field = payload.field;
    error.expected = payload.expected;
    error.details = payload;
  }
  return error;
}

export function formatErrorDetails(error) {
  const lines = [];
  if (error?.field) lines.push(`field: ${error.field}${Array.isArray(error.expected) && error.expected.length ? ` (expected: ${error.expected.join(", ")})` : ""}`);
  if (error?.hint) lines.push(`hint: ${error.hint}`);
  if (error?.docsResource) lines.push(`docs: ${error.docsResource}`);
  if (error?.retryable === true) lines.push("retryable: yes");
  return lines.join("\n");
}

function extractToolResult(result, name) {
  const content = Array.isArray(result?.content) ? result.content : [];
  const text = content.filter((part) => part.type === "text").map((part) => part.text || "").join("");
  let data;
  if (result && result.structuredContent !== undefined && result.structuredContent !== null) {
    data = result.structuredContent;
    // Older MCP Python SDK releases wrapped Dict[str, Any] outputs under "result".
    if (data && typeof data === "object" && !Array.isArray(data)) {
      const keys = Object.keys(data);
      if (keys.length === 1 && keys[0] === "result") data = data.result;
    }
  } else {
    data = text;
    try { data = JSON.parse(text); } catch { /* keep text */ }
  }
  if (result?.isError) {
    let parsed = data;
    if (typeof data === "string") {
      try { parsed = JSON.parse(data); } catch { /* plain message */ }
    }
    const message = typeof parsed === "object" && parsed?.error ? parsed.error : String(data || text || `MCP tool ${name} failed.`);
    throw toolResultError(message, parsed);
  }
  if (data && typeof data === "object" && data.ok === false) {
    throw toolResultError(data.error || `MCP tool ${name} failed.`, data);
  }
  return data;
}

function toolCallTimeoutMs(name, args = {}) {
  if (name === "run_job" && args.wait) return Math.max(30000, (Number(args.timeout || 120) + 30) * 1000);
  if (name === "wait_for_run") return Math.max(30000, (Number(args.timeout || 120) + 30) * 1000);
  return DEFAULT_MCP_TIMEOUT_MS;
}

async function withLegacySession(mcpUrl, token, timeoutMs, callback) {
  const initialized = await mcpPost(mcpUrl, token, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: { protocolVersion: LEGACY_PROTOCOL, capabilities: {}, clientInfo: CLIENT_INFO },
  }, { timeoutMs });
  if (!initialized.ok) throw mcpResponseError(initialized, mcpUrl);
  if (initialized.message?.error) throw modernRpcError(initialized.message.error);
  const init = initialized.message?.result || {};
  const protocolVersion = init.protocolVersion || LEGACY_PROTOCOL;
  const sessionId = initialized.sessionId;
  if (!sessionId) throw new Error("MCP endpoint did not return an Mcp-Session-Id for the legacy session.");
  try {
    const notification = await mcpPost(mcpUrl, token, { jsonrpc: "2.0", method: "notifications/initialized" }, {
      sessionId,
      protocolVersion,
      timeoutMs,
    });
    if (!notification.ok) throw mcpResponseError(notification, mcpUrl);
    return await callback({ sessionId, protocolVersion, init });
  } finally {
    try {
      await fetch(mcpUrl, {
        method: "DELETE",
        headers: {
          authorization: `Bearer ${token}`,
          "mcp-session-id": sessionId,
          "MCP-Protocol-Version": protocolVersion,
        },
        signal: AbortSignal.timeout(5000),
      });
    } catch { /* session cleanup is best effort */ }
  }
}

async function tryModernToolCall(mcpUrl, token, name, args, timeoutMs) {
  const response = await mcpPost(mcpUrl, token, {
    jsonrpc: "2.0",
    id: 1,
    method: "tools/call",
    params: { name, arguments: args, _meta: modernMeta() },
  }, {
    method: "tools/call",
    toolName: name,
    protocolVersion: MODERN_PROTOCOL,
    timeoutMs,
  });
  if (response.ok) {
    if (!response.message) throw new Error("MCP endpoint returned an empty response.");
    if (response.message.error) throw modernRpcError(response.message.error);
    return { done: true, value: extractToolResult(response.message.result || {}, name) };
  }
  const rpc = response.message?.error;
  if (rpc && MODERN_ERROR_CODES.has(rpc.code)) throw modernRpcError(rpc);
  // A legacy Streamable HTTP server answers modern requests with an ordinary
  // HTTP error (no recognized modern JSON-RPC error): fall back to initialize.
  if ([400, 404, 405].includes(response.status)) return { done: false };
  throw mcpResponseError(response, mcpUrl);
}

async function callLegacyTool(mcpUrl, token, name, args, timeoutMs) {
  return withLegacySession(mcpUrl, token, timeoutMs, async ({ sessionId, protocolVersion }) => {
    const response = await mcpPost(mcpUrl, token, {
      jsonrpc: "2.0",
      id: 2,
      method: "tools/call",
      params: { name, arguments: args },
    }, { sessionId, protocolVersion, timeoutMs });
    if (!response.ok) throw mcpResponseError(response, mcpUrl);
    if (response.message?.error) throw modernRpcError(response.message.error);
    return extractToolResult(response.message?.result || {}, name);
  });
}

async function tryModernMethod(mcpUrl, token, method, params, timeoutMs) {
  const named = method === "resources/read" ? params?.uri : method === "prompts/get" ? params?.name : undefined;
  const response = await mcpPost(mcpUrl, token, {
    jsonrpc: "2.0",
    id: 1,
    method,
    params: { ...(params || {}), _meta: modernMeta() },
  }, {
    method,
    toolName: named,
    protocolVersion: MODERN_PROTOCOL,
    timeoutMs,
  });
  if (response.ok) {
    if (!response.message) throw new Error("MCP endpoint returned an empty response.");
    if (response.message.error) throw modernRpcError(response.message.error);
    return { done: true, value: response.message.result || {} };
  }
  const rpc = response.message?.error;
  if (rpc && MODERN_ERROR_CODES.has(rpc.code)) throw modernRpcError(rpc);
  if ([400, 404, 405].includes(response.status)) return { done: false };
  throw mcpResponseError(response, mcpUrl);
}

async function callLegacyMethod(mcpUrl, token, method, params, timeoutMs) {
  return withLegacySession(mcpUrl, token, timeoutMs, async ({ sessionId, protocolVersion }) => {
    const response = await mcpPost(mcpUrl, token, {
      jsonrpc: "2.0",
      id: 2,
      method,
      params: params || {},
    }, { sessionId, protocolVersion, timeoutMs });
    if (!response.ok) throw mcpResponseError(response, mcpUrl);
    if (response.message?.error) throw modernRpcError(response.message.error);
    return response.message?.result || {};
  });
}

export async function callMcpMethod(mcpUrl, token, method, params = {}, options = {}) {
  const timeoutMs = Number(options.timeoutMs || DEFAULT_MCP_TIMEOUT_MS);
  const modern = await tryModernMethod(mcpUrl, token, method, params, timeoutMs);
  if (modern.done) return modern.value;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      return await callLegacyMethod(mcpUrl, token, method, params, timeoutMs);
    } catch (error) {
      if (attempt === 0 && error.status === 404) continue;
      throw error;
    }
  }
}

function resourceText(result) {
  const contents = Array.isArray(result?.contents) ? result.contents : [];
  return contents.map((item) => item.text || item.blob || "").join("");
}

export async function listMcpResources(mcpUrl, token, options = {}) {
  return callMcpMethod(mcpUrl, token, "resources/list", {}, options);
}

export async function readMcpResource(mcpUrl, token, uri, options = {}) {
  return callMcpMethod(mcpUrl, token, "resources/read", { uri }, options);
}

export async function callMcpTool(mcpUrl, token, name, args = {}, options = {}) {
  const timeoutMs = Number(options.timeoutMs || toolCallTimeoutMs(name, args));
  const modern = await tryModernToolCall(mcpUrl, token, name, args, timeoutMs);
  if (modern.done) return modern.value;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      return await callLegacyTool(mcpUrl, token, name, args, timeoutMs);
    } catch (error) {
      if (attempt === 0 && error.status === 404) continue; // expired legacy session: start a new one
      throw error;
    }
  }
}

export async function probeMcp(mcpUrl, token, options = {}) {
  const timeoutMs = Math.max(2000, Number(options.timeoutMs || 10000));
  const discover = await mcpPost(mcpUrl, token, {
    jsonrpc: "2.0",
    id: 1,
    method: "server/discover",
    params: { _meta: modernMeta() },
  }, { method: "server/discover", protocolVersion: MODERN_PROTOCOL, timeoutMs });
  if (discover.ok) {
    if (!discover.message) throw new Error("MCP endpoint returned an empty discover response.");
    if (discover.message.error) throw modernRpcError(discover.message.error);
    const result = discover.message.result || {};
    const listed = await mcpPost(mcpUrl, token, {
      jsonrpc: "2.0",
      id: 2,
      method: "tools/list",
      params: { _meta: modernMeta() },
    }, { method: "tools/list", protocolVersion: MODERN_PROTOCOL, timeoutMs });
    if (!listed.ok) throw mcpResponseError(listed, mcpUrl);
    if (listed.message?.error) throw modernRpcError(listed.message.error);
    const tools = listed.message?.result?.tools;
    return {
      ok: true,
      mode: "modern",
      protocolVersion: MODERN_PROTOCOL,
      supportedVersions: Array.isArray(result.supportedVersions) ? result.supportedVersions : [],
      serverInfo: result._meta?.["io.modelcontextprotocol/serverInfo"] || result.serverInfo || {},
      tools: Array.isArray(tools) ? tools : [],
      capabilities: result.capabilities || {},
    };
  }
  const rpc = discover.message?.error;
  if (rpc && MODERN_ERROR_CODES.has(rpc.code)) throw modernRpcError(rpc);
  if (![400, 404, 405].includes(discover.status)) throw mcpResponseError(discover, mcpUrl);
  return withLegacySession(mcpUrl, token, timeoutMs, async ({ sessionId, protocolVersion, init }) => {
    const listed = await mcpPost(mcpUrl, token, {
      jsonrpc: "2.0",
      id: 2,
      method: "tools/list",
      params: {},
    }, { sessionId, protocolVersion, timeoutMs });
    if (!listed.ok) throw mcpResponseError(listed, mcpUrl);
    if (listed.message?.error) throw modernRpcError(listed.message.error);
    const tools = listed.message?.result?.tools;
    return {
      ok: true,
      mode: "legacy",
      protocolVersion,
      supportedVersions: [],
      serverInfo: init.serverInfo || {},
      tools: Array.isArray(tools) ? tools : [],
      capabilities: init.capabilities || {},
    };
  });
}

async function checkMcpToken(mcpUrl, token) {
  try {
    const probe = await probeMcp(mcpUrl, token, { timeoutMs: 8000 });
    return { ok: true, status: 200, ...probe };
  } catch (error) {
    return { ok: false, status: error.status, error: error.message };
  }
}

function tokenFromClientConfig(args, env = process.env) {
  if (!args.client) return "";
  let clientId = args.client;
  if (clientId === "auto") {
    clientId = detectClient(env, process.platform);
    if (!clientId) return "";
  }
  const client = CLIENTS[clientId];
  if (!client || client.kind !== "json") return "";
  const filePath = args.config ? path.resolve(args.config) : client.configPath(env, process.platform);
  if (!fs.existsSync(filePath)) return "";
  try {
    return extractExistingToken(clientId, fs.readFileSync(filePath, "utf8"));
  } catch {
    return "";
  }
}

function resolveToken(args, env, { autoDetect = false } = {}) {
  let token = args.token || env[TOKEN_ENV] || "";
  if (token) return token;
  const clientArg = args.client || env.WRAITH_CLIENT || (autoDetect ? "auto" : "");
  if (!clientArg) return "";
  token = tokenFromClientConfig({ client: clientArg, config: args.config }, env);
  return token || "";
}

async function status(args) {
  const env = process.env;
  const appUrl = (args["app-url"] || env.WRAITH_URL || DEFAULT_APP_URL).replace(/\/$/, "");
  const mcpUrl = args["mcp-url"] || deriveMcpUrl(appUrl, env);
  const healthUrl = mcpUrl.replace(/\/mcp\/?$/, "/healthz");
  const report = { ok: true, app: null, mcp: null, token: null, protocol: null, versions: { cli: VERSION, server: null }, compatibility: null, capabilities: null };
  const results = [];
  for (const [name, url] of [["app", `${appUrl}/api/v1/health`], ["mcp", healthUrl]]) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(5000) });
      let body = null;
      try { body = await response.json(); } catch { /* ignore */ }
      const item = { name, url, ok: response.ok, status: response.status, details: body };
      results.push(item);
      report[name] = item;
    } catch (error) {
      const item = { name, url, ok: false, error: error.message };
      results.push(item);
      report[name] = item;
    }
  }
  const lines = results.map((result) => {
    if (result.ok) return `[ok] ${result.name}: ${result.url}${result.details?.auth ? ` (auth: ${result.details.auth})` : ""}`;
    return `[fail] ${result.name}: ${result.url} ${result.error || `HTTP ${result.status}`}`;
  });
  let token = resolveToken(args, env, { autoDetect: !args.client });
  if (!token && args.client) lines.push(`[info] token: no stored token found in ${args.client} config`);
  if (token) {
    try {
      const probe = await probeMcp(mcpUrl, token, { timeoutMs: 8000 });
      report.token = { ok: true, status: 200 };
      report.protocol = {
        ok: true,
        mode: probe.mode,
        protocolVersion: probe.protocolVersion,
        serverInfo: probe.serverInfo,
        toolCount: probe.tools.length,
      };
      report.versions.server = probe.serverInfo?.version || null;
      const missingTools = CORE_TOOLS.filter((name) => !probe.tools.some((tool) => tool.name === name));
      report.compatibility = { ok: missingTools.length === 0, missingTools, cliVersion: VERSION, serverVersion: report.versions.server };
      lines.push(`[ok] token: accepted by ${mcpUrl}`);
      const server = probe.serverInfo?.name ? ` · ${probe.serverInfo.name}${probe.serverInfo.version ? ` ${probe.serverInfo.version}` : ""}` : "";
      lines.push(`[ok] mcp protocol: ${probe.protocolVersion} (${probe.mode}, ${probe.tools.length} tools${server})`);
      lines.push(`[info] versions: cli ${VERSION} · server ${report.versions.server || "unknown"}`);
      if (missingTools.length) lines.push(`[warn] compatibility: server is missing expected tools: ${missingTools.join(", ")}`);
      else lines.push("[ok] compatibility: all expected tools are present");
      try {
        const caps = await callMcpTool(mcpUrl, token, "wraith_capabilities", {}, { timeoutMs: 8000 });
        report.capabilities = {
          ok: true,
          version: caps?.capability_version || null,
          extractors: Object.keys(caps?.extractors || {}),
          transforms: Object.keys(caps?.transforms || {}),
          workflow_step_types: caps?.workflow_step_types || [],
          formats: caps?.formats?.archives ? Object.keys(caps.formats) : [],
        };
        lines.push(`[ok] capabilities: ${report.capabilities.version || "unknown"} (${report.capabilities.extractors.length} extractors, ${report.capabilities.transforms.length} transforms, ${report.capabilities.workflow_step_types.length} workflow steps)`);
      } catch (error) {
        report.capabilities = { ok: false, error: error.message };
        lines.push(`[info] capabilities: unavailable (${error.message})`);
      }
    } catch (error) {
      report.token = { ok: false, error: error.message, status: error.status };
      lines.push(`[fail] token: rejected by ${mcpUrl} ${error.message || ""}`.trim());
      process.exitCode = 1;
    }
  } else if (args.doctor) {
    lines.push("[info] token: pass --token, --client or set WRAITH_PAT to validate an MCP token");
  }
  if (results.some((result) => !result.ok)) process.exitCode = 1;
  report.ok = !results.some((result) => !result.ok) && (!report.token || report.token.ok);
  if (args.json) printJson(report);
  else for (const line of lines) console.log(line);
}

function operationalContext(args) {
  const env = process.env;
  const appUrl = (args["app-url"] || env.WRAITH_URL || DEFAULT_APP_URL).replace(/\/$/, "");
  const mcpUrl = args["mcp-url"] || deriveMcpUrl(appUrl, env);
  const token = resolveToken(args, env, { autoDetect: !args.client });
  if (!token) {
    if (args.client) throw new Error(`No stored personal token found in ${args.client} config (or pass --token / ${TOKEN_ENV}).`);
    throw new Error(`A personal token is required (use --token, ${TOKEN_ENV}, or --client <id|auto> to read one from a client config).`);
  }
  return { mcpUrl, token };
}

function printJson(value) {
  console.log(JSON.stringify(value, null, 2));
}

async function operational(command, args) {
  const { mcpUrl, token } = operationalContext(args);
  const call = (name, payload, options = {}) => callMcpTool(mcpUrl, token, name, payload, options);
  if (command === "sources") {
    const data = await call("list_sources", {});
    if (args.json) return printJson(data);
    const sources = data?.sources || [];
    if (!sources.length) { console.log("No sources yet."); return; }
    for (const source of sources) {
      console.log(`${String(source.id).padStart(4)}  ${source.name}  [${source.engine}/${source.egress_mode || "tor"}]  ${source.enabled ? "enabled" : "paused"}`);
    }
    return;
  }
  if (command === "jobs") {
    const data = await call("list_jobs", {});
    if (args.json) return printJson(data);
    const jobs = data?.jobs || [];
    if (!jobs.length) { console.log("No jobs yet."); return; }
    for (const job of jobs) {
      const latest = job.latest_run ? `run #${job.latest_run.id} ${job.latest_run.status}` : "no runs";
      console.log(`${String(job.id).padStart(4)}  ${job.name}  (${latest})  ${job.enabled ? "enabled" : "paused"}`);
    }
    return;
  }
  const jobId = Number(args._[1]);
  if (!Number.isInteger(jobId) || jobId <= 0) throw new Error(`${command} needs a numeric job id.`);
  if (command === "run") {
    const wait = Boolean(args.wait);
    const timeout = Number(args.timeout || 120);
    const data = await call("run_job", { job_id: jobId, wait, timeout }, { timeoutMs: (timeout + 30) * 1000 });
    if (args.json) return printJson(data);
    if (data?.timed_out) {
      const suffix = data.run ? ` Run #${data.run.id} is still ${data.run.status}.` : "";
      process.exitCode = 1;
      console.error(`Timed out waiting for run.${suffix}`);
      return;
    }
    if (data?.run) console.log(`Run #${data.run.id}: ${data.run.status} (${data.run.items_found} found, ${data.run.items_selected} selected)`);
    else console.log("Run queued.");
    return;
  }
  if (command === "results") {
    const data = await call("list_job_results", { job_id: jobId, limit: Number(args.limit || 50) });
    if (args.json) return printJson(data);
    console.log(`Job ${jobId}${data?.run_id ? ` · run #${data.run_id}` : ""}: ${data?.count ?? 0} selected items`);
    for (const item of data?.items || []) {
      const fields = item.fields && Object.keys(item.fields).length ? ` ${JSON.stringify(item.fields)}` : "";
      console.log(`- ${item.title || item.url}${item.url ? `\n  ${item.url}` : ""}${fields}`);
    }
    return;
  }
  if (command === "export") {
    const format = String(args.format || "csv").toLowerCase();
    const data = await call("export_job_results", { job_id: jobId, format });
    if (args.json) return printJson(data);
    const content = String(data?.content || "");
    if (args.output) {
      fs.writeFileSync(path.resolve(args.output), content, { mode: 0o600 });
      console.log(`Wrote ${format.toUpperCase()} export for job ${jobId} to ${path.resolve(args.output)}.`);
    } else {
      process.stdout.write(content.endsWith("\n") ? content : `${content}\n`);
    }
    return;
  }
}

function resolveGuideUri(topic) {
  const value = String(topic || "").trim();
  if (!value) return "";
  if (value.startsWith("wraith://")) return value;
  if (value === "capabilities") return "wraith://capabilities";
  if (value.startsWith("examples/")) return `wraith://${value}`;
  if (value.startsWith("example-")) return `wraith://examples/${value.slice(8)}`;
  return `wraith://guide/${value}`;
}

function printSuggestions(data) {
  for (const item of data?.suggestions || []) {
    const severity = item.severity || "info";
    const field = item.field ? ` (${item.field})` : "";
    console.log(`  [${severity}] ${item.code}${field}: ${item.message}`);
    if (item.docs_resource) console.log(`    docs: ${item.docs_resource}`);
    if (item.example !== undefined) console.log(`    example: ${JSON.stringify(item.example)}`);
  }
}

function printValidation(kind, data) {
  const errors = Array.isArray(data?.errors) ? data.errors : [];
  const warnings = Array.isArray(data?.warnings) ? data.warnings : [];
  if (errors.length) {
    console.log(`${kind} has ${errors.length} error(s):`);
    for (const error of errors) console.log(`  - ${error}`);
  } else {
    console.log(`${kind} is valid.`);
  }
  if (warnings.length) {
    console.log(`Warnings (${warnings.length}):`);
    for (const warning of warnings) console.log(`  - ${warning}`);
  }
  const suggestions = Array.isArray(data?.suggestions) ? data.suggestions : [];
  if (suggestions.length) {
    console.log(`Suggestions (${suggestions.length}):`);
    printSuggestions(data);
  }
  if (data?.docs_resource) console.log(`Docs: ${data.docs_resource}`);
}

function readTextInput(args, index) {
  if (args.recipe !== undefined) return String(args.recipe);
  if (args.workflow !== undefined) return String(args.workflow);
  if (args.file) return fs.readFileSync(path.resolve(args.file === "-" ? 0 : args.file), "utf8");
  const target = args._[index];
  if (target && target !== "-") return fs.readFileSync(path.resolve(target), "utf8");
  return fs.readFileSync(0, "utf8");
}

function parseSourceIds(raw) {
  const ids = String(raw || "").split(",").map((part) => Number(part.trim())).filter((id) => Number.isInteger(id) && id > 0);
  if (!ids.length) throw new Error("Pass --source-ids with one or more numeric source IDs (for example --source-ids 1,2).");
  return ids;
}

async function guideCommand(args) {
  const { mcpUrl, token } = operationalContext(args);
  const topic = args._[1] || "";
  if (!topic) {
    const listed = await listMcpResources(mcpUrl, token, { timeoutMs: 15000 });
    if (args.json) return printJson(listed);
    const resources = listed?.resources || [];
    console.log("Wraith guidance resources:");
    for (const item of resources) console.log(`  ${item.uri}${item.title ? ` — ${item.title}` : ""}`);
    console.log("\nRead one with: wraith guide <topic> (for example: wraith guide canonical-flow)");
    return;
  }
  const uri = resolveGuideUri(topic);
  const result = await readMcpResource(mcpUrl, token, uri, { timeoutMs: 15000 });
  if (args.json) return printJson(result);
  process.stdout.write(resourceText(result));
  if (!resourceText(result).endsWith("\n")) process.stdout.write("\n");
}

async function capabilitiesCommand(args) {
  const { mcpUrl, token } = operationalContext(args);
  const data = await callMcpTool(mcpUrl, token, "wraith_capabilities", {}, { timeoutMs: 15000 });
  if (args.json) return printJson(data);
  console.log(`Capability version: ${data?.capability_version || "unknown"}`);
  console.log("\nExtractors:");
  for (const [name, meta] of Object.entries(data?.extractors || {})) console.log(`  ${name}: ${meta.description || meta.label || ""}`);
  console.log("\nTransforms:");
  for (const [name, meta] of Object.entries(data?.transforms || {})) {
    console.log(`  ${name}${meta.options ? " (options)" : ""}: ${meta.description || ""}`);
  }
  if (data?.transforms?.extract_lines?.option_schema) {
    console.log("  extract_lines options:");
    for (const [name, meta] of Object.entries(data.transforms.extract_lines.option_schema)) {
      console.log(`    ${name}: ${meta.type || "string"}${meta.required ? " (required)" : ""} — ${meta.description || ""}`);
    }
  }
  console.log(`\nWorkflow step types: ${(data?.workflow_step_types || []).join(", ")}`);
  console.log(`File formats: archives=${(data?.formats?.archives || []).join(", ")}; documents=${(data?.formats?.documents || []).join(", ")}`);
  console.log("\nEgress modes:");
  for (const [name, description] of Object.entries(data?.egress?.modes || {})) console.log(`  ${name}: ${description}`);
  console.log(`\nResources: ${Object.keys(data?.resources || {}).join(", ")}`);
  console.log(`Examples: ${Object.keys(data?.examples || {}).join(", ")}`);
}

async function recipeWorkflowCommand(command, args) {
  const sub = args._[1] || "";
  const { mcpUrl, token } = operationalContext(args);
  const call = (name, payload) => callMcpTool(mcpUrl, token, name, payload);
  if (command === "recipe" && sub === "validate") {
    const recipe = readTextInput(args, 2);
    const data = await call("validate_recipe", { recipe });
    if (args.json) return printJson(data);
    printValidation("Recipe", data);
    if (data?.ok === false || (data?.errors || []).length) process.exitCode = 1;
    return;
  }
  if (command === "recipe" && sub === "probe") {
    if (!args.url) throw new Error("recipe probe needs --url <url>.");
    const recipe = readTextInput(args, 2);
    const engine = String(args.engine || "http");
    const egressMode = String(args["egress-mode"] || args.egress || "tor");
    const data = await call("probe_recipe", { url: args.url, recipe, engine, egress_mode: egressMode });
    if (args.json) return printJson(data);
    console.log(`Probe: ${data?.count ?? 0} item(s), route: ${Array.isArray(data?.route) ? data.route.join(" -> ") : (data?.route || "n/a")}`);
    for (const warning of data?.warnings || []) console.log(`  warning: ${warning}`);
    for (const item of (data?.sample_items || data?.items || data?.samples || []).slice(0, 5)) {
      console.log(`  - ${item.title || item.url || JSON.stringify(item)}`);
    }
    return;
  }
  if (command === "workflow" && sub === "validate") {
    const workflow = readTextInput(args, 2);
    const data = await call("validate_workflow", { workflow });
    if (args.json) return printJson(data);
    printValidation("Workflow", data);
    if (data?.ok === false || (data?.errors || []).length) process.exitCode = 1;
    return;
  }
  if (command === "workflow" && sub === "preview") {
    const workflow = readTextInput(args, 2);
    const sourceIds = parseSourceIds(args["source-ids"]);
    let inputs = {};
    if (args.inputs) {
      try { inputs = JSON.parse(args.inputs); } catch { throw new Error("--inputs must be valid JSON."); }
    }
    const sampleLimit = Number(args["sample-limit"] || 100);
    const data = await call("preview_workflow", { workflow, source_ids: sourceIds, inputs, sample_limit: sampleLimit });
    if (args.json) return printJson(data);
    const counts = data?.counts || data?.steps || data?.preview || [];
    if (Array.isArray(counts)) {
      for (const step of counts) {
        const id = step.id || step.step || "step";
        const input = step.in ?? step.input ?? step.before ?? "?";
        const output = step.out ?? step.output ?? step.after ?? "?";
        console.log(`  ${id}: ${input} -> ${output}`);
      }
    }
    console.log(`Preview: ${data?.count ?? data?.final_count ?? data?.items_out ?? "?"} item(s) after workflow.`);
    for (const warning of data?.warnings || []) console.log(`  warning: ${warning}`);
    if ((data?.sample_stale_sources || []).length) {
      console.log(`  stale samples: ${data.sample_stale_sources.join(", ")} — run refresh_sample before creating a job.`);
    }
    if (data?.docs_resource) console.log(`Docs: ${data.docs_resource}`);
    return;
  }
  throw new Error(`Unknown ${command} subcommand "${sub}". Use validate or ${command === "recipe" ? "probe" : "preview"}.`);
}

async function uninstall(args) {
  const env = process.env;
  let clientId = args.client || env.WRAITH_CLIENT || "auto";
  if (clientId === "auto") {
    clientId = detectClient(env, process.platform);
    if (!clientId) throw new Error("Could not detect an installed MCP client. Pass --client explicitly.");
  }
  const client = CLIENTS[clientId];
  if (!client) throw new Error(`Unknown client "${clientId}". Choose one of: ${CLIENT_ORDER.join(", ")}.`);
  if (client.kind === "command") {
    const cmd = client.removeCommand();
    if (args.print) { console.log(`${cmd.executable} ${cmd.args.join(" ")}`); return; }
    if (!args.yes) {
      if (!process.stdin.isTTY) throw new Error("Refusing to run a client command without --yes in non-interactive mode.");
      const answer = await askVisible(`Run ${cmd.executable} ${cmd.args.join(" ")} ? [Y/n] `);
      if (/^n/i.test(answer)) { console.log("Cancelled."); return; }
    }
    const result = spawnSync(cmd.executable, cmd.args, { stdio: "inherit" });
    if (result.error) throw new Error(`"${cmd.executable}" was not found.`);
    if (result.status !== 0) throw new Error(`${cmd.executable} exited with status ${result.status}.`);
    console.log(`Removed Wraith from ${client.label}.`);
    return;
  }
  const filePath = args.config ? path.resolve(args.config) : client.configPath(env, process.platform);
  if (!fs.existsSync(filePath)) throw new Error(`No ${client.label} config found at ${filePath}.`);
  const existing = fs.readFileSync(filePath, "utf8");
  let content;
  if (client.kind === "json") {
    content = removeJsonClient(clientId, existing);
  } else {
    content = client.removeToml(existing);
  }
  if (args.print) { console.log(content); return; }
  if (!args.yes) {
    if (!process.stdin.isTTY) throw new Error("Refusing to edit client config without --yes in non-interactive mode. Use --print or --yes.");
    const answer = await askVisible(`Remove the Wraith MCP entry from ${filePath}? [Y/n] `);
    if (/^n/i.test(answer)) { console.log("Cancelled."); return; }
  }
  const result = writeConfigFile(filePath, content);
  console.log(`Removed Wraith from ${client.label} at ${filePath}.`);
  if (result.backup) console.log(`Backup: ${result.backup}`);
}

export async function main(argv) {
  const args = parseArgs(argv);
  const command = args._[0] || "";
  if (args.version) { console.log(VERSION); return; }
  if (args.help || !command || command === "help") { console.log(helpText()); return; }
  if (command === "setup") {
    await setup(args);
    if (args["write-instructions"]) return writeInstructions(args);
    return;
  }
  if (command === "status" || command === "doctor") return status(args);
  if (command === "uninstall") return uninstall(args);
  if (command === "guide") return guideCommand(args);
  if (command === "capabilities") return capabilitiesCommand(args);
  if (command === "recipe" || command === "workflow") return recipeWorkflowCommand(command, args);
  if (["sources", "jobs", "run", "results", "export"].includes(command)) return operational(command, args);
  throw new Error(`Unknown command "${command}". Run wraith --help.`);
}
