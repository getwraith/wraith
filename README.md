<div align="center">
  <img src="services/web/public/brand/logo-wraith.png" alt="Wraith logo" width="128" height="128">

  <h1>Wraith</h1>

  <p><strong>Self-hosted, MCP-first web collection without a trace.</strong></p>

  <p>
    <a href="https://getwraith.github.io/wraith-website/"><img src="https://img.shields.io/badge/Website-getwraith.github.io-3ed9c6?labelColor=0a1114" alt="Wraith website"></a>
    <a href="https://getwraith.github.io/wraith-website/docs/"><img src="https://img.shields.io/badge/Docs-getwraith.github.io-3ed9c6?labelColor=0a1114" alt="Wraith docs"></a>
    <a href="https://github.com/getwraith/wraith/actions/workflows/ci.yml"><img src="https://github.com/getwraith/wraith/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
    <a href="https://github.com/getwraith/wraith/releases"><img src="https://github.com/getwraith/wraith/actions/workflows/app-release.yml/badge.svg" alt="App release"></a>
    <a href="https://www.npmjs.com/package/@getwraith/cli"><img src="https://img.shields.io/npm/v/@getwraith/cli?label=cli" alt="@getwraith/cli"></a>
    <a href="LICENSE"><img src="https://img.shields.io/github/license/getwraith/wraith" alt="MIT License"></a>
  </p>
</div>

Wraith gives your own MCP agent a private place to collect public web data. Point
Claude Code, OpenCode, Codex or another MCP client at a page: your agent explores
the site once and writes a repeatable scraper, then Wraith runs that scraper as
plain code over Tor, a vetted proxy pool or an explicit direct connection, on a
schedule and with signed delivery.

Everything runs on your laptop or server, with your data and credentials under
your control. Wraith is self-hosted, MIT licensed and free forever.

Wraith only collects. It does not run AI enrichment or analysis inside
workflows, and it only delivers to HTTP(S) channels (signed webhooks, Slack and
Discord). Summaries, classification and other enrichment belong in your own tools
after you receive or export the data.

Teams can create multiple workspaces on one instance, each with isolated
sources, jobs, runs, items, channels, delivery logs, invites, tokens and audit
events, and per-workspace roles.

## Demo

<p align="center">
  <img src="services/web/brand/readme-opencode-demo.gif" alt="OpenCode in a single session tab using Wraith MCP to run the Turtles job and list all 14 turtle families" width="840">
</p>

<p align="center"><sub>Real OpenCode session (one tab, one Wraith MCP server) running the Turtles job and reading its results. <a href="services/web/brand/readme-opencode-demo.webm">WebM</a> · <a href="https://getwraith.github.io/wraith-website/">More on the Wraith website</a></sub></p>

### Screenshots

<table>
  <tr>
    <td width="50%"><img src="services/web/brand/readme-wraith-overview.webp" alt="Wraith overview with collection posture, egress summary, agent connection and delivery status"></td>
    <td width="50%"><img src="services/web/brand/readme-wraith-connect.webp" alt="Wraith Connect page showing the MCP endpoint and client snippets"></td>
  </tr>
  <tr>
    <td width="50%"><img src="services/web/brand/readme-turtle-source.webp" alt="Wraith source page with the Turtles iframe recipe and sample preview"></td>
    <td width="50%"><img src="services/web/brand/readme-turtle-job.webp" alt="Wraith job page with the Turtles workflow, timeline and delivery channels"></td>
  </tr>
  <tr>
    <td width="50%"><img src="services/web/brand/readme-turtle-results.webp" alt="Wraith results table with the 14 persisted turtle families"></td>
    <td width="50%"><img src="services/web/brand/readme-wraith-delivery.webp" alt="Wraith delivery page with channel health, signed webhook settings and delivery log"></td>
  </tr>
</table>

### Example source and workflow

The demo scrapes the public Scrape This Site turtle iframe using this recipe, then
shapes and caps the results in a workflow. The public demo uses direct egress;
Tor remains the default and fails closed for real sources.

```yaml
steps:
  - goto: "?frame=i"
  - wait_for: body
extract:
  item: div.turtle-family-card
  fields:
    title: { from: [h3.family-name], transforms: [collapse_whitespace] }
    url: { from: [a.btn], attribute: href, transforms: [absolute_url] }
    content: { from: [h3.family-name], transforms: [collapse_whitespace] }
    image: { from: [img.turtle-image], attribute: src, transforms: [absolute_url] }
  follow: true
  article_fields:
    content: { from: [p.lead], transforms: [strip_html, collapse_whitespace] }
    common_name: { from: [strong.common-name], transforms: [collapse_whitespace] }
  max_items: 20
```

```yaml
version: 1
inputs:
  max_items: 20
steps:
  - id: keep
    type: filter
    when: "{{ item.title | length > 0 and item.content | length > 0 }}"
  - id: shape
    type: set
    fields:
      family: "{{ item.title | trim }}"
      common_name: "{{ item.fields.common_name | default('') | trim }}"
      image: "{{ item.fields.image | default('') | trim }}"
  - id: dedupe
    type: dedupe
    by: [url, title]
  - id: newest
    type: sort
    by: title
    order: asc
  - id: cap
    type: limit
    max: "{{ inputs.max_items }}"
```

## Quick start

You need Docker. The single container creates its own internal secrets, database
and Tor state under `/data` the first time it starts.

```bash
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data \
  ghcr.io/getwraith/wraith:latest
```

Open **http://localhost:8080** and complete the `/setup` wizard, then connect
your agent:

```bash
npm install -g @getwraith/cli
wraith setup --client opencode
wraith status --client opencode
```

`wraith setup` supports `opencode`, `claude-code`, `claude-desktop`, `codex`,
`cursor`, `vscode`, `windsurf`, `gemini`, `mistral` and `--client auto`.
OAuth-capable clients can connect directly to `http://localhost:8080/mcp`.

Prefer Compose? Use the [quickstart Compose file](https://github.com/getwraith/wraith/blob/main/compose.quickstart.yaml)
with `docker compose -f compose.quickstart.yaml up -d`. For another host port,
set `WRAITH_PUBLIC_URL` to match. The image is published for `linux/amd64` and
`linux/arm64`.

## Files, archives and document formats

Source recipes can follow a per-item file or archive URL through the `files`
stage (see [`services/worker/README.md`](services/worker/README.md) and the
live-tested [`examples/`](https://github.com/getwraith/wraith/tree/main/examples)).
Supported payloads:

- **Archives and compression:** ZIP, 7z, TAR, TAR.GZ, TAR.BZ2, TAR.XZ, TAR.LZMA
  and TAR.ZST, plus single GZIP, BZIP2, XZ, LZMA and ZSTD files.
- **Documents:** DOCX, XLSX, PPTX, ODT, ODS, EPUB and text-based PDF.
- **Structured and plain text:** UTF-8 text, CSV, TSV, JSONL/NDJSON, JSON and XML.
- **Generic line transform:** `extract_lines` extracts regex matches from
  selected files and emits `filename:line: value` references. Options support
  capture groups, block/inline masking, stripping, skip patterns, caps and a
  custom prefix; the arXiv example uses it to extract TeX comments (including
  escaped `%`, verbatim environments and `\verb` handling) without any TeX code
  in Wraith core.

### Limitations and safety

- Archive and document processing is transient and bounded in memory; nothing
  is extracted to arbitrary disk paths. Defaults include a 20 MB compressed
  payload cap, 2 MB per-file cap, 20 MB total uncompressed cap, 500 archive
  members, 25 selected files and 100k output characters; the per-source
  `files.*` options adjust these limits (the egress response ceiling is
  `EGRESS_MAX_BYTES`, default 25 MB).
- Malformed, oversized, encrypted or suspicious files are skipped with a clear
  warning; the rest of the source run and the original discovery item stay
  intact. Password-protected ZIP/7z entries and **RAR** archives are not
  supported.
- Malicious-content scanning is a lightweight heuristic (`files.scan: true` by
  default), not a replacement for antivirus. It skips executable/script member
  names, PE/ELF/Mach-O/Java/WebAssembly/OLE payloads, active PDFs, nested
  archives, macro-enabled/embedded-object documents and the EICAR test
  signature. `files.scan: false` is an explicit operator-risk opt-out.
- Nested archives inside archives are currently skipped rather than recursively
  extracted. Document text extraction returns readable text only (no layout or
  formatting); image-only/scanned PDFs need downstream OCR, and HTML/RTF are not
  converted. Macro-enabled Office files are never executed.
- XML payloads must be well-formed and safe (DTD/entity attacks are rejected);
  very large JSON/XML/JSONL files skip deep validation to keep memory bounded.
- For HTTP listings whose item URL is the archive itself, set
  `extract.follow: false` so it is not also parsed as an HTML article.
- Live, licensed fixtures for every format are listed in
  [`examples/live-format-sources.yaml`](examples/live-format-sources.yaml) and
  can be checked through egress with `scripts/live_format_check.py`.

## Documentation

To learn how to set up Wraith, connect an agent, build scrapers, self-host it and
see how it works, check out the [Wraith docs](https://getwraith.github.io/wraith-website/docs/).
For the product tour and screenshots, visit the [Wraith website](https://getwraith.github.io/wraith-website/).

## Contributing

Contributions are welcome! Read [CONTRIBUTING.md](CONTRIBUTING.md) for local
setup and checks, [AGENTS.md](AGENTS.md) for repository conventions, and
[coding-practices.md](https://github.com/getwraith/wraith-website/blob/main/docs/content/coding-practices.md)
for the rules shared across the codebase. By participating, you agree to follow
our [Code of Conduct](CODE_OF_CONDUCT.md).

Open an issue to report a bug or suggest a feature, or send a pull request.

## Contributors

Thanks to everyone who has contributed to Wraith!

<p align="center">
  <a href="https://github.com/navigator2504">
    <img src="https://github.com/navigator2504.png?size=120" width="100" height="100" alt="navigator2504">
    <br>
    <sub><b>navigator2504</b></sub>
  </a>
</p>

Want to see your name here? Check out the [contributing guide](CONTRIBUTING.md).

## Security and license

Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Wraith
is released under the [MIT License](LICENSE).

## Thank you, open source

Wraith stands on the shoulders of many open-source projects and the people who
maintain them. See [THANKS.md](THANKS.md) for the full list.
