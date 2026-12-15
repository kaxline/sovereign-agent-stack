# Contributing

Thanks for your interest. This repo ships a Docker Compose **local agent stack** (Hermes by default, with opt-in RAG, automation, and coding profiles).

## Getting started

```bash
git clone <repo-url>
cd assistant
./scripts/setup.sh
make doctor
# Point .env at a model server, or: ./scripts/setup.sh --ollama
make up
```

See [README.md](README.md) and [docs/](docs/README.md).

## Project layout

| Path | Purpose |
|---|---|
| `docker-compose.yml` | Stack definition: core services, Hermes, and the include list for add-ons |
| `addons/<id>/` | An add-on's manifest and, if it runs containers, its `compose.yml` |
| `compose/base.yml` | Service policy (`hardened`, `mcp-sidecar`) that services take with `extends` |
| `.env.example` | Documented env template + image pins |
| `scripts/setup.sh` | First-run setup |
| `scripts/doctor.sh` | Preflight checks |
| `docs/` | Per-service guides |
| `compose/` | Build contexts and Hermes bootstrap |
| `n8n/demo-data/` | Starter workflows (`credentials/*.json` is gitignored; setup regenerates it) |
| `opencode/` | OpenCode config template (`opencode.local.json` is gitignored; put your model server there) |
| `compose/opencode-mcp/` | Thin MCP bridge so Hermes can delegate coding to OpenCode |
| `searxng/` | SearXNG template (`settings.local.yml` is gitignored) |
| `data/` | **Not committed** — created by setup |

## Profiles

Default: `core` plus `coding` (setup writes `OPENCODE_MCP_ENABLED=1`). Add others with setup flags (`--rag`, `--calendar`, `--automation`, `--ollama`) or by setting their `*_ENABLED` flag in `.env`; [README.md](README.md#profiles) lists every profile.

## Changing secrets

If you rotate `LIGHTRAG_API_KEY` or `NEO4J_PASSWORD` after n8n has been initialized, run `make n8n-reimport` ([docs/n8n.md](docs/n8n.md#credentials)).

## Pull requests

- Keep changes focused; match existing compose and shell style.
- Do not commit secrets or local overlays listed in `.gitignore`.
- Update README / `docs/` when you add env vars or services.
- `make test` runs every test in `scripts/tests.manifest` through `scripts/run-tests.py`, several at a time, and prints the log of each failure (all logs are in `.test-runs/latest/`). `make test ARGS=mail` runs the tests whose path contains `mail`; `ARGS=--list` shows what would run and how. Tests that need Docker or macOS are skipped and listed where those are missing, and image tests run only their host part without the pinned Hermes image; `ARGS=--strict` turns those skips into failures, along with any check a test leaves out through `soft_skip` (`scripts/lib/testkit.sh`, `testkit.py`) because a tool such as node or sqlite3 is missing. `make check` runs the same tests with `--fail-fast`: the first failure stops the tests still running and starts no more. `land` runs `make check`.
- A new `scripts/test-*` or `imessage/tests/test-*` file gets a line in `scripts/tests.manifest`, tagged with what it needs: `docker`, `image` (it uses the Hermes image gate), `macos`, and `ci` to run in CI. The runner refuses to run while the manifest and the files disagree. A test exits 0 to pass, 77 to skip with a line starting `SKIP`, and anything else to fail. Tests run at the same time, so a test keeps its files in a temp directory and gives containers, networks and image tags a per-run name. A stopped test gets SIGTERM, then SIGKILL 30 seconds later, so it cleans up on SIGTERM: a shell test in its EXIT trap, a Python test in `finally` blocks, which run because importing `scripts/lib/testkit.py` turns SIGTERM into `SystemExit`.
- CI runs `docker compose config` across profile combos, the tests tagged `ci` (host parts only; `.github/workflows/hermes-image.yml` runs the Hermes image parts), and shellcheck and hadolint through `scripts/lint.sh` (`make lint` runs the same pinned versions locally).
- Add-on code the Hermes bootstraps run lives in `scripts/lib/addonspec/`, mounted read-only at `/bootstrap/addonspec` beside `scripts/lib/addon_manifest.py`, which is its command line and import surface (`__all__`). It uses the standard library only, since it runs on the Hermes image's python3, and imports no module from `scripts/lib` at module level. Add-on code only the host runs (`addon_cli.py`, `addon_store.py`, `addon_view.py`, `compose_text.py`) stays flat in `scripts/lib`, and `addon_manifest.py` doesn't re-export it, so the bootstraps never need it. `scripts/test-addon-golden.py` holds the plans' output fixed: a change to it is a change to the format the bootstraps read.
- An add-on's services, the networks only they join, and their volumes and secrets go in `addons/<id>/compose.yml`, included from `docker-compose.yml` with `project_directory: .`. Its bootstrap env pass-through and store mounts, the networks `hermes` joins and `hermes`' `depends_on` stay in `docker-compose.yml`. A service is defined in one file only. See [addons/README.md](addons/README.md#compose-files). The stack needs Docker Compose v2.20 or later and was tested on v2.38.2 and later.
- New tests use the shared helpers. Shell tests source `scripts/lib/testkit.sh` for `fail` to stop at the first failure, or `ok`, `bad` and `finish` to report every failure before exiting; for `mode_of`; for `testkit_addon_stack` and `testkit_stack` to build a scratch stack root holding a script and everything it sources or imports; and for `load_fns` and `fn_source` to call or copy functions from `compose/hermes/bootstrap-api-profile.sh`. `scripts/test-testkit-use.sh` fails on a shell test that defines its own `ok`, `bad` or `mode_of`. Python tests import `fail` and `expect` from `scripts/lib/testkit.py` to stop at the first failure, or `Checks` to report every failure before exiting. Code that runs inside the Hermes image can't import them and keeps its own. Compose wiring tests render through `scripts/lib/compose_config.py`.

## Third-party code

The repo is MIT. Optional services are separate upstream images under their
own licenses, some of them copyleft (Vikunja in the `todo` profile is
AGPL-3.0). Keep that boundary:

- Integrate through APIs, MCP, and configuration. Don't vendor or copy a
  service's source into this repo.
- Don't patch AGPL services (Vikunja). No mounted overlay files and no rebuilt
  images. A patched AGPL service must offer its modified source to its network
  users, and the patch would not be MIT. The Hermes overlays under
  `compose/hermes/` are a different case: Hermes is MIT.
- When you add a service, name its license and upstream source in the compose
  comment and its doc, as `vikunja` does.

See [docs/todo.md](docs/todo.md#license).
