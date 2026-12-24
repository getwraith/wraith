#!/usr/bin/env node
/** Fail the release if the npm tarball would contain unexpected files or secrets. */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const PACKAGE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const ALLOWED_FILES = ["README.md", "bin/wraith.mjs", "package.json", "wraith.mjs"];

const SECRET_PATTERNS = [
  { label: "personal access token", pattern: /wraith_pat_[A-Za-z0-9_-]{16,}/g },
  { label: "GitHub token", pattern: /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b/g },
  { label: "npm token", pattern: /\bnpm_[A-Za-z0-9]{20,}\b/g },
  { label: "private key", pattern: /-----BEGIN [A-Z ]*PRIVATE KEY-----/g },
  { label: "absolute home path", pattern: /\/(?:Users|home)\/[A-Za-z0-9._-]+\//g },
  {
    label: "secret environment value",
    pattern: /\b(?:ADMIN_PASSWORD|WRAITH_INTERNAL_TOKEN|SESSION_SECRET|TOR_CONTROL_PASSWORD|NPM_TOKEN)\s*=\s*(?!\.\.\.|…|<|\$|your-|change-me)[^\s`"']{4,}/g,
  },
];

export function scanPackageText(text, filename) {
  const findings = [];
  for (const { label, pattern } of SECRET_PATTERNS) {
    for (const match of text.matchAll(pattern)) {
      findings.push(`${label} in ${filename}`);
      void match;
      break;
    }
  }
  if (findings.length) {
    throw new Error(`sensitive content detected: ${findings.join("; ")}`);
  }
  return true;
}

export function parsePackOutput(output) {
  const text = String(output || "");
  const start = text.search(/[\[{]/);
  const end = Math.max(text.lastIndexOf("]"), text.lastIndexOf("}"));
  if (start === -1 || end < start) throw new Error("npm pack returned no JSON output");
  const parsed = JSON.parse(text.slice(start, end + 1));
  if (Array.isArray(parsed)) return parsed[0] || {};
  if (parsed && typeof parsed === "object") {
    if (Array.isArray(parsed.files)) return parsed;
    const entry = Object.values(parsed).find((value) => value && typeof value === "object" && Array.isArray(value.files));
    if (entry) return entry;
  }
  throw new Error("npm pack JSON output has an unknown shape");
}

export function auditPackage({ packageDir = PACKAGE_DIR } = {}) {
  const pack = spawnSync("npm", ["pack", "--dry-run", "--json", "--ignore-scripts"], {
    cwd: packageDir,
    encoding: "utf8",
  });
  if (pack.error) throw new Error(`could not run npm pack: ${pack.error.message}`);
  if (pack.status !== 0) throw new Error(`npm pack failed: ${(pack.stderr || "").trim()}`);
  const info = parsePackOutput(pack.stdout);
  const entries = info.files || [];
  const files = entries.map((entry) => entry.path).sort();
  const unexpected = files.filter((file) => !ALLOWED_FILES.includes(file));
  const missing = ALLOWED_FILES.filter((file) => !files.includes(file));
  if (unexpected.length || missing.length) {
    throw new Error(
      `unexpected package contents (unexpected: ${unexpected.join(", ") || "none"}; missing: ${missing.join(", ") || "none"})`
    );
  }
  for (const entry of entries) {
    const fullPath = path.join(packageDir, entry.path);
    const stat = fs.lstatSync(fullPath);
    if (stat.isSymbolicLink()) {
      throw new Error(`symbolic link is not allowed in npm package: ${entry.path}`);
    }
    scanPackageText(fs.readFileSync(fullPath, "utf8"), entry.path);
  }
  return {
    name: info.name,
    version: info.version,
    filename: info.filename,
    files,
  };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  try {
    const result = auditPackage();
    console.log(
      `Package safety check passed: ${result.name}@${result.version} (${result.files.join(", ")})`
    );
  } catch (error) {
    console.error(`Package safety check failed: ${error.message}`);
    process.exitCode = 1;
  }
}
