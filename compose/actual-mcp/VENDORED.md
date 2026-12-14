# Vendored: actual-mcp

| | |
|---|---|
| Upstream | https://github.com/giorgiobrullo/actual-mcp (a fork of https://github.com/s-stefanov/actual-mcp) |
| Commit | `0c73b0d727a1d32bb924ab323985fffc9f0944fb` (`version` 1.15.1 in `package.json`) |
| License | MIT, copyright 2025 Stefan Stefanov (`LICENSE`) |

addons/actual/compose.yml builds this directory as `${IMAGE_PREFIX:-assistant}-actual-mcp:local` and runs it
twice: `actual-mcp-rw` with `--sse --enable-write` and `actual-mcp-ro` with `--sse`.

## Local changes

- `package.json`: `@actual-app/api` and `@actual-app/core` pointed at
  `file:../actual/packages/api` and `file:../actual/packages/loot-core` (the upstream author's
  local Actual checkout), so the repo did not build on its own. Both are now `26.11.0` from npm,
  the version of the pinned `actual-server` image.
- `package-lock.json`: regenerated against those versions with
  `npm install --package-lock-only --ignore-scripts` in `node:24-alpine` (node 24.22.2, npm 11.19.1).
- `Dockerfile`: the release stage creates `/data` owned by `node` and switches to `USER node`.
  Upstream runs as root. `/data` is the budget cache (`ACTUAL_DATA_DIR`).
- `src/integrations/actual/connection.ts`: `syncIfStale()` no longer answers from the loaded copy
  when a sync shows the copy can't be kept in step with the server. When `api.sync()` throws
  with `code` `token-expired`, `token-not-found`, `unauthorized` or `invalid-password` (session
  ended), `file-access-not-allowed` (access removed), `file-not-found` (budget deleted) or
  `file-needs-upload`, `file-has-reset`, `file-has-new-key`, `file-key-mismatch`,
  `file-old-version` (budget reset, re-keyed or otherwise changed on the server), it
  shuts the API down, marks the connection failed and fails the call with a message for that
  group; the next call re-runs init. An init that fails with one of those codes, or with
  `budget-not-found`, gets the same message. The reconnect advice in the messages comes from
  `ACTUAL_RECONNECT_HINT`, which the launcher sets for each budget (the default names the
  single-budget commands removed in 0.3.15 and is no longer reached). Other sync errors, network
  ones included, are logged and the call continues with local data, as upstream does. Tests in
  `connection.test.ts` and `actual-api.test.ts`. Upstream logs and continues on every sync error,
  so after a password change or a deleted session, writes were reported as done and stayed in
  the local cache.
- `actual-admin.mjs` (local addition, not from upstream): the `check`, `create` and `list` commands
  `scripts/budget.sh` runs with `--entrypoint node`. The Dockerfile copies it to
  `/opt/actual-admin.mjs`; it loads `@actual-app/api` from `/app/node_modules`.
- `src/launcher/` (local addition) and the Dockerfile `ENTRYPOINT`: the container runs
  `build/launcher/main.js`, which listens on :3000 and runs `build/index.js` as children.
  `/mcp`, `/sse` and `/messages` answer 404 since the single budget was removed in 0.3.15; each
  connected budget under
  `ACTUAL_ROWS_DIR` (default `/budgets`) gets its own child behind `/<slug>/mcp`, with its cache
  in `/data/rows/<slug>`. Children follow added, changed and removed rows every 2 s. An
  unknown-session 400 from a child goes out as 404. Tests in `src/launcher/*.test.ts`.
- `src/launcher/front.ts` (local addition): `build/launcher/front.js`, the entry point of the
  `actual-mcp-ro-share` and `actual-mcp-rw-share` services. It answers 401 unless the request
  carries `Authorization: Bearer <token>` (scheme name case-insensitive, token read from `--token-file`, compared in constant
  time) and forwards everything else to `--upstream` through `proxy.ts`, without the
  Authorization header. `proxy.ts` exports `forward` and `sendText` for it.
- `src/launcher/rows.ts`: with `--enable-write`, a row is also served when its stack field
  `share` is `"rw"` (budget shared on the host listener without any profile writing). Any other
  `share` value is ignored.
- Removed, as unused by the build or the image: `.github/`, `.vscode/`, `docs/`, `e2e/`,
  `vitest.e2e.config.ts`, `AGENTS.md`, `CLAUDE.md`, `CHANGELOG.md`, `cicd.md`,
  `release-please-config.json`, `.release-please-manifest.json`, `renovate.json`.

Apart from `connection.ts` and `src/launcher/` above, `src/` is unchanged. Upstream commit `0c73b0d` changed `run-bank-sync` to report the ids
returned by `runBankSync` in the author's Actual fork. npm `26.11.0` declares the same return
type (`Promise<SyncResponse>` in `@actual-app/api/@types/methods.d.ts`), so the build
type-checks with no patch. That tool has not been run. The spike ran `get-accounts` (rw and ro)
and `create-transaction` (rw).

## Updating

Copy the new upstream commit over this directory, keeping this file and `actual-admin.mjs`, then
reapply the changes above and regenerate the lockfile in a node container:

```bash
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/compose/actual-mcp:/app" -w /app \
  node:24-alpine npm install --package-lock-only --ignore-scripts
```
