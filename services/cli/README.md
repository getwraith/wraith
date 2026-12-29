# @getwraith/cli

Zero-dependency Node 20+ companion CLI for Wraith. It signs in with a local
Wraith account, mints a personal MCP token, merges the Wraith server entry into
a client config (backup + `0600` mode), or prints the config. JSON/JSONC
configs are patched in place so comments and unrelated settings survive.

```bash
npm install -g @getwraith/cli
wraith setup --client auto
wraith setup --client opencode
wraith setup --client claude-desktop
wraith status --client opencode
wraith doctor --client opencode
```

Supported clients: `opencode`, `claude-code`, `claude-desktop`, `codex`,
`cursor`, `vscode`, `windsurf`, `gemini`, `mistral`, plus `auto` detection.

Setup options: `--token`/`WRAITH_PAT` (skip login; good for SSO-only users),
`--rotate` (mint a new token even if the client config already has one),
`--client`, `--mcp-url`, `--app-url`, `--config`, `--print`, `--yes`,
`--write-instructions` (write/update a marked Wraith section in `AGENTS.md`)
and `--instructions-path` (override the instructions file path).
The CLI defaults to `http://localhost:8080` (the all-in-one image); pass
`--app-url http://localhost:3000 --mcp-url http://localhost:8765/mcp` for the
composable stack. Re-running setup for JSON/JSONC clients checks the token
already in the client config against the target MCP endpoint and reuses it only
if accepted; otherwise a fresh token is minted. Codex/Mistral configs reference
`WRAITH_PAT` and the CLI prints the export line; pass `--token`/`WRAITH_PAT` to
reuse an existing token with those TOML clients.

```bash
wraith uninstall --client auto --yes
wraith sources
wraith jobs
wraith run 15 --wait
wraith results 15 --limit 20
WRAITH_PAT=wraith_pat_… wraith export 15 --format csv --output results.csv
wraith guide canonical-flow
wraith capabilities
wraith recipe validate recipe.yml
wraith recipe probe --url https://example.com --engine http recipe.yml
wraith workflow validate workflow.yml
wraith workflow preview --source-ids 1,2 --inputs '{"max_items":20}' workflow.yml
```

`wraith doctor` / `wraith status` validates the app, MCP health, the personal
token, the negotiated MCP protocol version, CLI/server versions, expected tool
compatibility and the capability schema version/counts; add `--json` for
machine-readable output. Pass `--token`/`WRAITH_PAT` or
`--client <id|auto> [--config <path>]` to read the saved token from a client
config. Operational commands resolve a token from `--token`, `WRAITH_PAT`, an
explicit `--client`, or an automatically detected client config, so
`wraith setup --client opencode` can be followed by `wraith sources` without
copying the token. Set `--app-url`/`WRAITH_URL` and
`--mcp-url`/`WRAITH_MCP_URL` when not using local defaults.

The CLI speaks the MCP modern stateless protocol (`2026-07-28`, with
`MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers plus per-request
`_meta`) first and falls back to a legacy `initialize` session when needed;
legacy sessions are terminated with `DELETE` after the command. It reads
`structuredContent` when present and falls back to JSON text content. Tool
errors include structured explanations (`field`, `expected`, `hint`,
`docs_resource`) on stderr. `wraith guide` reads MCP guidance resources,
`wraith capabilities` prints supported extractors/transforms/formats/limits, and
`wraith recipe` / `wraith workflow` validate, probe and preview with lint
suggestions and stale-sample hints. `wraith setup --write-instructions` exports
the canonical agent guidance into `AGENTS.md`.

Release: use Conventional Commits (`feat(cli):`, `fix(cli):`, `BREAKING
CHANGE:`). The `Automatic Versioning` workflow creates the `cli-vX.Y.Z` tag and
dispatches the CLI release workflow, which aligns `package.json` to the tag,
runs tests with `node --test test/*.test.mjs`, verifies the tarball with
`npm run check-package`, publishes or stages the package, and creates the
GitHub Release. The published package is limited to `package.json`, `README.md`,
`bin/wraith.mjs` and `wraith.mjs`; the check and `prepublishOnly` gate reject
unexpected files and secret-like values such as tokens, private keys or
credential environment assignments. The `Wraith CLI release` workflow verifies
the tag, publishes `@getwraith/cli` to npm with provenance using the
`NPM_TOKEN` repository secret (falling back to `npm stage publish` if the token
is staging-only), and creates a separate GitHub Release titled
`Wraith CLI vX.Y.Z` with the standalone `getwraith-cli-X.Y.Z.tgz` package
attached. For a staged publish, approve the version in npm to make it public.
Wraith app releases use `app-vX.Y.Z` tags and are separate.
