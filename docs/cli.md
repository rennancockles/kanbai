# CLI reference

Every board operation is a `kanbai` subcommand. Run `kanbai --help` for the full list, or
`kanbai <command> --help` for a command's options.

!!! tip "Machine-readable output"
    The read-only commands (`add`, `list`, `next`, `show`, `edit`, `sort`) accept `--json`,
    which prints structured JSON that's easy for an agent — or a script — to parse.

## Overview

| Command | Description |
|---------|-------------|
| [`--version`](#-version) | Print the installed kanbai version and exit. |
| [`init`](#init) | Scaffold `.kanbai/` and install the Claude Code integration. |
| [`add`](#add) | Create a card (defaults to the backlog). |
| [`list`](#list) | Show the board, a single column, or the archive. |
| [`next`](#next) | Print the next actionable card in the sprint. |
| [`show`](#show) | Show the full details of a card. |
| [`move`](#move) | Move a card to a column. |
| [`start`](#start) | Move a card to `doing`. |
| [`review`](#review) | Finish a card into `review`. |
| [`done`](#done) | Approve a card into `done`. |
| [`edit`](#edit) | Update fields on a card. |
| [`sort`](#sort) | Sort a column and persist the order. |
| [`archive`](#archive) / [`restore`](#restore) | Archive / restore a card. |
| [`rm`](#rm) | Delete a card permanently. |
| [`close-sprint`](#close-sprint) | Archive done cards, close out the current sprint. |
| [`ui`](#ui) | Serve the local web UI. |
| [`hub`](#hub) | Serve or manage the multi-board hub. |
| [`hosted`](#hosted) | Connect a board to a hosted [kanbai_server](hosted.md): `connect`, `login`, `push`, `pull`, `clone`, `diff`, `enable`/`disable`, `status`. |

---

## --version

Print the installed kanbai version and exit. Works without a `.kanbai/` board present.

```bash
kanbai --version
```

## init

Scaffold a `.kanbai/` board in the current directory and install the
[Claude Code integration](claude-code.md). Safe to re-run — it only creates what's missing and never
overwrites what is already there.
This also merges a [`Notification` hook](claude-code.md#notified-when-claude-needs-you) into
`.claude/settings.json` (pointed at the hidden `notify-hook` command), without touching any
other keys or hooks already there.

Inside a git repository it also adds `.kanbai/` to the project's `.gitignore` (creating the file
if needed, never duplicating the line), so the board isn't committed by accident. Pass
`--no-gitignore` if you want the board versioned with your code.

```bash
kanbai init                      # scaffold in the current directory
kanbai init --name my-project    # set the board name in config.toml
kanbai init --update             # refresh the Claude rule and skills; keeps config.toml and cards
kanbai init --force              # reset everything init generates (see below)
kanbai init --no-gitignore       # don't touch .gitignore (version the board in git)
```

- **`--update`** brings the Claude rules (`.claude/rules/kanbai.md` and `kanbai-tickets.md`) and the `kanbai-*` skills of an
  existing board up to the installed kanbai version, and adds any missing entries to
  `.claude/settings.json`. It leaves `config.toml` and your cards alone — run it after upgrading
  kanbai. It lists the files it updated; nothing is listed when everything is already current.
- **`--force`** is a reset, like `git reset --hard`: it rewrites everything `init` generates —
  `config.toml` goes back to the defaults (your board name, WIP limits, types, notifications and
  any [hosted connection](hosted.md), token included, are lost) and the rule and skills are
  replaced. **Your cards are never touched.** If you only want newer rules and skills, use
  `--update`.
- `--force` and `--update` can't be combined, and `--name` only applies when the board is
  created.

## add

Create a card. New cards land in the **backlog** unless you target another column with `-c`.

```bash
kanbai add "Build the login screen"
kanbai add "Fix the flaky test" -p high -t bug -l ci
kanbai add "Sprint task now" -c todo
kanbai add "Depends on 001" --dep 001
kanbai add "Ship the release" -v v1.2.0
```

| Option | Description |
|--------|-------------|
| `-d`, `--desc` | Card description / body. |
| `-p`, `--priority` | `low`, `medium`, or `high`. |
| `-t`, `--type` | Card [type](concepts.md#card-type) (must be one of the board's configured types). |
| `-v`, `--version` | Release version (free-form, e.g. `v1.2.0`). |
| `-c`, `--column` | Target column (default: `backlog`). |
| `-l`, `--label` | Add a label (repeatable). |
| `--dep` | Id of a blocking card (repeatable). |
| `-a`, `--assignee` | Assignee. |
| `-n`, `--notice` | [Notice](concepts.md#card-notice) to pass on once the card is done. |
| `-g`, `--group` | Group the card belongs to (free text, e.g. `auth`; see [Card fields](concepts.md#cards)). |
| `-s`, `--source` | Where the request came from (free text: an email, a Teams thread, a URL...; see [Card fields](concepts.md#cards)). |
| `-T`, `--ticket` | The card's ticket in an external tracker (a Jira key or URL; not the same as `--source`). |
| `-b`, `--block` | Start the card blocked by this pending item (see [Card fields](concepts.md#cards)). |
| `--json` | Emit the created card as JSON. |

## list

Show the whole board, a single column, or the archive.

```bash
kanbai list              # the whole board
kanbai list todo         # only the sprint column
kanbai list archive      # archived cards
kanbai list --type bug   # only cards of a given type, in any column filter above
kanbai list -g auth      # only cards in the "auth" group
kanbai list -T PROJ-123  # only cards linked to a ticket (key or URL), in the board or the archive
kanbai list --json       # machine-readable board
```

`--ticket` / `-T` matches the card's [`ticket`](concepts.md#cards) by its key, so `PROJ-123` also finds
a card whose ticket is `https://jira.example.com/browse/PROJ-123` (and never `PROJ-1234`); a ticket without a
key is compared as text, ignoring case. Several cards can share one ticket, and it combines with a column
(`kanbai list todo -T PROJ-123`, `kanbai list archive -T PROJ-123`) and with `--type` and `--group`.

## next

Print the next actionable card in the **sprint** (`todo`), respecting order and skipping
[blocked](concepts.md#dependencies) cards. Prints nothing actionable (or `null` with
`--json`) when the sprint is empty or fully blocked.

```bash
kanbai next
kanbai next --json
```

## show

Show a card's full details, including its body / acceptance criteria.

```bash
kanbai show 001
kanbai show 001 --json
```

## move

Move a card to any column.

```bash
kanbai move 001 todo         # plan a backlog card into the sprint
kanbai move 001 done
```

## start

Shortcut to move a card into the in-progress column (`doing`).

```bash
kanbai start 001
```

## review

Finish a card: move it to `review` to **await approval**. This is the agent's last step on a
card — it does **not** approve. Sends a [notification](web-ui.md#notifications) that the
card is ready for you (or, on boards with no `review` column, that same notification fires
on `done` instead).

```bash
kanbai review 001
```

## done

Approve a card into `done`. This is the **human** step. Sends the same
[notification](web-ui.md#notifications) as `review` on boards with no `review` column, and
notifies separately if this move leaves the sprint with no actionable card left.

```bash
kanbai done 001
```

If the card has a [notice](concepts.md#card-notice) still to pass on, `done` also prints it in
a "notice pending" panel (to stderr under `--json`) and pushes it through the configured
[notification channels](web-ui.md#notifications). The same happens for `kanbai review` on
boards where it lands straight in `done`, and for `kanbai move <id> done`.

## edit

Update fields on a card. Only the options you pass change.

```bash
kanbai edit 001 --title "New title"
kanbai edit 001 -p high -l backend -l urgent
kanbai edit 001 -t feature              # change the card type
kanbai edit 001 --dep 002 --dep 003     # replace the blocking ids
```

| Option | Description |
|--------|-------------|
| `--title` | New title. |
| `-d`, `--desc` | New description / body. |
| `-p`, `--priority` | New priority. |
| `-t`, `--type` | New type (must be one of the board's configured types; pass an empty string to clear it). |
| `-v`, `--version` | New release version (pass an empty string to clear it). |
| `-l`, `--label` | Replace labels. |
| `--dep` | Replace blocking card ids. |
| `-a`, `--assignee` | New assignee. |
| `--order` | New in-column order. |
| `-n`, `--notice` | New [notice](concepts.md#card-notice) (pass an empty string to clear it). Changing it marks it pending again. |
| `--notice-sent` / `--no-notice-sent` | Mark the notice as passed on, or pending again. |
| `-g`, `--group` | New group (pass an empty string to clear it). |
| `-s`, `--source` | New source (pass an empty string to clear it). |
| `-T`, `--ticket` | New ticket (pass an empty string to clear it). |
| `-b`, `--block` | Mark the card blocked by this pending item (replaces the reason). `kanbai next` skips blocked cards. |
| `--unblock` | Clear the blocked mark. Cannot be combined with `--block`. |

## sort

Sort a column by a field and **persist** the new order to disk.

```bash
kanbai sort backlog --by priority --desc   # highest priority first
kanbai sort backlog --by title             # alphabetical
kanbai sort backlog --by type              # group by card type
```

| Option | Description |
|--------|-------------|
| `--by` | Sort key: `id`, `priority`, `type`, or `title` (default `id`). |
| `--desc` | Sort descending. |
| `--json` | Emit the sorted column as JSON. |

!!! note "Ascending vs. descending priority"
    Ascending (`↑`) reads `low → medium → high` — consistent with `id` and `title`. Use
    `--desc` to put the **highest** priority first.

## archive

Archive a card — move it off the board into `.kanbai/archive/`, remembering the column it came
from.

```bash
kanbai archive 001
```

## restore

Restore an archived card to the column it was archived from (or the backlog).

```bash
kanbai restore 001
```

## rm

Delete a card **permanently**.

```bash
kanbai rm 001
```

## close-sprint

Close the current sprint: archive all `done` cards, and optionally reset the active columns
(`todo`/`doing`/`review`) back to the backlog. Optionally stamp every archived card with a
release `--version`. Refuses to run (no changes made) while any card is still in `review`.

```bash
kanbai close-sprint --yes                          # archive done cards
kanbai close-sprint --to-backlog --yes             # also reset active columns to the backlog
kanbai close-sprint --version v1.2.0 --yes         # stamp archived cards with a release version
```

## ui

Serve the board in a local [web UI](web-ui.md) (needs the [`ui` extra](installation.md#the-web-ui-extra)).

```bash
kanbai ui                    # serve and open the browser
kanbai ui --port 9000 --no-browser
kanbai ui --reload           # auto-restart on code changes (development)
kanbai ui --poll             # for sandboxes/containers without OS file events
```

## hub

Serve or manage the [multi-board hub](hub.md).

```bash
kanbai hub add ~/projects/api        # register a board (named after its config.toml)
kanbai hub list                      # show registered boards
kanbai hub remove api                # unregister a board
kanbai hub                           # serve all registered boards on one port

# or run it as a background daemon instead of blocking the terminal:
kanbai hub start --port 8000         # start it, detached
kanbai hub status                    # check whether it's running
kanbai hub logs -f                   # follow its log
kanbai hub stop                      # stop it
kanbai hub start --persist           # macOS: also start it again at login, until `hub stop`
```

## hosted

Keep a board in step with a hosted `kanbai_server`. A project is *connected* once `config.toml`
has a `[server]` section; `connect` writes it, and every other `hosted` command needs it (without
one they tell you to run `kanbai hosted connect`). Once connected, the **local `.kanbai/` files
stay the source of truth**: `list`, `show`, `next` and the like read them (so they work offline),
and every command that changes a card (`add`, `move`/`start`/`review`/`done`, `edit`, `archive`,
`restore`, `rm`, `close-sprint`, `sort`) is applied locally and then mirrored to the hosted board
card by card, keeping the same ids. Mirroring never makes a command fail: if the server is
unreachable, rejects the change, or its copy of a card is not what the local board expected (edited
in the browser, deleted…), the local change stands, you get a warning, and the project is marked
**out of sync** until you run `kanbai hosted push` (local wins) or `kanbai hosted pull` (server
wins). `hosted status` shows the pending drift. Only the fields a command changed are sent, so
other edits made on the host are not overwritten; a card id that is new locally but already used
on the host is never overwritten either. Notifications fire once, from this machine. `push` /
`pull` copy whole boards between the two, matching cards by id.

| Command | What it does |
|---------|--------------|
| `kanbai hosted connect` | Log in and save the connection (url, token, board id) in `config.toml`. `--board <id\|name>` connects to an existing hosted board, `--create` makes a new one from the local board; with neither you pick from a list (`0` = new board). Signs in with `--email` (password prompted for unless `--password` is given) or uses a [personal access token](hosted.md#sign-in-with-an-access-token): `--token <PAT>`, or `--token-env NAME` to read it from an environment variable and save only `${NAME}`. No cards move. |
| `kanbai hosted login` | Log in **once for every project** on a hosted server (tokens expire after about a day). Saves the token globally in `~/.kanbai/credentials.toml`, keyed by server URL; all projects connected to that server use it, taking precedence over the `token` in their `[server]` section. Run it from any directory with `--url`, or inside a connected project to use its server (that project's saved token is renewed too; url, board id and the enable/disable state are untouched). Takes `--email` / `--password`, or a [personal access token](hosted.md#sign-in-with-an-access-token) with `--token <PAT>` or `--token-env NAME` (saves `${NAME}`, not the token, so one `export` serves every project); the token is checked against the server first and nothing is saved if it is rejected. Commands that hit an expired or revoked token fail with a 401 that points here. |
| `kanbai hosted push` | **Local wins.** Send the local cards to the hosted board, created with their local ids. Shows what will change and asks to confirm first (`--yes` skips both). |
| `kanbai hosted pull` | **Server wins.** Make the local files match the hosted board. Shows what will change and asks to confirm first (`--yes` skips both). |
| `kanbai hosted clone` | Create a local board here from a hosted one (its config and cards) and connect it. The one command that connects by itself, since there is no project yet. Takes `--url`, `--email`, `--password`, `--token`, `--token-env` and `--board` like `connect`. |
| `kanbai hosted diff` | Compare local and hosted, read-only. Exits `0` when in sync, `1` otherwise; `--json` for scripts. |
| `kanbai hosted disable` | Stop mirroring but keep the saved connection (`enabled = false` in `[server]`). Every other `kanbai` command (`add`, `move`, `list`…) then works on the local `.kanbai/` files only and never touches the network. `push` / `pull` / `diff` are unaffected. |
| `kanbai hosted enable` | Mirror changes to the hosted board again. Nothing is synced automatically. |
| `kanbai hosted status` | Show whether the project is connected, whether mirroring is enabled and whether it is out of sync (with the reasons). |

Options shared by `push`, `pull` and `diff` (and `clone`):

- `--archived` — also sync (or compare) archived cards that exist on one side only. By default a
  card is archived or restored to match when it exists on **both** sides (a sprint card you
  archived locally is archived on the server by `push`; `pull` does the reverse), but an
  archived card that exists on one side only is never created, overwritten or deleted.
- `--delete` (`push`, `pull`) — remove cards that exist only on the receiving side. Without it
  they are kept.
- `--yes` / `-y` (`push`, `pull`) — apply right away. Without it, `push` and `pull` first show
  what is about to change on the receiving side — cards to create, update (field by field, as
  `old -> new`) and delete, plus the settings with `--settings` — and ask `Apply these changes?`
  (default no). Declining changes nothing and exits `0`. When nothing would change there is no
  question. Without a terminal (a pipe, CI) there is nobody to ask, so it prints the preview and
  exits `1` asking for `--yes`.
- `--settings` (`push`, `pull`) — also sync the board settings in `config.toml`: name, category,
  default priority, card types and their colors, WIP limits, `bypass_review` and the
  notification settings. The columns are never synced (renaming or removing one would strand
  its cards). `push --settings` overwrites the hosted settings with the local ones (the hub
  groups boards by category, so this is how a category change reaches it); `pull --settings`
  does the reverse and rewrites `config.toml` from the hosted values, keeping the `[server]`
  connection but not comments in the file. Settings can also be edited on the hosted board
  itself, from the hub's **Settings** button. The server needs to be recent enough to accept
  settings updates.
- `--all` (`push`, `pull`, `diff`) — run on every board of the [hub registry](hub.md) instead of
  the current project, from any directory. Boards without a `[server]` connection are
  *skipped*; a board that fails (network, expired token…) is reported without stopping the
  others. When a server is unreachable (network error, timeout, or a VPN/firewall/proxy block
  page instead of the kanbai API), the remaining boards on that same server are *skipped*
  rather than each waiting out the timeout. One table lists each board as `ok` / `differs` / `failed` / `skipped`, and the exit code
  is `1` if any board failed (for `diff`, also if any differs). Without `--yes`,
  `push --all` and `pull --all` preview every board that would change and ask once. `diff --all --json`
  emits one `{board, status, message}` object per board. The `enabled` flag is ignored, as with
  the single-board commands.

```bash
# link this project to a new hosted board, then send everything
kanbai hosted connect --url https://kanbai.example.com --email me@example.com --create
kanbai hosted push                       # shows what will change, asks to confirm
kanbai hosted push --yes                 # ...or applies at once (scripts, CI)
kanbai hosted push --archived            # include archived cards
kanbai hosted push --delete              # also remove hosted cards that no longer exist locally
kanbai hosted push --settings            # also send the board settings (category, types, WIP...)

# on another machine
mkdir myproject && cd myproject
kanbai hosted clone --url https://kanbai.example.com --email me@example.com
kanbai hosted pull                       # bring in changes made elsewhere
kanbai hosted diff                       # what differs?

# or link an existing local board to an existing hosted one
kanbai hosted connect --url https://kanbai.example.com --email me@example.com --board "My board"
kanbai hosted pull
```

### Working offline (e.g. behind a VPN)

`disable` / `enable` only choose where day-to-day commands act (local files or the hosted board); `push`, `pull` and `diff` always talk to the server. If it is unreachable, disable hosted mode, keep working locally, and sync later:

```bash
kanbai hosted disable        # changes now stay local (no mirroring)
kanbai add "…" && kanbai start 12 && kanbai review 12
# …later, when the server is reachable again
kanbai hosted diff           # what changed meanwhile?
kanbai hosted push           # local wins (or `pull` for server wins)
kanbai hosted push --all     # ...or sync every board of the hub at once
kanbai hosted enable         # mirror changes to the hosted board again
```

This replaces the earlier `hosted publish` / `hosted download` commands and the `sync` group.
