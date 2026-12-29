# Home Assistant

The built-in add-on `home-assistant` ([addons/home-assistant/addon.json](../addons/home-assistant/addon.json)) connects the agent to a Home Assistant you already run, through its Model Context Protocol Server integration. It can answer "is the garage open?" and, if you give a home write access, open or close it. It runs no container: Hermes connects to `<your URL>/api/mcp/assist` with your token. It is switched on by `HOME_ASSISTANT_ENABLED` (compose profile `home-assistant`) and is off by default.

Home Assistant must be 2026.12.2 or later. The add-on's tools cover what you expose to Assist, Home Assistant's voice assistant: current state, calendar events and to-do lists, but no history, camera images, or editing of automations and dashboards. The token itself reaches more; see [Security](#security).

## Setup

1. In Home Assistant, add the **Model Context Protocol Server** integration under **Settings > Devices & services**. Check what is exposed under **Settings > Voice assistants > Expose**. By default Home Assistant exposes covers, garage doors included, and does not expose locks.
2. Add a user for the assistant under **Settings > People**, without administrator rights. Sign in as that user in a private window, open its profile, and on the **Security** tab create a long-lived access token. An administrator's token is refused.
3. Connect it:

```bash
scripts/addon.sh connect home-assistant --instance main
```

## Connecting in a terminal

`connect` turns the add-on on if it is off, then asks for the URL and the token (not echoed). It checks both before storing anything, shows what write access would include, and asks whether to give it. Without the output of the other steps, the session reads:

```text
Home Assistant URL: http://192.0.2.10:8123
Long-lived access token of a non-administrator user (hidden):
Connected. Home Assistant 2026.12.3; 47 entities and 4 scripts are exposed to Assist. Write access covers everything exposed; a switch, scene or group can also move a door.
Write access would include: 2 locks; 2 doors, garage doors or gates; 3 other covers (blinds, or no type set); 4 scripts, which can do anything they were written to do
Let the agent make changes? [y/N]
home-assistant main is connected with read access.
```

Enter, or anything but `y` or `Y`, connects read-only. Counts of zero are left out of the line.

To connect without prompts, pass one JSON object on stdin. It doesn't ask before giving write access:

```bash
scripts/addon.sh enable home-assistant
scripts/addon.sh connect home-assistant --instance main --json < home.json
```

```json
{"url": "http://192.0.2.10:8123", "access": "read", "token": "your-token"}
```

Delete `home.json` afterwards; it holds the token.

## Read and write access

Each home has its own level. Read is the default.

| Level | Tools the agent gets, where the home offers them |
|---|---|
| read | `homeassistant__GetLiveContext`, `llm__GetDateTime`, `calendar__get_events`, `todo__get_items`, `media_player__search_media` |
| write | the above, `intent__HassTurnOn`, `intent__HassTurnOff`, and every other tool the endpoint offers |

"Every other tool" includes `assist_satellite__broadcast`, which speaks a message through speakers in the house, and one `script__<name>` tool for each exposed script. A script does whatever it was written to do, which can include opening a door or sending a notification. These stay within what you exposed, so the add-on doesn't count as sending messages as you.

Write access covers everything the home exposes, doors and locks included, and there is no approval prompt per action.

The counts shown before the question are of locks, covers of type door, garage door or gate, other covers, and scripts. A garage door with no type set is counted under other covers. Scenes and switches can move a door too if you set them up that way, and they aren't counted as doors. A device that is unavailable at the time of the check is still counted, though an unavailable cover may report no type and count as an other cover.

Something you expose in Home Assistant later reaches the agent with no new question.

To see the counts again, or change the level of a connected home:

```bash
scripts/addon.sh check home-assistant --instance main
scripts/addon.sh access home-assistant --instance main write
scripts/addon.sh access home-assistant --instance main read
```

`check` stores nothing. In a terminal, `access ... write` runs the check, shows the counts and asks first; `read` applies without a check, so you can lower access while Home Assistant is down. Don't change the level with `addon.sh configure --instance`: it stores the value without reloading Hermes, so the old tools stay until the next reload. See [Changing access](extending.md#changing-access).

## Several homes

Connect each under its own slug, such as `main` and `cabin`. Each becomes its own MCP server, `house-<slug>`, with its own URL, token and level, so say which home you mean. Hermes registers the servers on the dashboard (`default`) and WebUI (`browser`) profiles, never on `api-server`.

```bash
scripts/addon.sh connect home-assistant --instance cabin
scripts/addon.sh connect home-assistant --instance main --force
scripts/addon.sh disconnect home-assistant --instance cabin
```

`--force` replaces a connected home and asks for everything again. The `house-` prefix belongs to this add-on: the bootstrap removes any server under it that has no connected home, so don't name a server you add by hand `house-...`.

A cron job with no `enabled_toolsets` of its own gets no home. A job with its own list gets the homes it names, such as `house-main`. If that list names no MCP server and doesn't include `no_mcp`, the job gets every enabled server on its profile, homes included ([Cron fence](cron-fence.md)). A job that has a home has the same access as chat, so with write access it could open a garage. For routines such as locking up at night, use a Home Assistant automation.

## Addresses and certificates

Give the address alone, with `http` or `https`, and the port if it isn't the default: no path, query or user name. A trailing `/` is accepted.

- A `.local` name such as `homeassistant.local` may not resolve inside a container. Use the IP address, and give Home Assistant a fixed one in your router.
- For Home Assistant on the same computer as the stack, use `http://host.docker.internal:8123`.
- `https` needs a certificate the Hermes image trusts, such as one from Let's Encrypt or a Nabu Casa address. There is no setting for a private certificate authority or for skipping the check.
- `http` works, and is Home Assistant's default, but the token then crosses your network unencrypted.

## Errors

A failed check stores nothing.

| Error | Cause and fix |
|---|---|
| `bad_input` | The URL lacks `http://` or `https://`, has a path, query or user name, or the URL or token holds characters that can't be sent. Give the address alone, such as `http://192.0.2.10:8123` |
| `login_refused` | Home Assistant refused the token. Create a new long-lived access token and paste all of it |
| `admin_token` | The token belongs to an administrator. Make a user that isn't one, and create the token as that user |
| `old_version` | Home Assistant is older than 2026.12.2. Update it |
| `no_mcp` | Add the Model Context Protocol Server integration under **Settings > Devices & services** |
| `no_access` | Home Assistant denied the request. If you turned on IP banning, look for this computer's address in `ip_bans.yaml` |
| `server_unreachable` | Nothing answered at the URL, or it redirected. Check the address, and use the IP address in place of a `.local` name |
| `certificate_untrusted` | Use a certificate from a public authority |
| `timeout` | Home Assistant didn't answer in time. Check that it is up and reachable from this computer |
| `check_failed` | Home Assistant answered something the check can't use, such as a status or reply it didn't expect. The message says which |
| `exists` | That slug is already connected. Choose another, or add `--force` |

A home with nothing exposed still connects, and the message after `Connected.` says to choose what to expose under **Settings > Voice assistants > Expose**.

## Security

The model gets only the tools for a home's level, `api-server` gets none, and a non-administrator's token can't change Home Assistant's settings or users.

**Read-only is not enforced by Home Assistant.** It has no read-only token you can make in its UI, and a normal user's token reaches every entity through the REST API, exposed or not. The token is in the `hermes` container: in `data/hermes/.env` and in the `browser` profile's `.env`, as `HOUSE_<SLUG>_TOKEN`. The agent's shell runs in `hermes-worker`, which has no secrets, but `browser_exec` code runs in `hermes`, and so does the shell with `HERMES_TERMINAL_BACKEND=local`. A web page that got the agent to run code there could unlock a door, even in a home connected read-only. Any code that runs in `hermes` can use the token to control devices, whatever the home's level.

What you expose later reaches the agent with no new question, and over `http` the token crosses the network unencrypted.

The stack also keeps the token in `data/addons/home-assistant/secrets/<slug>.token`, beside the home's settings in `instances/<slug>.json`. Treat `data/` like a password store. Deleting the token in Home Assistant ends its access.

Names and states of your devices are text from outside the stack, and reach the model marked as untrusted tool results, as other add-ons' results do. Script names and descriptions also arrive as tool definitions, which aren't marked.

## Trying it on your home

The check's requests and Hermes' registration of the tools were tried against Home Assistant 2026.12.3 in a throwaway container with made-up entities. Nothing has been tried against a home with real devices, and Podman and Linux are untested. To try yours without giving write access, connect, answer `n`, then ask the agent about something you exposed.
