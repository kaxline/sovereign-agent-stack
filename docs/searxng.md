[← Back to README](../README.md)

# SearXNG web search

Local meta-search API for quick lookups, shared by n8n over HTTP and OpenCode over MCP.

[SearXNG](https://docs.searxng.org/) runs as a shared internal meta-search API for **quick** lookups. **n8n** calls it directly over HTTP; **OpenCode** uses it via an MCP sidecar (`mcp-searxng`). For **deep** multi-step research reports, use [GPT Researcher](gpt-researcher.md) (separate service, same SearXNG backend).

## Configuration

1. Run `./scripts/setup.sh` — it generates `SEARXNG_SECRET` and syncs it into `searxng/settings.local.yml` (gitignored).
2. To change the secret later, update both `.env` and `server.secret_key` in `searxng/settings.local.yml` (or re-run setup).
3. Optionally set `SEARXNG_PORT` in `.env` (default `8080`).
4. Start the stack: `docker compose up -d`

SearXNG binds `127.0.0.1` only. Keep the JSON API off the public internet: without rate limiting it is easy to abuse.

## n8n usage

Inside the compose network, use `http://searxng:8080/search?q=...&format=json`.

Two starter workflows are auto-imported on first boot:

- **Web Search (Webhook)** — `POST /webhook/web-search` with `{"query": "..."}`
- **Search and Query LightRAG (Webhook)** — `POST /webhook/search-and-query` with `{"query": "...", "question": "...", "mode": "mix"}`

For existing n8n installs (DB already seeded), import manually:

```bash
docker compose run --rm --entrypoint /bin/sh n8n-import -c \
  'n8n import:workflow --separate --input=/demo-data/workflows'
```

## OpenCode and Hermes MCP

OpenCode connects to `http://mcp-searxng:3000/mcp` (configured in `opencode/opencode.local.json`). Hermes is registered against the same sidecar on both its default and `api-server` profiles by [`compose/hermes/bootstrap-api-profile.sh`](../compose/hermes/bootstrap-api-profile.sh), filtered to `searxng_web_search` and `web_url_read`. MCP tools load when the agent invokes them during a session.

`web_url_read` fetches a single known URL and returns it as markdown. That is the cheapest way to read a specific page, with no search step and no research agent involved. It does not execute JavaScript, and it blocks private/internal URLs. Many publishers return 403 to this naive fetch; when that happens, prefer search snippets or the local browser tools rather than declaring search empty.

## Empty results / suspended engines

Upstream engines often CAPTCHA or rate-limit residential and datacenter IPs. SearXNG then marks them **Suspended** and default search returns `results: []` even though the API is healthy. One Hermes/MCP query fans out to **every enabled** general engine from a single IP, so parallel agent searches empty the pool quickly.

This stack keeps default general search lean:

| Engine | Role |
|---|---|
| **Bing**, **Google CSE**, **Naver** | Enabled |
| DuckDuckGo, Startpage, Brave, Yep, Mojeek | Disabled — frequent CAPTCHA / 429 / 403 magnets |
| Fireball, Yahoo | Off by default and left off. Fireball answers with a Cloudflare JS challenge; Yahoo drops TLS handshakes from Python clients. Tested 2026-11-05. |

`search.suspended_times` are shortened so bans clear without a container restart. After changing `searxng/settings.yml`, re-sync the secret into the gitignored overlay and recreate:

```bash
./scripts/setup.sh   # rewrites settings.local.yml from the template; make ensure-local only creates it when missing
docker compose up -d --force-recreate searxng
```

Check suspensions with:

```bash
curl -sS 'http://localhost:8080/search?q=ownCloud&format=json' \
  | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d.get("results",[])), d.get("unresponsive_engines")); print("engines", sorted({r.get("engine") for r in d.get("results",[])}))'
```

A non-zero result count with some engines still listed as Suspended is fine — at least one engine answered. Expect some of **Bing, Google CSE and Naver** in the engine set, not six upstreams.

## Search gate

The `search-gate` service is a proxy in front of SearXNG that changes the traffic itself, rather than waiting for SearXNG to suspend engines after they block. Each query goes to one engine (SearXNG's `engines` parameter), and each engine gets at most one request per interval, with ±30% jitter. When an engine answers with a CAPTCHA, 403, 429 or timeout, it rests for 10 minutes, doubling after each further failure up to 6 hours, and the query moves to the next engine. Results are cached in SQLite, and identical queries in flight share one search. It is [`compose/search-gate/search_gate.py`](../compose/search-gate/search_gate.py), standard library only, vendored from the lead-gen project with the changes listed at the top of the file.

It is off by default. To route searches through it, turn it on and point clients at it in `.env`:

```bash
SEARCH_GATE_ENABLED=1
WEB_SEARCH_URL=http://search-gate:8080
```

Then `make up`, which adds the `search-gate` profile. `WEB_SEARCH_URL` sets the base URL for `mcp-searxng` (Hermes and OpenCode) and for GPT Researcher and `gptr-mcp`. n8n's starter workflows still call `searxng` directly. If `WEB_SEARCH_URL` names the gate while its profile is off, searches fail.

`GET /search` answers like SearXNG with an added `gate` field (`cached`, `engine`). It forwards `pageno`, `time_range`, `language` and `safesearch`, and the cache key includes them. It ignores `categories` and `engines`, since the gate picks the engine. A search waits for its turn for up to `SEARCH_GATE_MAX_WAIT` seconds (15). After that the gate answers with no results and a `search-gate` entry in `unresponsive_engines`, and the search stays queued. Hermes sees this as `Search Degraded: … search-gate (busy: the search is queued; ask again in a minute or two)`. Asking again after the search has run returns it from the cache. `mcp-searxng`'s `SEARXNG_TIMEOUT_MS` is 20000, so the gate's answer arrives before the MCP call gives up.

| Variable | Default | Meaning |
|---|---|---|
| `SEARCH_GATE_ENGINES` | `bing:10,google cse:20,naver:20` | `name:interval_s[:daily_cap]`, comma-separated, in order of preference. Each engine must be enabled in SearXNG. |
| `SEARCH_GATE_MAX_WAIT` | `15` | Seconds a search waits before the busy answer. Keep it below `SEARXNG_TIMEOUT_MS`. |
| `SEARCH_GATE_TTL` | `86400` | Seconds a result list stays cached. |
| `SEARCH_GATE_EMPTY_TTL` | `3600` | Seconds an empty answer stays cached. An answer every engine failed on is never cached. |
| `SEARCH_GATE_FALLBACK_URL` | unset | Base URL of a remote SearXNG used while local engines are blocked ([Fallback instance](#fallback-instance)). |
| `SEARCH_GATE_FALLBACK_ENGINES` | `SEARCH_GATE_ENGINES` | The fallback's engines, same format. |
| `SEARCH_GATE_FALLBACK_AUTH` | unset | `user:password` for HTTP basic auth on the fallback. |

At the default intervals the gate runs about 12 searches a minute. Of five searches sent at once, three run immediately, one runs about 10 s later and one gets the busy answer. A GPT Researcher report that sends more queries than that loses some sources on its first run and finds them in the cache on a rerun.

`GET /status` shows queue counts, the cache size and, per engine, usage today, cool-down left, consecutive failures, the last error and median block lengths. `GET /blocks` lists each recorded block, from its first failure to the engine's next answer. Use these to tune intervals from observed blocks. From inside the compose network:

```bash
docker compose exec search-gate wget -qO- http://127.0.0.1:8080/status
```

The cache, in the `search_gate_data` volume, holds every query asked and its results. Queries come from chat, so treat the volume like Hermes session content. The request log records only the method and path.

Pacing state (cool-downs, daily counts) is in memory, so a restart clears it. Run one gate per egress IP; two would each pace on their own and double the rate.

### Fallback instance

When search engines block this machine's IP, the gate can send queries to a second SearXNG on another IP until the blocked engines answer again. Set its base URL in `.env` and rebuild the gate:

```bash
SEARCH_GATE_FALLBACK_URL=https://searx.example.com
SEARCH_GATE_FALLBACK_AUTH=user:password
```

```bash
docker compose up -d --build search-gate
```

The gate adds one engine per entry in `SEARCH_GATE_FALLBACK_ENGINES` (default: the `SEARCH_GATE_ENGINES` list), named `fallback:<engine>`. Each has its own interval, daily cap, cool-down and block records, so a block on one IP never rests an engine on the other. A fallback engine stands in for the local engine of the same name while that one is cooling down or used up for the day, and takes queries alongside the local engines that still work. With `bing` and `google cse` on both sides and local `google cse` blocked, queries alternate between local `bing` and `fallback:google cse`. A fallback engine with no local twin, such as `brave` listed only in `SEARCH_GATE_FALLBACK_ENGINES`, takes queries only while no local engine is usable. A local engine that is only waiting out its interval keeps its twin out. When a local engine's cool-down ends, the next query tries it, and once it answers, its twin stands down. No separate health check runs. Because cool-downs double up to 6 hours, a long block can keep traffic on the fallback for up to 6 hours after the local IP is usable again.

The remote instance must answer `format=json` (`search.formats` in its `settings.yml` must include `json`) and have the listed engines enabled. Most public instances refuse JSON or block automated clients, so run your own, for example on a small VPS, behind a reverse proxy with basic auth. `SEARCH_GATE_FALLBACK_AUTH` is sent as an `Authorization: Basic` header on every request to it, so use an `https://` URL.

While any fallback engine is standing in, queries leave this machine and can end up in the remote host's logs. `GET /status` shows `"fallback_active": true` then, and each engine's `upstream` is `local` or `fallback`.

Bing answers long natural-language queries with pages that match one or two of their words, and reports no error, so the gate counts those answers as successes. In a test on 2026-11-05, "best hydration ratio for a rye sourdough starter" returned Best Buy and Merriam-Webster pages, and different queries in one agent session got the same ten results. The remote instance returned German pages for the same queries. Drop `bing` from `SEARCH_GATE_ENGINES` and `SEARCH_GATE_FALLBACK_ENGINES` if agents search with full sentences.

`scripts/test-search-gate.py` runs the gate against a fake SearXNG in about four seconds.

## Agent routing (Hermes / WebUI)

Reducing empty results is as much task routing as engine choice. Soft prompt guidance alone is not enough: with `SEARXNG_URL` set, Hermes auto-binds native `web_search` / `web_extract` to SearXNG, extract always fails (search-only), and models spray parallel native searches that empty upstream engines.

This stack **disables the native `web` toolset** on Hermes profiles (via bootstrap `agent.disabled_toolsets: [todo, web]`) **and** rewrites hallucinated `web_search` / `web_extract` at dispatch to MCP SearXNG when args are mappable (cont-init patch) — schema-only disables are not enough because Hermes still executes invented tool names, and bare refusal caused multi-turn retry loops. Hermes also clears `SEARXNG_URL` so a missed call cannot auto-bind to SearXNG — MCP uses `SEARXNG_MCP_URL` instead. Supported paths:

1. **LightRAG** first for KB questions (`query_document` for content, `get_documents` for catalog) — before web search.
2. **One** MCP `searxng_web_search` for a quick web fact — not several parallel query variants.
3. **`web_url_read`** when the URL is already known (no search fan-out); if it 403s, use snippets or the local browser.
4. **`gptr`** (`deep_research` / `quick_search`) for deep multi-step reports — only when the `automation` compose profile is running; otherwise stay on searxng + browser.

`HERMES_ENVIRONMENT_HINT` repeats that policy for every gateway. See [Hermes](hermes.md#optional-internal-integrations).

## Search modes

`HERMES_WEB_SEARCH_MODE` in `.env` decides who answers Hermes' `searxng_web_search` and `web_url_read`. The other choice is Hermes' keyless ring: the anonymous free tiers of Exa, Parallel, Firecrawl and Keenable, which Hermes rotates between per request and fails over across when one rate-limits or refuses.

| Value | `searxng_web_search` | `web_url_read` |
|---|---|---|
| `private` (default) | SearXNG only | plain fetch only |
| `private-first` | SearXNG; on failure, the ring | plain fetch; on failure, ring extract |
| `keyless-first` | the ring; if every vendor fails, SearXNG | ring extract; on failure, plain fetch |
| `keyless` | the ring only | ring extract only |

Set the value and recreate Hermes:

```bash
HERMES_WEB_SEARCH_MODE=private-first
```

```bash
docker compose up -d hermes
```

A SearXNG search counts as failed when SearXNG is unavailable: the circuit-breaker pause, a connection, timeout or network error, SearXNG answering 403, 429 or 5xx, or no results with engines listed as unavailable, which includes the search gate's busy answer. A clean "no results" answer and an error about the tool's arguments are returned as is and never sent to the ring. A plain fetch counts as failed when it is refused (403, 429, 503), comes back empty because the page needs JavaScript, is a bot-check page, or times out. A page's own 404 or a hostname that doesn't resolve is not sent to the ring. A result served by the ring starts with `Served by the keyless web tier`, and one served by the fallback side also says why the first side was skipped. When both sides fail, the first side's error comes back with the fallback's error appended, so the pause hint and the blocked-fetch hint still point the agent at the browser.

The keyless modes send search queries and page URLs taken from chat to Exa, Parallel, Firecrawl and Keenable, without an API key, from this machine's IP. URLs that point at private or internal addresses, or that carry what looks like an API key or token, are refused before they reach the ring. The search gate's pacing and cache apply only to the SearXNG side, and ring answers are not cached. Hermes' own `web.keyless_fallback: false` setting also turns the ring off, in every mode. The mode applies to Hermes only; OpenCode, GPT Researcher and n8n keep calling SearXNG. An unknown value behaves as `private`, and `make doctor` warns about it. Hermes loads the `.env` files under `data/hermes/` over the container's environment, so a `HERMES_WEB_SEARCH_MODE` line there wins over the root `.env`; keep the setting in the root `.env` only.

## Optional rate limiting

For production-style rate limiting, set `SEARXNG_PROD_ENABLED=1` in `.env` to start Valkey, in `searxng/settings.local.yml` set `limiter: true` in the existing `server:` block and uncomment the `redis:` block at the bottom (do not add a second `server:` key, which would drop `secret_key`), and run `make up`.

## Verification

```bash
# SearXNG JSON API (must return results, not 403)
curl 'http://localhost:8080/search?q=test&format=json'

# MCP sidecar health (loopback inside the container)
docker compose exec mcp-searxng wget -qO- http://127.0.0.1:3000/health

# Cross-container reachability (must succeed; needs MCP_HTTP_HOST=0.0.0.0)
docker compose exec hermes python3 -c \
  "import urllib.request; print(urllib.request.urlopen('http://mcp-searxng:3000/health', timeout=5).read().decode())"

# Web search via n8n webhook (publish the workflow in the UI first)
curl -X POST http://localhost:5678/webhook/web-search \
  -H "Content-Type: application/json" \
  -d '{"query": "LightRAG knowledge graph"}'
```
