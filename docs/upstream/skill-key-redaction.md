# Upstream proposal: scrub skill keys from tool output by exact value

**Status: draft. Not filed.** Nothing here has been posted to GitHub. Filing the issue needs explicit approval in chat.

The stack works around this with `compose/hermes/skill_key_redaction.py` and `patch-skill-key-redaction.py` (Boundary CR 0057). Once upstream registers skill keys for exact-value redaction, delete both, their mounts in `docker-compose.yml` and their line in `compose/hermes/overlays.list`, and `scripts/test-skill-key-redaction.py` with its line in `scripts/tests.manifest` (or keep both as a check on upstream's behaviour).

## Before filing

Checked on 2026-12-10 against `nousresearch/hermes-agent:v0.23.6` only, not upstream `main`. Re-check the file paths and search upstream issues for "redact skill required_environment_variables" first.

## Issue text

**Title:** A skill key saved through the secret prompt is printed whole when the agent's code echoes it

When a skill's `required_environment_variables` (or `setup.collect_secrets`) names a variable that isn't set, the secret prompt (`secret_cb` in `tui_gateway/agent_callbacks.py`) saves the answer to the profile `.env` with `save_env_value_secure`, and `_skill_readiness` (`tools/skills_tool.py`) passes the variable to the terminal through `register_env_passthrough`. The model is told only whether the key was saved.

Tool output is scrubbed in two ways: shape-based redaction in `agent/redact.py`, and exact-value redaction in `agent/redact_secret_sources.py`, which `hermes_cli/env_loader.py` feeds only with values applied from external secret sources. Profile `.env` values are never published to it. So a key with no vendor prefix comes back whole when the agent runs `echo $KEY` in the terminal (`env | grep KEY` is masked by the `NAME=value` pass). The model can then repeat it in a reply, in memory or in a file.

Reproduction on v0.23.6, through the dashboard dispatcher with a stub model: a skill requires `CONTRACT_KEY`; the client answers the `secret` request with a 24-character key with no prefix; the model calls `terminal` with `echo KEYIS:$CONTRACT_KEY`. The tool result holds the whole key. The same happens in a new process, which loads the key from `.env`, whether or not the model loads the skill again first.

Proposed: publish the profile `.env` values of the variables the profile's skills declare to the same registry, under their own origin (`publish_secret_source_values(home, values, origin="skill-keys")`), and refresh them when `.env` changes. Registering only where `_skill_readiness` (`tools/skills_tool.py`) hands variables to the terminal is not enough: after a restart, the variable is already in the terminal's environment before any skill is loaded, and printing it there leaks it too. The stack's overlay calls a refresh at the start of `secret_source_values` and `redact_secret_source_values` that rescans when `.env` or a skills folder's modification time changes; `_worth_registering` still decides which values are specific enough to scrub. It passes the reproduction above, in the capture process and in a new process with and without loading the skill first. Upstream could instead publish from `load_hermes_dotenv` and from `save_env_value_secure`, which avoids the stat calls on each scrub.

Not covered by this: code that transforms the key before printing it (`rev`, base64). Keeping a key from a misbehaving agent needs the key outside the agent's processes.
