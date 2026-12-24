# Staying undetectable as a scraper — research notes & Wraith guidelines

> **Scope and ethics.** This is a reliability and privacy reference for collecting *publicly available* data without damaging targets or misleading operators. It is not a guide to bypassing authentication, paywalls, access controls, CAPTCHAs, or the law. Before scraping a site, check its terms, `robots.txt`, applicable data-protection rules (e.g. GDPR for personal data), copyright/rate limits and jurisdiction. Prefer official APIs or sitemaps where offered. When a site explicitly blocks automated access, the correct response is to back off, reduce scope or ask permission — not to escalate evasion.

The uncomfortable truth from the research: **no scraper is reliably "undetectable."** Tor, proxies and stealth browsers each fix only part of the problem. Detection happens in layers (IP reputation → TLS/HTTP fingerprint → JS/browser fingerprint → behaviour/challenges), and a mistake in any layer can expose the whole session. The goal is *coherent, low-noise, honest traffic* with graceful failure and measurable success — not guaranteed invisibility.

---

## 1. How sites decide you are a bot

Modern anti-bot stacks (Cloudflare, DataDome, Akamai, Kasada, PerimeterX/HUMAN, Fingerprint.com) combine several signals:

| Layer | What is checked | Common gives |
|---|---|---|
| **IP / network** | ASN class (datacenter vs residential vs mobile), proxy/VPN/Tor exit lists, historical abuse/fraud score, geo/time zone, request rate, concurrent sessions per IP | Requests/`urllib` hitting a protected site; Tor exit in a public list; hundreds of requests from one ASN |
| **TLS / HTTP** | JA3/JA4 TLS fingerprint, ALPN/cipher order, HTTP/2 settings, header order/case, `Accept-Encoding`, Client Hints (`Sec-CH-UA*`) | Python TLS stack with a Chrome user agent; mismatched `Sec-CH-UA` and UA; missing headers on asset requests |
| **Browser / JS** | `navigator.webdriver`, CDP `Runtime.enable`/`Console.enable` leaks, headless artifacts (`HeadlessChrome` UA, missing plugins/languages, odd screen/viewport, `WebGL`/Canvas/Audio hashes, fonts, timezone/locale, hardware concurrency) | Stock Playwright/Puppeteer on a server; injected UA that disagrees with `navigator.userAgentData`; unrealistic viewport |
| **Behaviour** | Navigation speed, click/scroll timing, request order, loading images/CSS/JS, cookie/consent handling, honeypot links, impossible travel, retry storms | Direct deep-link fetch without assets; 0 ms “human” clicks; hammering retries after 403/429 |
| **Challenges** | Managed JS challenges/CAPTCHA (Turnstile, hCaptcha, reCAPTCHA), proof-of-work, WebAssembly fingerprinting | Headless browser that returns an empty shell (our earlier “thin page” failure) |

Practical consequence: **IP reputation and request behaviour matter more than spoofing tricks.** A perfect browser fingerprint on a blocked datacenter IP still fails; a clean residential IP with obviously automated cadence still gets challenged. Keep every layer consistent.

---

## 2. Tor: what anonymity it actually gives

Tor routes traffic through three relays (guard → middle → exit). The destination sees the **exit relay's IP**, not the operator's origin IP; the exit relay sees the destination and, for plain HTTP, the traffic in the clear.

### Strengths
- **Origin privacy without a vendor account.** No per-request contract with a proxy broker, and no origin IP disclosure to the target.
- **Fail-closed architecture.** If Tor is down and fallbacks are disabled, requests fail rather than leaking the server IP. Wraith keeps `EGRESS_ALLOW_DIRECT_FALLBACK=false` for this reason.
- **Circuit rotation.** `SIGNAL NEWNYM` asks for a fresh circuit/exit; Wraith rotates after failures and waits out Tor's NEWNYM rate limit (`EgressClient.rotate_circuit`, configurable via `TOR_MIN_RENEW_INTERVAL`, default 10.5s). Rotation is careful: per-host failure isolation, request/interval thresholds, and browser starts only renew when the rate limit allows.
- **Per-source/job stream isolation.** Wraith passes a hashed SOCKS auth token per source or job (`IsolateSOCKSAuth` + `TOR_STREAM_ISOLATION=1`) so unrelated sources/jobs do not accidentally share a Tor circuit.

### Limits and real risks
- **Tor exits are public.** The Tor Project publishes exit lists and a DNS lookup service so destinations can identify Tor traffic; many anti-abuse feeds import the same lists. “Anonymous” does not mean “invisible” — the target can know it is Tor and block it.
- **Exit nodes can be malicious or stripped.** A bad exit can modify plain-HTTP traffic; use HTTPS only, never log in or send credentials through a scraping route, and never trust HTTP responses without normalization. Tor Project actively detects and removes bad exits, but the exit still terminates TLS for the request.
- **Slow and variable latency.** Circuit setup and exit congestion cause timeouts, `ERR_CONNECTION_CLOSED`/TLS handshake failures. Expect retries and occasional site-specific bad exits.
- **Not Tor Browser.** Python/Patchright over SOCKS speaks a normal Chromium/Python fingerprint from one exit; it does not inherit Tor Browser's uniform fingerprint or user base. TLS/JA3 and canvas/WebGL quirks remain visible.
- **NEWNYM is throttled.** Tor rate-limits circuit changes (commonly ~10 s). Rapidly retrying with a “new circuit” often reuses the old exit. Wraith spaces rotations and only retries transient errors; do not hammer NEWNYM.
- **Blocked by default on many sites.** Cloudflare/DataDome/Akamai challenge Tor exits aggressively, and a relatively small pool of public exit IPs is widely blocklisted (Onionoo reported ~3,000 exit-flagged relays and the bulk exit list ~1,350 IPs in Dec 2026). Tor is best for low/medium-protection public pages and privacy-sensitive one-off fetches, not high-volume scraping of protected sites. Wraith records per-run block/challenge rates and status counts in `egress_metrics` so operators can see when a target is rejecting the route instead of blindly increasing retries.
- **Proxy fallback can be worse than Tor.** A proxy pool fetched “via Tor” or from free lists may be low-quality, injected or malicious. Only enable proxy fallback with a vetted provider and understand the trust change.

**Guideline:** default to Tor where it works and the task is privacy-sensitive; surface “blocked/unavailable” rather than adding a silent direct path; never claim Tor makes scraping undetectable.

---

## 3. Proxy alternatives for scraping

> **Vetting and lawful use:** only add proxies you are authorised to use. Confirm
> the provider's IP provenance (informed user consent, never botnet/infected
> hosts), contract/terms, data logging and residency, geography and applicable
> law. Wraith ships no bundled/free proxy lists and never fetches them
> automatically. A proxy operator can see your origin address and traffic
> metadata even when the target only sees the proxy.

| Type | How it looks to a site | Speed / cost | Best use | Risks / notes |
|---|---|---|---|---|
| **Datacenter** | Hosting ASN, often known ranges | Fast, cheapest | Unprotected/static public pages, bulk high-volume, internal/staging tests | Easy to classify as datacenter; widely blocklisted; poor for Cloudflare/DataDome |
| **Static ISP / ISP-residential** | Residential-style ASN, stable IP | Fast, medium cost | Repeated checks of a specific public page, sessions needing same exit | Still finite pools and blocklistable; confirm IP provenance |
| **Rotating residential** | Real consumer ISP IPs, fresh exit per request or sticky 5–30 min | Slow/variable, expensive per GB | Sites with medium/strong IP reputation checks, geo-specific public data | **Ethical sourcing is critical**: must come from informed, consenting users — never botnet/infected hosts; fraud scores vary; sticky sessions needed for consent/cookies |
| **Mobile (4G/5G)** | Carrier NAT / mobile ASN, high trust | Expensive, limited concurrency, sticky | Highly protected mobile-first sites | Shared IPs; still detectable via fingerprint/behaviour; respect carrier/ToS |
| **Self-hosted / own VPS proxies** | Your provider's ASN and your identity | Cheap/fast | Your own infrastructure, rate-limited API calls | Attribution points to you; not anonymous; rotating IPs costs time |
| **Managed browser/API (cloud browser, unblocker)** | Vendor's stealth browser + proxy pool | Per-request/subscription cost | Difficult protected sites when vendor terms allow target | Vendor sees traffic/data; verify contract, residency, logging; not useful for sensitive data |
| **VPN** | VPN provider exit IP | Cheap | Operator transport privacy, not scraping rotation | Not designed for per-request rotation; shared IPs; no scale |
| **Free proxy lists** | Random compromised/abused IPs | “Free” | **Do not use** | Malicious interception, injected content, botnet links, legal/security exposure |
| **Tor bridges / WebTunnel / Snowflake** | Unlisted bridges, censorship resistance | Slow | Reaching Tor in censored networks | Not a scraping scale/rotation solution; respect bridge purpose |

Commercial residential/mobile providers exist (examples: Bright Data, Oxylabs, Decodo/Smartproxy, IPRoyal, SOAX, NetNut, Webshare). They are **not interchangeable**: evaluate IP pool provenance and consent, ASN/geo mix, sticky-session controls, rotation granularity, block/failure reporting, data/logging policy and price per GB. A provider that cannot explain where IPs come from (or sources from undisclosed SDKs) is a liability — see the botnet/consent research below.

### Wraith proxy pool controls

Each operator-supplied endpoint stores `provider`, `tags`, `country`, `asn`,
`success_count`, `failure_count`, `consecutive_failures`, `cooldown_until`,
`last_success_at` and `last_failure_at`. The Settings table shows provider,
tags, country/ASN, a 0–100 health score, success rate and cool-down state; the
Test action probes reachability/IP-info and fills empty country/ASN fields.

- **Per-source selector:** `proxy_selector` is a comma-separated list matched
  against provider, tags, country, ASN or proxy name; blank uses all enabled
  endpoints. No match fails closed.
- **Sticky vs rotate:** a job's `proxy_session` is `rotate` (health-weighted
  proxy per request) or `sticky` (one proxy for the whole job run, useful for
  consent/multi-step sessions). Manual runs can override it per run.
- **Health and cool-downs:** selection weights reliability and latency; failures
  increment consecutive failures, apply exponential cool-downs and are persisted
  independently of the scrape transaction. Healthy proxies recover after a
  success.
- **Metrics:** run `egress_metrics` record request counts, status codes, block
  rate and challenge rate per route (including Tor renewals) without storing
  proxied credentials or page content.

### Choosing a route
- **Start with the least invasive route that works**: official API/sitemap → direct public fetch via Tor (default Wraith mode) → browser engine via Tor for JS-heavy pages → vetted rotating/sticky proxy only if the target requires it and terms allow.
- **Match geography and language** to the target when using geo-proxies; avoid “impossible travel” between requests.
- **Sticky vs rotating:** rotating per request is fine for independent pages; consent handshakes, multi-step pagination or cookie-dependent flows need sticky sessions (same exit for the flow).
- **Never let proxy/Tor failure fall back to direct egress by default.** Fail closed or require an explicit operator decision.

---

## 4. Browser & fingerprint hygiene (Patchright and beyond)

Wraith uses **Patchright** (`services/worker/wraith_worker/browser_runtime.py`), a patched Playwright driver that:

- removes `--enable-automation` and adds `--disable-blink-features=AutomationControlled` → `navigator.webdriver` is `false`;
- avoids CDP `Runtime.enable`/`Console.enable` leaks via isolated execution contexts;
- reaches closed shadow roots and keeps API compatibility.

What Patchright **does not** fix (confirmed by Scrapfly's Nov 2026 tests): IP reputation, TLS fingerprint, JS challenges/CAPTCHAs, and headless mode artifacts. In their tests, Patchright with headful Google Chrome scored 0 failures on sannysoft, while headless still failed UA/headless checks; protected sites (Indeed, G2, Etsy, Home Depot) still returned 403 on one attempt.

Guidelines for the browser engine:
- **Don't inject fake fingerprints.** When Patchright is active, do not set custom `user_agent`/extra headers — mismatches between UA, `Sec-CH-UA`, canvas and TLS are a giveaway. Wraith's `context_options()` omits UA injection in stealth mode.
- **Prefer a coherent environment.** Locale/timezone should match the exit geography; avoid random viewport/font spoofing. Where deployment allows, run headful Chrome under Xvfb (`xvfb-run`) instead of headless; use persistent profiles only where session continuity is legitimate, and clear between unrelated tasks.
- **Let JS-heavy pages settle.** Short `domcontentloaded` captures produce empty shells; Wraith's `settle_page()` waits/polls for meaningful content and rejects thin pages. Do not treat a 200 status as success.
- **Handle consent, don't hide from it.** `consent.py` dismisses standard cookie/consent banners (OneTrust, Cookiebot, Didomi, Quantcast, Truste, generic accept buttons inside consent containers) so legal/functional banners don't block extraction.
- **TLS fingerprint matters for HTTP engine too.** Python `requests`/`urllib` have a different TLS/JA3/JA4 and header shape than Chrome. For lightly protected static sites, matching a common browser profile (or using a TLS-impersonating client such as `curl_cffi` in future work) may be more effective than rotating user agents alone. Do not combine a Chrome UA with a non-Chrome TLS stack on protected targets.
- **Alternatives:** stealth JS plugins (`playwright-stealth`) patch JS properties only and are weaker than driver-level patches; Camoufox (Firefox-based) and nodriver are alternatives when Chromium is unsuitable. Anti-detect commercial browsers are heavier and often rely on residential proxies; evaluate legal/compliance before use.
- **CAPTCHAs/challenges:** do not automate CAPTCHA solving in Wraith. Detect the challenge page, record it as blocked, back off and surface a clear status so the operator can choose a compliant path.

---

## 5. Behavioural and operational hygiene

- **Respect robots/ToS and rate limits.** Add per-domain concurrency caps, delays/jitter (Wraith egress already has `min_delay`/`max_delay` and retry backoff) and scheduled intervals; never run tight retry loops against 403/429/503.
- **Back off on challenges.** On 403/429/503 or challenge HTML, stop retrying aggressively, mark the run degraded, rotate slowly (respect NEWNYM/rate limits) and report the class. Wraith's per-host failure tracking avoids one bad site globally disabling Tor.
- **One bad exit is not Tor being down.** Rotate circuit on failure; only short-circuit the Tor route when the SOCKS endpoint itself is unreachable.
- **Minimise stored data and share deliberately.** Strip query strings/cookies/credentials and implement retention for collected items. Wraith MCP passes raw scraped content and item values through to the connected agent; only connect agents and tokens you trust with that data.
- **Keep requests browser-like only where legitimate.** Load CSS/images only via the browser engine when needed; avoid dozens of concurrent tabs; close contexts/browsers deterministically.
- **Operational secrets and logging.** Proxy credentials stay in env/secret storage, never in logs, item metadata or model context.
- **Monitor success by failure class.** Track status codes, thin-page rate, challenge/block rate, retry count and route; alert on spikes instead of silently increasing evasion.

---

## 6. How Wraith implements this today

| Control | Location | Behaviour |
|---|---|---|
| Fail-closed egress | `packages/core/anonymity/egress.py`, `.env` | Default `EGRESS_MODE=tor`; `EGRESS_ALLOW_DIRECT_FALLBACK=false`; proxy fallback opt-in; cookies stripped; `trust_env=False` |
| Circuit rotation | `packages/core/anonymity/tor.py`, `packages/core/anonymity/egress.py` | `SIGNAL NEWNYM` on failure with `TOR_MIN_RENEW_INTERVAL` (10.5s default); per-host failure tracking; does not disable Tor globally |
| Tor stream isolation | `services/worker/wraith_worker/egress_resolver.py`, `packages/core/anonymity/tor.py` | Hash-based SOCKS auth token per source/job + `IsolateSOCKSAuth` |
| Proxy pool controls | `services/api/wraith_api/routers/proxies.py`, `services/worker/wraith_worker/egress_resolver.py` | Provider/tags/country/ASN, health scoring, persistent success/failure + exponential cool-downs, per-source `proxy_selector`, per-job `rotate`/`sticky` session |
| Egress metrics | `packages/core/anonymity/egress.py`, `services/worker/wraith_worker/executor.py` | Per-run `egress_metrics`: requests, failures, blocked/challenge counts + rates, status counts, route counts, Tor renewals |
| Stealth browser | `services/worker/wraith_worker/browser_engine.py`, `browser_runtime.py` | Patchright primary, Playwright fallback; no UA/header injection in stealth mode; transient navigation retries with fresh circuit |
| JS settling + consent | `services/worker/wraith_worker/pages.py`, `consent.py` | Waits for meaningful content; rejects thin shells; dismisses common consent banners |
| Error sanitisation | `services/mcp/wraith_mcp/errors.py`, `wraith_worker/pages.py` | Internal Tor/TLS/SOCKS/browser errors never reach model or operator UI; details stay in server logs |
| Public scrape regression | `scripts/scrape_matrix.py`, `scripts/scrape_targets.json` | Live matrix across static, JS, SPA, table, JSON and ecommerce targets |

### Gaps / future improvements to consider
- Proxy provider/ASN diversity reporting and per-source concurrency limits remain limited; validate providers before enabling fallback.
- HTTP engine uses `requests` TLS shape; consider TLS-impersonation only if a compliant target needs it and tests confirm no regression.
- Headless deployment: evaluate Xvfb/headful Chrome or a hardened remote browser when Chrome-specific anti-bot checks matter.
- Add challenge-page classification metrics (CAPTCHA/Cloudflare/DataDome markers) without exposing internals to users.
- Per-domain concurrency/rate policy beyond global jitter/retries.

---

## 7. Pre-flight checklist for a new scraping target

- [ ] Is the data public, and do robots/ToS/law permit automated collection at the intended rate?
- [ ] Is there an official API, feed, sitemap or bulk download? Prefer it.
- [ ] Is the page static or JS-rendered? Choose `http` vs `browser` engine (don't browser-render static pages unnecessarily).
- [ ] Does Tor reach it reliably, or does it need a vetted proxy with sticky sessions? Any proxy use must keep fail-closed semantics.
- [ ] Are locale/time zone/geo coherent with the route?
- [ ] Are retries bounded with backoff and per-host failure isolation?
- [ ] Do you trust the connected agent with raw scraped content (MCP passes it through), and are logs free of secrets?
- [ ] Is there a documented test target in `scripts/scrape_targets.json`?

---

## 8. Sources

- Tor Project — [What is Tor?](https://support.torproject.org/about/what-is-tor/); [Changes to the Tor Exit List Service](https://blog.torproject.org/changes-tor-exit-list-service/) (exit lists/DNS lookup and why sites can identify Tor); [How Tor works](https://www.torproject.org/about/history/).
- Scrapfly — [Patchright: Undetected Playwright for Web Scraping, Tested](https://scrapfly.io/blog/posts/patchright-web-scraping) (Nov 2026 tests: headless vs headful, protected sites still 403 by IP/challenge).
- Patchright — [GitHub: Kaliiiiiiiiii-Vinyzu/patchright-python](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) (patch list, recommended launch setup).
- Repo context and failure examples: `services/docs/content/scraping-matrix.md`, `services/docs/content/mcp.md`, and code comments in `packages/core/anonymity/egress.py` / `packages/core/anonymity/tor.py`.
- Residential proxy sourcing/ethics: [ScrapingAnt — Where do residential proxy IPs come from?](https://scrapingant.com/blog/where-do-residential-proxies-come-from); [Evomi — Why unethically sourced residential proxies are a big risk](https://evomi.com/blog/unethically-sourced-residential-proxies-risk); [Cloud Security Alliance — Residential Proxy Botnets](https://labs.cloudsecurityalliance.org/research/csa-research-note-residential-proxy-botnet-ecosystem-2026081).
- Proxy type comparisons (2026): [Webscraper.io — Datacenter vs residential proxies](https://webscraper.io/blog/datacenter-vs-residential-proxies-for-web-scraping); [Scrapfly — Best stealth browsers](https://scrapfly.io/blog/posts/best-stealth-browsers).
- Tor exit tampering/relay behaviour: [Tor Project blog on bad exits](https://blog.torproject.org/) and CISA advisory [Defending Against Malicious Cyber Activity Originating from Tor](https://www.cisa.gov/news-events/cybersecurity-advisories/aa20-183a).
