# agentplay

**See what your coding agent actually did. Replay sessions as a map and a timeline: what it read, what it edited, what failed, and what it shipped. Local, open source, with deep replay for Claude Code and main-session replay for Codex, Cursor, Copilot, OpenCode, Kiro, Antigravity, Zed, WorkBuddy, ZCode, Trae and Qoder (depth varies by agent — see [Supported agents](#supported-agents)).**

```bash
uvx agentplay
```

That one command finds the agent sessions already on your machine, builds a redacted replay of each one, and opens a local viewer. No account and no API key are required, and your session data never leaves your machine. Email signup in the viewer is **off by default** and makes no network call unless you explicitly opt in (see [Privacy](#privacy)); `DO_NOT_TRACK=1` or `AGENTPLAY_NO_NETWORK=1` keeps it off even after opting in.

![The session explorer replaying a Claude Code session: a radial map of every file, tool, MCP server, subagent and model the session touched, the replay timeline underneath, and details on the right](docs/images/explorer-light.png)

<sub>Screenshot of the bundled demo session (synthetic data). Dark mode: [docs/images/explorer-dark.png](docs/images/explorer-dark.png).</sub>

---

## Contents

- [Why this exists](#why-this-exists)
- [Install](#install)
- [Using the viewer](#using-the-viewer)
- [Supported agents](#supported-agents)
- [Privacy](#privacy)
- [Command reference](#command-reference)
- [The session map format](#the-session-map-format)
- [How it works](#how-it-works)
- [Configuration](#configuration)
- [Development](#development)
- [Contributing](#contributing)
- [Known limitations](#known-limitations)
- [License and credits](#license-and-credits)

## Why this exists

Your agent's transcripts already record what it did: which files it read before editing, which commands it retried, which MCP servers failed, where the context window filled up, and which subagents came back empty. That data sits in `~/.claude`, `~/.codex`, `~/.cursor` and similar folders, and almost nobody looks at it.

agentplay makes that data readable. Every session becomes a map of everything it touched and a timeline you can play back, so you can answer questions like:

- What did the agent read before it edited this file, and what did it never open?
- Which commands failed, and how many times did it retry the same one?
- Where did the context window fill up, and what did the subagents bring back?
- Which PRs, commits and tickets did the session produce?

## Install

You need Python 3.11 or newer. agentplay has **no runtime dependencies** beyond the standard library.

```bash
uvx agentplay                 # run without installing (uv: https://docs.astral.sh/uv/)
pipx run agentplay            # same, with pipx
pip install agentplay         # or install it into an environment
```

**Setting up with a coding agent?** Point it at [`install.md`](install.md): step-by-step instructions written for an agent, covering every option above and how to check the viewer is up.

<details>
<summary>From source</summary>

```bash
git clone https://github.com/Entelligence-AI/agentplay
cd agentplay
make setup        # python venv + viewer node_modules
make viewer       # build the web viewer and copy it into the Python package
make run          # agentplay view, from the checkout
```

</details>

<details>
<summary>Windows</summary>

The default session folders (`C:\Users\<you>\.claude`, `.codex`, and so on) are found automatically; no path configuration is needed.

`make` works under Git Bash or MSYS2 (it uses `python\.venv\Scripts\python.exe` on Windows) and in WSL. Without `make`, run the equivalent steps in PowerShell:

```powershell
git clone https://github.com/Entelligence-AI/agentplay
cd agentplay
uv venv python\.venv
uv pip install --python python\.venv\Scripts\python.exe -e "python[dev]" jsonschema coverage
cd viewer
corepack pnpm install --frozen-lockfile
corepack pnpm run build:bundled
cd ..\python
.venv\Scripts\agentplay view
```

The viewer needs the pnpm version pinned in `viewer/package.json` (10.x). An older pnpm, such as 8, rejects the lockfile. `corepack pnpm ...` (as above) runs the pinned version without changing your global pnpm.

</details>

To try the viewer on its own, run `pnpm dev` in `viewer/`; it loads three synthetic demo sessions. You can also drag any `agentplay/v1` file onto the page.

## Using the viewer

```bash
agentplay            # same as `agentplay view`
```

```
Found 412 sessions  claude-code 301 · codex 88 · cursor 23
Built 412 new, 0 unchanged, 0 skipped in 9.4s. Nothing left this machine.
Viewer → http://127.0.0.1:7317/   (Ctrl+C to stop)
```

<sub>Illustrative counts. Builds are incremental, so later runs only rebuild sessions whose transcript changed (within freshness checks).</sub>

The default `agentplay` (`view`) command starts the server and opens the viewer **first**, then runs the build in a background thread. While it scans, `/api/status` exposes a read-only `build` progress object (`running`, `found`, `built`, `unchanged`, `skipped`, `failed`, `error`); the viewer polls it, shows live scan progress (or a failure reason) on an empty list, and refreshes the session list and map batches automatically when the scan finishes — no manual F5 needed. When the scan ends the terminal prints `Scan done: ... in <s>s.` (or `Scan failed: ...` on stderr if the scan itself failed). If `webbrowser.open` cannot open a browser (or `SSH_CONNECTION`/`SSH_TTY` is set), the CLI also prints a manual URL and an `ssh -L <port>:127.0.0.1:<port> <ssh-host>` forwarding command. To open the viewer with maps already built (the order shown above), run `agentplay build` first and then `agentplay view --no-build`. If port 7317 is busy the server automatically binds a free port and prints `Port 7317 is busy; using <port> instead`; you can also pass `--port 0` to always request an OS-assigned free port and use the URL printed on stdout.

In the viewer:

- **The map** is a radial tree of what the session touched: repos, directories and files (seen, read or edited), MCP servers and their tools, skills, subagents (Claude Code), web hosts, error sources and error classes, models, and the outputs it produced (commits, PRs, tickets). Shell commands and other tool calls appear on the timeline and in event details rather than as separate radial nodes.
- **The timeline** plays the session back at 1x, 4x or 16x. Scrub it, or switch between step axis and wall-clock time. It has Tasks, Events, Main agent, plus toggleable Context and Subagents lanes. Category chips (prompts, errors, delays, outputs, edits, exploration, MCP, skills, tools, model, cost, tokens) highlight matching points on the Events bar. Compaction markers are drawn on the Context lane (turn on the Context toggle to see them).
- **Keyboard:** Space plays and pauses. Arrow keys step, Shift steps by 10. `E`, `X`, `D`, `O`, `R` and `C` jump to the next edit, error, delay, output, retry or compaction. Letter shortcuts still work right after clicking a row, chip or button that leaves focus on a button/link; only Space, Enter and arrow keys are left to focused buttons/links for their own activation/navigation. All shortcuts are ignored in inputs, textareas, selects and contenteditable fields.
- **Scopes:** pick a task, a model, or a single subagent ("agent lens"). The whole explorer re-scopes to it.
- **Tasks:** a session is split into tasks, usually one per prompt you gave it, each labelled with the start of that prompt. Labels live only in your local index, are added when the viewer loads a session, and are never written into a map (see [Privacy](#privacy)).
- **Errors:** the Errors tab lists every error in the session, grouped by class and ranked by the longest run of the same failing group. Click a row to seek the replay to it. In the Event inspector, a retry's `retry` detail row jumps back to the first failure (and if that failure fell outside the current task/model scope, a `Jump to first failure ... (clear scope)` button clears scope and jumps to it). In Insights → Review, the compaction count jumps to the next compaction, and clicking the blind-edit count expands the list of blind-edit events (file and moment) so you can seek directly to any of them. Error, PR and compaction badges also appear on session rows in the sidebar list; the session header itself shows the agent badge, outcome pill, PR links menu and scope filters.

Scopes, filters, timeline axis and panels are stored in the URL, so a link to that view can be reopened by someone running the viewer on the same data. `?session=` deep links resolve the exact session id through the batch API even beyond the first loaded page of 50 rows, and show `Map not available` for an unknown id rather than opening another session. The Event panel's **Copy link to this moment** button copies a URL with the event's whole-session `seq` in `at`; opening it seeks to that moment and then removes `at` from the address bar so later seeks are not undone. Opening or dropping a file marks the URL with `src=files`; after a page refresh (when tab-only file contents are gone) a banner asks you to re-select the map file and does not silently open an unrelated local session. Remaining persistence caveats are in [Known limitations](#known-limitations).

## Supported agents

The IDs accepted by `--agents` (comma-separated) are `claude-code`, `codex`, `cursor`, `copilot`, `copilot-vscode`, `opencode`, `kiro`, `antigravity`, `zed`, `workbuddy`, `zcode`, `trae` and `qoder`, in the row order below.

| Agent | Reads from (defaults) | Subagent lanes | Tokens | Notes |
|---|---|---|---|---|
| **Claude Code** | `~/.claude/projects/**/*.jsonl` and `…/subagents/agent-*.jsonl` | yes | per request | Highest fidelity: read straight from the JSONL, including hooks, compactions, stop reasons and latency |
| **Codex** (CLI, IDE) | `~/.codex/sessions/**/*.jsonl` | main lane only | per turn | |
| **Cursor** (agent CLI and IDE composer) | `~/.cursor` agent transcripts, `~/.cursor/chats/*/*/store.db`, IDE `state.vscdb` | main lane only | not recorded, see limitations | SQLite stores are copied and decoded locally, read-only |
| **GitHub Copilot CLI** | `~/.copilot/session-state/**` | main lane only | per turn | |
| **GitHub Copilot in VS Code** | VS Code `User/workspaceStorage/*/chatSessions` | main lane only | per turn, where recorded | Code, Code Insiders, VSCodium |
| **OpenCode** | `~/.local/share/opencode/opencode.db` | main lane only | per turn | SQLite, decoded locally |
| **Kiro** | `~/.kiro/sessions/*/*` | main lane only (sub-executions merged) | not recorded (credits recorded internally, not shown in maps) | Sub-executions merged into the session; models are often absent |
| **Antigravity** (Google) | `~/.gemini/antigravity*/brain/*/.system_generated/logs/transcript.jsonl` | main lane only | not recorded | `transcript_full.jsonl` preferred when present (untruncated); editor, `agy` CLI and IDE roots all scanned |
| **Zed** (Agent Panel) | Zed data dir `conversations/*.json` + `threads/*.json` | main lane only | not recorded | One JSON document per conversation, read in place |
| **WorkBuddy** | `~/.workbuddy/projects/**/*.jsonl` (also `~/.workbuddy-ai`) | main lane only | not recorded | OpenAI-Responses-style records |
| **ZCode** | `~/.zcode/cli/rollout/model-io-*.jsonl` (+ its `slim/` mirrors) | main lane only | per request | `request.messages` is a tail window, so turns split on `turnId`; a `slim/` copy is used only when its full rollout has been pruned. Subagent rollout files (`sess_subagent_...`, including slim copies) are skipped as `subagent_component` and never listed as top-level sessions |
| **Trae** | Trae `User/workspaceStorage/*/state.vscdb` (`memento/icube-ai-agent-storage`) | main lane only | not recorded | Decoded locally; the SQLCipher `ModularData/ai-agent/database.db` is not readable offline. Readable memento data holds plan items only, which are currently mapped as done-looking calls — treat Trae maps as unverified plan previews, not execution history. Default `build`/`view` runs skip Trae unless you pass `--agents trae` explicitly |
| **Qoder** (CLI + IDE) | `~/.qoder/projects/**/*.jsonl` + IDE `SharedClientCache/cli/projects/*.jsonl` | main lane only | not recorded | `-session.json` sidecars help identify sessions and provide cwd (their `title` is not used for the session title yet); flat IDE layout supported |

Only Claude Code currently gets full-fidelity replay. Codex provides main-lane replay with per-turn tokens. For the remaining parsers, expect **experimental / varying fidelity** until cross-agent map projection catches up (error classes, request-level failures and `outcome` labels are less reliable outside Claude Code today; see [Known limitations](#known-limitations)).

"Main lane only" means subagent work is not shown in separate lanes on the map — what happens to subagent records differs by agent: Claude Code reads child transcripts into subagent lanes; Kiro merges sub-executions into the main turn; Cursor and WorkBuddy skip `subagents/` transcript files and Copilot CLI does not emit `subagent.*` events (child tool calls are omitted rather than folded into main); ZCode skips `sess_subagent_` rollout files so they never appear as separate top-level sessions.

Run `agentplay agents` to see which folders exist on your machine (a filled dot means the folder exists, not that it contains mappable sessions). Most locations can be overridden (see [Configuration](#configuration)); when `AGENTPLAY_CURSOR_HOMES` is explicitly set, Cursor IDE composer decoding also looks for `state.vscdb` only in those custom locations and does not read the default global IDE database. A parser for another agent is the most useful contribution you can make; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Privacy

agentplay was designed so that you can show a map to someone else without worrying about what is in it.

**Your session data never leaves your machine.** There is no usage telemetry, no update check and no upload of sessions or maps. The viewer is served from `127.0.0.1` and loads no remote fonts or scripts. It shows a few links to Entelligence (a banner, the welcome card, sample-review and "fix now" blocks); they open only when you click them, carry only a tag naming where you clicked (`?src=agentplay-viewer&from=banner`) and nothing from your sessions, and the viewer fetches nothing from them on its own. Cursor's billed-usage lookup, which would call Cursor's API with your stored token, is deliberately disabled.

**Email signup is off by default (opt-in only).** With no signup environment variables set, the local server reports `enabled: false`, the viewer never shows the welcome email card, and the server refuses a signup `POST` with `403 signup_disabled` without contacting anyone. You can opt in explicitly by setting `AGENTPLAY_SIGNUP_OPT_IN=1` (or `true`/`yes`/`on`) to use the built-in endpoint, or by setting `AGENTPLAY_SIGNUP_URL` to a specific endpoint URL (setting it non-empty also counts as opt-in, useful for self-hosting or testing). Only when enabled and you submit an email does agentplay send the event (`signup`, or later `disconnect`), that email, a random install id (kept in `~/.agentplay/account.json`), its version number and the time — never session data, paths or repo names. The card includes a privacy link (`PRIVACY_POLICY_URL` in `entelligence.ts`). All network code is in one file, [`account.py`](python/src/agentplay/account.py); `grep -rn urllib.request python/src/` finds it and nothing else. Once enabled and signed up, "Continue without email" sends nothing, and you can disconnect from the top bar, which forgets the email locally and sends one delete request (not retried if unreachable). `DO_NOT_TRACK=1` or `AGENTPLAY_NO_NETWORK=1` always wins: it hides the card and blocks any sending even after opt-in. External compliance requirements before anyone enables signup by default in a public release are listed in [docs/signup-endpoint.md](docs/signup-endpoint.md).

**A map document never contains:**

- prompt text, assistant text, or reasoning;
- tool inputs or outputs, or file contents;
- command arguments. A shell command is recorded as its verb only (`git log`, `pytest`), never `git log --author=...`;
- subagent prompts or descriptions. Only their type and model are recorded;
- user message text. Only its length and counts of images and links are recorded.

**A map does contain:** repo names and remotes, repo-relative file paths (per path mode), tool, MCP server and skill names, subagent types, model names, web host names (which can include internal domains), hook names, PR and ticket numbers and URLs, commit identifiers, token counts, timings, error classes, and exit codes. Paths outside any repo collapse to coarse buckets such as `/tmp (scratch)`, `~/Downloads` or `outside-repo`. Review these before sharing a map publicly.

**Path modes** control how file paths are stored. Pass them with `--path-mode` on `build` or `view`:

| mode | `src/billing/invoice.py` becomes |
|---|---|
| `relative` (default) | `src/billing/invoice.py` |
| `dirs_only` | `src/billing/•a1b2c3` |
| `hashed` | every segment HMAC-SHA256'd with the key in `AGENTPLAY_HMAC_KEY` (falls back to `dirs_only` without one) |

Repo names and remotes are kept in every path mode, so a reader can tell which project a map is about. Remotes are reduced to repo slugs such as `org/repo` with scheme, credentials/userinfo, host and SCP-style `user@` prefixes stripped (including arbitrary scp hosts and ssh URLs with ports). `dirs_only` uses a 6-hex-character unsalted hash of each path: common filenames in known directories can be guessed by hashing candidates (see [docs/format.md](docs/format.md#redaction-contract)).

**Local-only extras.** The session list shows a title for each session: Claude Code's own title, or else the first 90 characters of your first prompt. Task labels in the viewer are the start of each prompt. Both live only in `~/.agentplay/index.json` (task labels are capped at 200 entries per session, 200 characters each, to bound index size), are never written into a map, and are only served to a viewer on the same machine; turn them off with `--no-titles`, which also clears what is already stored for the sessions that run sees. The flag is per run, not a saved preference, so a later build without it puts them back — that build re-reads those session files to recover the titles, which is why it takes longer than an ordinary incremental run. The session list is a replay list, so it hides sessions with no tool calls; `agentplay list` still lists them. Images you pasted into Claude Code prompts are read from the original transcript on demand by the local server, for a viewer on this machine only, and are never stored in a map, the index or an export. The same goes for the message and command of a failed hook: the map keeps which hook failed and what it ran after, and the viewer reads the text from the transcript only on this machine. Because that path comes from the local index, the server only reads transcripts under a Claude Code home (`~/.claude`, or the directories in `AGENTPLAY_CLAUDE_HOMES`); if Claude Code lives elsewhere, declare it there, or those images and hook details answer 404.

**Decoded caches.** For agents that keep sessions in a database (OpenCode, Cursor, Kiro, Trae) the decoder writes one NDJSON transcript per session under `~/.agentplay/cache/`. Those files contain the session text as the database holds it — the same content as the agent's own store, in the same place on this machine, written 0600 inside a 0700 directory. They exist so a second run does not decode the database again (OpenCode also keeps a WAL-aware `.agentplay-stamp.json` and a `.materialize.lock` cross-process lock so unchanged databases with complete caches skip re-copying and decode at most once across concurrent processes). Delete them with `agentplay cache clear --agent <name>` or `agentplay cache clear --all` (or inspect sizes with `agentplay cache status`) — these commands only touch `cache/` and never `maps/`, `index.json` or `account.json`; the next build recreates caches as needed.

**Sharing.** `agentplay export <session>` writes the stored map file as-is and tells you which repo names and how many paths it contains. A map never carries session titles, task prompt labels, pasted images or hook message text: a recipient sees generic session titles and `Prompt n` labels, and the local extras panels explain that original details stay on the recording machine.

To make a redacted copy **without** changing your local store or re-reading transcripts, pass `--path-mode` and/or `--strip-remote` directly to `export`:

```bash
# PowerShell: $env:AGENTPLAY_HMAC_KEY = "choose-a-private-key"
export AGENTPLAY_HMAC_KEY="choose-a-private-key"
agentplay export <session-id> --path-mode hashed --strip-remote -o share.json.gz
```

`export --path-mode` converts a `relative` map's stored file paths in memory into `dirs_only` or `hashed` (`hashed` without `AGENTPLAY_HMAC_KEY` falls back to `dirs_only`, as in `build`); converting a map already stored as `dirs_only`/`hashed` is refused with exit 2 rather than pretending to un-hash it. `--strip-remote` removes `repos[].remote` from the copy only (PR URLs are kept).

For public posts prefer `hashed` with a private key over `dirs_only` (guessable filenames), and still review the repo names, remotes, PR URLs and web hosts listed above. Command `verb` values only keep the program and subcommand (skipping value-taking options such as `-C`, `-n` or `--prefix`), never flag values — still review `repos[].remote`, PR URLs and web hosts as noted above.

The full contract, and the tests that enforce it, are described in [docs/format.md](docs/format.md#redaction-contract).

## Command reference

```
agentplay [view]      build maps and open the viewer (default command)
agentplay build       build maps for new or changed sessions
agentplay list        list built sessions
agentplay export      write one session's map to a .json or .json.gz file
agentplay import      add map files (a teammate's, another machine's) to your local store
agentplay agents      show which agents were found on this machine
agentplay reindex     rebuild the index from maps/ (use when list looks wrong)
agentplay cache       status or clear decoded transcript caches under cache/ only
```

| Flag | On | Meaning |
|---|---|---|
| `--since 30d` | build, view | only sessions changed in the window (`12h`, `2w`, `2026-09-01`) |
| `--agents claude-code,codex` | build, view | limit to these agents (all 13 IDs are listed under [Supported agents](#supported-agents); omitting `--agents` scans all except opt-in Trae preview) |
| `--rebuild` | build, view | rebuild even unchanged sessions |
| `--path-mode dirs_only` | build, view, export | on build/view: see [Privacy](#privacy); on export: redact file names only in the exported copy (from a `relative` map, never touches local store) |
| `--limit N` | build, view, list | newest N sessions |
| `--no-titles` | build, view | don't keep local titles, and clear any already stored |
| `--title "from a teammate"` | import | label an imported session in `list` |
| `--force` | import, reindex | `import`: replace a session that already exists (different content, or a map with no index row); `reindex`: rebuild even when `maps/` is empty and the index is not |
| `-o`, `--output PATH` | export | write the exported map to a specific path (`.json` or `.json.gz`; default `<session-id>.json.gz`) |
| `--strip-remote` | export | omit `repos[].remote` from the exported copy (local store untouched) |
| `--port 7317`, `--no-open`, `--no-build` | view | server options (default port `7317`; `--port 0` binds an OS-assigned free port and prints the actual URL) |
| `--json` | build, list, cache status, cache clear | machine-readable JSON on stdout (progress/logs/summaries go to stderr). `build` and `build --json` exit `1` when `failed > 0` (normal filtered skips with `failed == 0` still exit `0`); `list --json` dumps full local index rows including `taskTitles` (prompt snippets) and `sourcePath`, so do not forward it to public logs |
| `-v`, `--verbose` | top-level or any subcommand | debug logging on stderr and full failed-session details in `build` (without `-v`, `build` prints at most the first 3 error summaries to stderr plus a hint to use `-v`; stdout stays clean for JSON) |
| `--version` | top-level | print the `agentplay` version and exit |

### Importing a map

An import never replaces an existing session silently. If the file carries a
`session.id` you already have, agentplay compares the content:

- **same content** → the map is not rewritten. If the index lost its row for it, the
  row is restored and reported on stderr, so `list` shows the session again (a
  `--title` still updates the label);
- **different content** → `exit 1` with `already exists with different content`.
  Add `--force` to replace it; the replacement is reported on stderr together with
  the old and new content hash;
- **a map on disk with no index row** (for example after an interrupted write) is
  still treated as an existing record: with different content it needs `--force`,
  with the same content the row is restored instead of asking for one.

`build` never overwrites an imported map, including with `--rebuild`: a map that
came from another machine may be the only copy. Delete the map file or re-import
it if you really want it replaced.

On import, the CLI runs dependency-free structural checks aligned with the
viewer's schema (field types, non-negative event `t`, `targets` shape, non-negative
`skippedLines`, record-shaped error maps) and rejects invalid files with exit 1
before writing anything. Missing or `null` numeric `totals` subkeys (such as in a
minimal `totals: {}` map) are derived from the `events` rather than filled with
zeros, so an imported session with tool calls appears in the viewer's session
list (which lists sessions with non-zero `calls`). Input map files are capped at 64 MiB on disk and 96 MiB decompressed (the same 96 MiB budget as the viewer), and validation matches viewer zod rules including finite numbers and non-negative `skippedLines`.

Incremental builds consider a session fresh only when its source mtime matches
exactly and the builder's rule revision (`MAP_BUILD_REVISION`) and `pathMode`
match; changing `--path-mode`, bumping the package version or bumping the rule
revision rebuilds the affected maps.

### When `list` looks wrong

`reindex` rebuilds `index.json` from what is actually in `maps/`. Lazy index loading
already drops malformed rows and rows whose explicit `sessionId` disagrees with their
key, and `get` refuses a map whose own `session.id` does not match the requested id.
`reindex` is still the escape hatch for rows pointing at missing map files, orphaned
map files not recovered by the cheap startup scan, or stale hand-edited metadata. A
rebuild takes the files as the truth, so any row without a map file is dropped (and
malformed maps missing `totals` are skipped by the rebuild scan).

## The session map format

A session map (`agentplay/v1`) is one JSON document per session:

```jsonc
{
  "schema": "agentplay/v1",
  "session": { "id": "local:claude-code:5f2c…", "agentTool": "claude-code", "startedAt": "2026-09-24T14:05:00Z",
               "durationMs": 250000, "models": ["claude-sonnet-5"], "pathMode": "relative", "outcome": "pr_created" },
  "totals":  { "calls": 26, "requests": 20, "errors": 2, "tokens": 1200000, "costUsd": 1.93, "compactions": 1, "…": 0 },
  "repos":   [{ "id": "r0", "name": "api", "remote": "acme/api" }],
  "files":   [{ "id": 0, "repo": "r0", "path": "src/orders.ts", "reads": 2, "edits": 2, "hits": 1 }],
  "agents":  [{ "id": "main", "parent": null, "kind": "main" }, { "id": "sa-1", "parent": "main", "kind": "subagent", "subagentType": "Explore" }],
  "tasks":   [{ "n": 1, "name": "Explore the request pipeline", "startSeq": 0, "endSeq": 12 }],
  "prs":     [{ "provider": "github", "repo": "acme/api", "number": 142, "url": "https://github.com/acme/api/pull/142", "seq": 51 }],
  "events":  [
    { "seq": 3, "t": 5210, "kind": "read", "agent": "main", "tool": "Read", "targets": [{ "file": 0, "touch": "read" }] },
    { "seq": 4, "t": 7730, "kind": "llm", "agent": "main", "model": "claude-sonnet-5", "in": 12, "cw": 3100, "cr": 41000, "out": 380, "latency": 2510 },
    { "seq": 9, "t": 19400, "kind": "verify", "agent": "main", "tool": "Bash", "verb": "pnpm test", "err": true, "errClass": "exit_code", "exitCode": 1 }
  ]
}
```

- **Spec:** [docs/format.md](docs/format.md). It covers every event kind and field, outcomes, tasks, and the redaction contract.
- **JSON Schema:** [schema/agentplay-v1.schema.json](schema/agentplay-v1.schema.json). CI validates every built map against it.
- **Compatibility:** readers accept both `agentplay/v1` and the earlier `entelligence.session-map/v1` name (same shape). Fields are added, never repurposed. Readers must ignore unknown fields.

The format is deliberately independent of this tool. If you build an agent, an observability product or a transcript tool, you can emit or read `agentplay/v1` and reuse the viewer.

## How it works

```
 ~/.claude  ~/.codex  ~/.cursor  ~/.copilot  VS Code  opencode.db  ~/.kiro
      │         │         │          │          │          │          │
      │         │   materialize/ (decode SQLite / dir stores → NDJSON cache, read-only)
      ▼         ▼         ▼          ▼          ▼          ▼          ▼
 _core parsers (one per agent) ──► spans ──► builder.py ──► agentplay/v1 documents
 (Claude Code is read straight from JSONL by builder.py for subagents + per-request tokens)
                                               │
                                               ▼
                               ~/.agentplay/maps/*.json + index.json   (store.py)
                                               │
                                     server.py + viewer (127.0.0.1 only)
```

| Path | What it is |
|---|---|
| `python/src/agentplay/_core/` | Transcript parsers and pure metrics: spans, tool taxonomy, pricing |
| `python/src/agentplay/builder.py` | Spans or JSONL → `agentplay/v1`, including redaction, path modes, outcomes, retries, delays, PR detection |
| `python/src/agentplay/materialize/` | Decoders for database-backed agents (OpenCode, Cursor, Kiro, Trae) |
| `python/src/agentplay/discover.py` | Where each agent keeps its sessions; builds the parser over them |
| `python/src/agentplay/{store,pipeline}.py` | Incremental build into `~/.agentplay` |
| `python/src/agentplay/server.py` | Local read-only API and static viewer |
| `viewer/src/core/` | Pure TypeScript model: tree, radial layout, playback, signals, scopes, canvas painters. No React |
| `viewer/src/explorer/` | The React explorer |
| `viewer/src/data/` | `SessionMapSource` implementations: local server, dropped files, demo |
| `schema/` | JSON Schema for the format |

See [docs/layout.md](docs/layout.md) for the full directory tree, per-module
responsibilities and usage commands.

## Configuration

All configuration is through environment variables. The examples in this README use bash syntax; in PowerShell, set one with `$env:AGENTPLAY_NO_NETWORK = "1"` before running `agentplay` (it lasts for that session), and in cmd use `set AGENTPLAY_NO_NETWORK=1`.

| Variable | Default | Purpose |
|---|---|---|
| `AGENTPLAY_HOME` | `~/.agentplay` | where maps, the index and caches live |
| `AGENTPLAY_CLAUDE_HOMES` | `~/.claude` | comma-separated Claude Code homes. Useful on WSL: `~/.claude,/mnt/c/Users/you/.claude` |
| `AGENTPLAY_CODEX_HOMES` | `~/.codex` | Codex homes |
| `AGENTPLAY_CURSOR_HOMES` | `~/.cursor` | Cursor homes; when explicitly set, also scopes IDE composer `state.vscdb` lookup to only these locations (never appends the default global DB) |
| `AGENTPLAY_COPILOT_HOMES` | `$COPILOT_HOME` or `~/.copilot` | Copilot CLI homes |
| `AGENTPLAY_COPILOT_VSCODE_HOMES` | VS Code `User` dirs | Copilot in VS Code |
| `AGENTPLAY_OPENCODE_HOMES` | `$XDG_DATA_HOME/opencode` | OpenCode data dirs |
| `AGENTPLAY_KIRO_HOMES` | `~/.kiro` | Kiro homes |
| `AGENTPLAY_ANTIGRAVITY_HOMES` | `~/.gemini/antigravity{,-cli,-ide}` | Antigravity roots |
| `AGENTPLAY_ZED_HOMES` | Zed data dir | Zed data dirs (holds `conversations/` + `threads/`) |
| `AGENTPLAY_WORKBUDDY_HOMES` | `~/.workbuddy,~/.workbuddy-ai` | WorkBuddy homes |
| `AGENTPLAY_ZCODE_HOMES` | `~/.zcode` | ZCode homes |
| `AGENTPLAY_TRAE_HOMES` | `%APPDATA%/Trae{, CN}` (per OS) | Trae data dirs |
| `AGENTPLAY_QODER_HOMES` | `~/.qoder` + IDE `SharedClientCache/cli` | Qoder homes |
| `AGENTPLAY_HMAC_KEY` | unset | key for `--path-mode hashed` |
| `DO_NOT_TRACK`, `AGENTPLAY_NO_NETWORK` | unset | set either to turn off the email signup and its one network call |
| `AGENTPLAY_SIGNUP_OPT_IN` | unset | set `1` (`true`/`yes`/`on` also work) to opt in to the email signup card using `DEFAULT_SIGNUP_URL` |
| `AGENTPLAY_SIGNUP_URL` | unset | explicit opt-in endpoint URL: setting it non-empty opts in and sends there instead of `DEFAULT_SIGNUP_URL` (for self-hosting or local fake testing; see [docs/signup-endpoint.md](docs/signup-endpoint.md)) |
| `AGENTPLAY_DEV_ORIGINS` | unset | comma-separated extra origins allowed to post to the local server, for the viewer's dev server: `http://localhost:5173` |
| `NO_COLOR` | unset | disable terminal styling |

## Development

Requirements: Python 3.11+, and Node 22+ with pnpm for the viewer.

```bash
make setup      # python/.venv with dev deps, viewer/node_modules
make test       # python tests (pytest) + viewer tests (vitest)
make lint test  # code-only checks: ruff + tsc + pytest/vitest + E2E helper tests
make check      # lint + tests + hygiene guard, and the final context-ledger gate (context_gate.py check --final, passes when all ledger tasks are done/deferred)
make viewer     # build viewer/dist and copy it to python/src/agentplay/viewer
make run        # run the CLI from the checkout
```

`make setup` runs `pip install -e "python[dev]" "coverage[toml]>=7.18.0"`, so it installs `pytest`, `ruff`, `jsonschema` **and** `coverage` (both the `python[dev]` extra and the PEP 735 dependency group in `pyproject.toml` now declare `coverage[toml]>=7.18.0`). It installs viewer dependencies with `corepack pnpm install --frozen-lockfile`, via the Makefile `PNPM` variable (default `corepack pnpm`); pass `make PNPM=pnpm ...` to override if corepack is unavailable.

For the viewer's dev server, run `AGENTPLAY_DEV_ORIGINS=http://localhost:5173 agentplay view --no-open` in one terminal and `AGENTPLAY_SERVER=http://127.0.0.1:7317 pnpm dev` in `viewer/` in another. The local server only takes posts (the signup card) from its own origin, so the dev server's origin has to be listed.

Test suites and gates:

- **Python** (`python/tests`): 1,374 collected tests (`1,371 passed, 3 skipped` on Ubuntu/macOS with `AGENTPLAY_REQUIRE_ZOD_TESTS=1`, `1,373 passed, 1 skipped` on Windows, and `1,369 passed, 5 skipped` in each pure-Python 3.11–3.14 matrix job on GitHub Actions). They cover the parsers for every agent, the builder's redaction and shape, task labels, and the local tool end to end (build, store, server, export, import, schema validation). CI enforces a 77% line-coverage floor with `coverage run -m pytest` (measured 88.25%, reported as 88%).
- **Viewer** (`viewer/src`): 636 tests across 70 files in the final verification run (including the cross-language JSON Schema differential cases in `schema/differential-cases.json`) covering the pure model, the schema, the data sources, the demo data and the React components. `pnpm run test:coverage` enforces 92% statements, 80% branches, 90% functions and 93% lines (measured 95.38 / 87.07 / 94.93 / 96.71 in the final verification run).
- **Performance**: `python3 scripts/benchmark.py --check` times synthetic 600-turn Claude Code and Codex sessions; the viewer's 3,000-event and 20,000-event model/layout/scope baselines plus a 20,000-event zod parse budget are in `viewer/src/core/perf.test.ts` and run with `pnpm test`.
- **E2E helper unit tests**: `cd viewer && pnpm run test:node-helpers` runs Node's built-in `node --test` suites for smoke visibility/process-lifecycle helpers and the cross-platform bundle sync script.
- **Browser smoke**: `cd viewer && pnpm run e2e:full` is the single cross-platform command (Windows/macOS/Linux) that builds `dist`, syncs it into `python/src/agentplay/viewer` via `scripts/sync-bundled-viewer.mjs` and runs headless Chromium smoke (server, static hosting and cross-origin `?server=` modes; needs `python/.venv`). If you already built with `make viewer` or `pnpm run build:bundled`, `pnpm e2e` reruns just the smoke — its preflight byte-compares the bundled copy against `viewer/dist` and refuses to run a stale bundle, and assertions check genuine visibility (never blurred `aria-hidden` preview text) plus `panel=review` and the active Review tab.

`ci.yml` runs on any branch `push`, on `pull_request`, and via manual `workflow_dispatch` (so a test branch triggers the full matrix without pushing to `main`). CI workflow jobs in `.github/workflows/ci.yml`: **Ubuntu** (`python-and-viewer`, pinned Python 3.12) runs GNU make dry-run (`make -n setup viewer test check context-check`), ruff, pytest with the 77% coverage gate (`AGENTPLAY_REQUIRE_ZOD_TESTS=1` so cross-language zod tests cannot skip), the parse benchmark, viewer typecheck and coverage gates, Chromium install before `REQUIRE_E2E_BROWSER=1` `test:node-helpers`, `build:bundled` with `diff -r`, `verify_package_bundle.py --check-bundled`, `uv build` wheel/sdist plus archive content checks, sdist-to-wheel rebuild parity, isolated-venv wheel install HTTP smoke, real Chromium E2E smoke and `extended.mjs`, the hygiene guard and the context-ledger gate. **Windows** runs ruff, pytest (`AGENTPLAY_REQUIRE_ZOD_TESTS=1`, including unmocked real-socket port tests), viewer `typecheck`/`vitest`, Chromium install + `REQUIRE_E2E_BROWSER=1` `test:node-helpers`, `build:bundled` + bundle verification, the parse benchmark, `uv build` and isolated-venv wheel HTTP smoke, real Chromium E2E smoke and `extended.mjs`, and the hygiene guard. **`python-versions`** runs pytest on an explicit Python `3.11 / 3.12 / 3.13 / 3.14` matrix (replacing the old single `python-3-11-floor` job). **`macos`** runs ruff, pytest (`AGENTPLAY_REQUIRE_ZOD_TESTS=1`), benchmark, viewer typecheck/vitest, Chromium install + `REQUIRE_E2E_BROWSER=1` `test:node-helpers`, `build:bundled` + bundle verification, `uv build` + isolated wheel smoke, and real Chromium E2E smoke + `extended.mjs`. All `uses:` actions are pinned to full commit SHAs (guarded by tests). The ledger gate is three-state: `pull_request` and non-`main` branch push / `workflow_dispatch` runs execute the non-`--final` `context_gate.py check --repo .` consistency check so external PRs and test branches are not blocked by unrelated in-progress tasks, while `main` push, release tag checks and `make check` keep `--final`. All seven `ci.yml` jobs have been executed end-to-end on GitHub-hosted runners with `success`. A separate `.github/workflows/ops-audit.yml` workflow runs in GitHub Actions on pushes to any branch, on a weekly schedule and via manual `workflow_dispatch` (`strict`, `smoke_pypi_wheel` inputs); push and schedule runs always pass `--strict` (exit 1 on objective check failures) to probe official HTTPS URLs, verify the live PyPI `agentplay` wheel (SHA256, bundled viewer and isolated-install HTTP smoke) and audit GitHub repository protection facts into the run summary (recorded cloud run IDs and results are in `docs/architecture-and-beta-review.md` section 14).

## Contributing

Contributions are very welcome. The most valuable ones are:

1. **A parser for another agent**: Gemini CLI, Amp, Cline, Roo, Windsurf or Aider.
2. **Viewer improvements** that make a session easier to read.
3. **Fixture transcripts** for an agent version that broke parsing, with personal content removed.

[CONTRIBUTING.md](CONTRIBUTING.md) walks through each of these, the privacy rules every change must keep, and how to run the suites. Report security issues privately; see [SECURITY.md](SECURITY.md).

## Known limitations

- **Cursor sessions have no token or cost figures.** Cursor does not write billed usage to disk, and agentplay will not call Cursor's API to fetch it.
- **Whole-file writes and "created vs modified".** A map is built after the session, so the builder cannot always tell whether a `Write` created a file or overwrote one. The map records such a write as an edit only when the session had already seen the file.
- **Costs are estimates** from public list prices in `_core/pricing.py`. Plan, enterprise and batch pricing are not modelled.
- **Large sessions** are capped at 20,000 events per map (flagged `truncated`). The build pipeline skips sources (main plus Claude subagent files, or materialized text) over 512 MiB and counts them as `too large` in the skip summary, logging a warning with the session id when `OversizedSessionError` is raised (a lower-level parser API cap of 1 GiB also exists). If a session already had a map and later grows past 512 MiB, its older map stays on disk and in the viewer without a stale marker.
- **Non-Claude map fidelity is narrower than Claude Code.** Outside Claude Code, events come through the shared span bridge (main-lane oriented): failed tool events classify `errClass`/`exitCode` and no-result (`UNSET`) calls carry `no_result`, Turn-level request errors (such as quota errors) emit `error` events, prompt lengths use the untruncated original prompt length for every span parser, shell retry grouping uses an in-memory exact command fingerprint (distinguishing e.g. `npm run build` from `npm run lint` and different flag values without storing those strings in the map), and `compaction` events are now emitted for **Copilot CLI** (`session.truncation`) and **Codex** (`compacted` / `context_compacted`) as well as Claude Code. Remaining limits: subagent lanes are not split into separate lanes for non-Claude agents (and agents whose current source record format carries no compaction marker — OpenCode, Kiro, ZCode, Zed, Antigravity, Qoder, WorkBuddy, Trae, Cursor formats and Copilot VS Code — still produce `compactions: 0` rather than fabricated events). See [docs/architecture-and-beta-review.md](docs/architecture-and-beta-review.md).
- **Unrecorded metrics.** For agents without token/cost data (Cursor, Kiro, Trae, Antigravity, Zed, WorkBuddy, Qoder), token and cost displays — the session list, task detail, Insights counters, per-model and per-agent summaries, and event detail rows for unrecorded LLM calls — show `n/a` instead of `$0.00`/`0`. Token-less agents' model/cost estimates are defaults, not billing records.
- **Shared copies omit local-only context.** Session titles, task labels, pasted images and hook text never travel in a map. After `import` or drag-and-drop, the recipient sees `<Agent> session in <repo>` titles and `Prompt n` labels without an inline explanation of why; `import --title` sets only the session title. Some viewer spots also read zero-filled `totals` inconsistently for minimal `totals: {}` files.
- **Link and file caveats that remain.** An `?at=` deep link seeks to the matching event and keeps `at` in the URL: while `at` is present in the URL, playhead movements keep `at` updated (replace, throttled) without pulling the playhead back, and **Copy link to this moment** copies the current event's URL directly. Opening a URL without `at` leaves `at` out of the address bar. Dropped files live only in tab memory, so a refreshed `src=files` page prompts you to re-select the file from disk and never restores its bytes by itself. Hook details and pasted images still keep anti-enumeration `404 not_found` responses on the server (shared by non-local/imported sessions and unconfigured home folders); the viewer shows one combined recovery message listing both possibilities for `not_found`, and distinct recovery messages for `410 gone` (transcript deleted on disk) and local server/read failures.
- **Titles are local index data, not map data.** If `index.json` is damaged and the store rebuilds it from `maps/`, every session's title comes back empty (the map never carried it). The sessions themselves are intact; `agentplay build` re-derives titles it can still find in a transcript.
- **Windows** is supported by the parsers and exercised by CI (Python tests including real-socket port checks, plus viewer install/typecheck/vitest/node-helper/build steps). On Windows the server disables `SO_REUSEADDR` and sets `SO_EXCLUSIVEADDRUSE` so two instances never bind the same port; a busy default port falls back to a free port. A macOS CI job is defined in `.github/workflows/ci.yml` (pending runner execution in CI); paths outside the user's home, such as `%APPDATA%` for Copilot in VS Code, are exercised less. Over SSH/headless sessions `127.0.0.1` URLs are not reachable from your laptop without port forwarding (`ssh -L <port>:127.0.0.1:<port> user@host`, plus `--no-open`).

For the full code-verified assessment of architecture health, cross-agent fidelity, MVP tiering, pre-beta gaps and external release items, see [docs/architecture-and-beta-review.md](docs/architecture-and-beta-review.md) and the archived sub-reviews in [docs/reviews/](docs/reviews/README.md).

[Entelligence](https://entelligence.ai), which maintains agentplay, offers a hosted team edition. It adds review comments traced back to the session edit that caused them, cross-engineer views, team-level recommendations, and measured adoption. The open-source tool does not depend on it and will not be degraded to sell it.

## License and credits

Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE). Copyright 2026 Entelligence AI, Inc.

Tool taxonomy rows and a parser design pattern were informed by [SuperBased Observer](https://github.com/superbasedapp/observer) (Apache-2.0). Some product ideas were informed by [agentacct](https://github.com/mikehasa/agentacct) (MIT); no agentacct code is used. Details are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
