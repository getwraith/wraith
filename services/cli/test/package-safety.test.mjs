import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { ALLOWED_FILES, auditPackage, parsePackOutput, scanPackageText } from "../scripts/verify-package.mjs";

test("published CLI package contains only expected files and no sensitive data", () => {
  const result = auditPackage();
  assert.equal(result.name, "@getwraith/cli");
  const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
  assert.equal(result.version, pkg.version);
  assert.equal(result.filename, `getwraith-cli-${pkg.version}.tgz`);
  assert.deepEqual(result.files, ALLOWED_FILES);
});

test("package scanner rejects real-looking token patterns but allows placeholders", () => {
  assert.throws(
    () => scanPackageText(`const token = "wraith_pat_${"a".repeat(32)}";`, "test.js"),
    /personal access token/
  );
  assert.throws(
    () => scanPackageText("ADMIN_PASSWORD=hunter2-long-secret", "README.md"),
    /secret environment value/
  );
  assert.doesNotThrow(() => scanPackageText("Use `wraith_pat_…` as a placeholder.", "README.md"));
});


test("npm pack JSON parser supports npm 10 arrays and npm 12 keyed objects", () => {
  const entry = {
    name: "@getwraith/cli",
    version: "0.0.1",
    filename: "getwraith-cli-0.0.1.tgz",
    files: ALLOWED_FILES.map((file) => ({ path: file })),
  };
  assert.deepEqual(parsePackOutput(JSON.stringify([entry])).files.map((file) => file.path), ALLOWED_FILES);
  const npm12 = `npm warn Unknown user config "only-built-dependencies".\n${JSON.stringify({ "@getwraith/cli": entry })}`;
  assert.deepEqual(parsePackOutput(npm12).files.map((file) => file.path), ALLOWED_FILES);
});
