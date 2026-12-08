# Host scripts: slug error text and the `command_failed` line

Landed on main at 7b9cb37, a7b7073 and 0f86b8d, 2026-12-08. Unreleased: the
first tag after v0.3.21 ships it. Both changes are in `CHANGELOG.md` under
Unreleased.

## `bad_slug` message text

`crm.sh`, `budget.sh`, `todo.sh` and `vault.sh` word a refused slug the same
way, giving the whole rule: `slug 'X' must be a lowercase letter followed by at
most 30 of a-z, 0-9 and -`, or `--slug must be ...` when no slug was given.
Before there were four wordings, some without the leading-letter and length
limits. The error name, `step`, exit status 2 and line shape are unchanged, so
only a reader that matches on the message text needs to change.

## An error line where a run used to end with none

A `--json` run where a command failed before the `done` or `error` line used to
exit with no line on stdout. Two examples are the `mkdir -p` of `todo.sh
prepare`'s files folder and of `budget.sh connect`'s secrets folder. This
applies to every host script that prints `--json` lines except `addon.sh`,
which already ended such runs with its own line: `env.sh`, `backup.sh`,
`upgrade.sh`, `sessions.sh`, `credentials.sh`, `coding-root.sh`, `budget.sh`,
`crm.sh`, `todo.sh` and `vault.sh`. Such a run now ends with one line:

```json
{"phase":"error","error":"command_failed","step":"S or null","message":"failed with status 1: mkdir -p \"$sdir\"","logTail":[]}
```

The message names the failed command as the script's source writes it, with
variables unexpanded, so no value from the run is in it. `step` is the step in
progress, or `null`. The exit status stays that command's own (usually 1), not
the 4 that `docs/extending.md` gives `command_failed`. A plain `exit N` with no
line gives the message `exited with status N`.

What a reader has to change:

- A reader that treats "exited with no `done` or `error` line" as a crash and
  reports the stderr tail gets an `error` line for these runs instead.
  `logTail` is empty, because the script can't read back its own stderr. The
  failed command's own message (`mkdir: ...: Permission denied`, say) is still
  the last stderr line, so fill an empty `logTail` from the stderr you
  collect.
- `vault.sh add` and `remove` turn SIGINT and SIGTERM into `exit 130`, so a
  cancelled or timed-out `add --json` or `remove --json` now ends with
  `command_failed`, `exited with status 130`, and exit 130, after its rollback
  runs. Before it ended with no line. In the other scripts, and in `vault.sh`
  outside those two commands, a signal still ends the run with no line.
- A run that already printed its `done` or `error` line gets no second line,
  even if a later command fails.

`env.sh set` and `unset` with the wrong number of arguments and `--json` now
print a `bad_input` line, exit 2 as before, where they printed only the usage
text on stderr.
