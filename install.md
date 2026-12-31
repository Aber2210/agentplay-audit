# agentplay

> Replay coding-agent sessions (Claude Code, Codex, Cursor, Copilot, OpenCode, Kiro, Antigravity, Zed, WorkBuddy, ZCode, Trae, Qoder) as a map and a timeline. Local only: it reads transcripts already on disk and serves a viewer on 127.0.0.1.

I want you to set up agentplay on this machine and open it with my sessions mapped. Work through the steps yourself and stop to ask me only where a step says to, or if something fails.

OBJECTIVE: the agentplay viewer is running locally and shows the coding-agent sessions on this machine.

DONE WHEN: `/api/status` on the port the viewer printed (for example `http://127.0.0.1:7317/api/status`) returns JSON with `"available": true` and a `mapCount` above 0, and you have given me the URL. Bounded retry rule: `mapCount` only counts sessions that have tool calls (zero-tool sessions and imported files whose index `calls` is 0 are hidden from it, though `agentplay list` shows them). Never loop indefinitely on this condition — stop after at most two rounds of re-checking home paths and report the `agentplay build` summary (found/built/skipped/failed and skip reasons) if `mapCount` stays 0.

## TODO

- [ ] Pick a way to run agentplay
- [ ] Confirm the version
- [ ] Find the agents with sessions on this machine
- [ ] Build the session maps
- [ ] Start the viewer
- [ ] Verify it and hand over

## Ground rules

- Ask me before installing anything system-wide (uv, pipx, a Python).
- Do not change any agent's settings or files. agentplay only reads them.
- Do not upload anything. agentplay makes no network calls with session data. The viewer may offer an optional email signup; leave that to me.

## Pick a way to run agentplay

Use the first that is already available. Each needs nothing else installed:

1. **uv:** run commands as `uvx agentplay@latest <command>`. uv brings its own Python. `@latest` stops uv reusing an older cached copy.
2. **pipx:** `pipx run agentplay <command>`.
3. **pip:** Python 3.11 or newer in a virtual environment, then `pip install -U agentplay` and run `agentplay <command>`.

If none of these is available, ask me before installing uv with its official installer: `curl -LsSf https://astral.sh/uv/install.sh | sh` on macOS and Linux, or `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"` on Windows.

Below, `agentplay` means whichever form you picked.

## Confirm the version

Run `agentplay --version` and tell me the version.

## Find the agents with sessions on this machine

Run `agentplay agents`. A filled mark (`●`) means that agent's folder exists on this machine, not that it holds sessions; the build step below confirms that.

If no agent is marked, or the build finds no sessions, ask me where my sessions live and set the matching `AGENTPLAY_<AGENT>_HOMES` variable for the remaining commands (comma-separated paths); the complete list is in the README's Configuration table. On WSL, Windows-side sessions are under `/mnt/c/Users/<name>/`.

## Build the session maps

Run `agentplay build` and summarise its output: how many sessions were found, built, unchanged and skipped. If it found none, go back to the previous step **at most once more** and ask me where my sessions live; if sessions were found but skipped, read the skip labels (add `-v` for failure details) and report them instead of looping. Note that `agentplay build` can currently exit 0 even when `failed` is non-zero, so always check the failure/skip counts in its output. Then run `agentplay list --limit 5` and show me the newest sessions.

## Start the viewer

Start it in the background, because it keeps running: `agentplay view --no-build`. It serves on `http://127.0.0.1:7317` and tries to open my browser. On macOS/Linux if port 7317 is busy it picks a free port and says so; on Windows port-busy handling currently has a known bug (it can bind the same port as another instance or fail with permission error 10013), so if another agentplay instance may already be running or startup fails, run `agentplay view --no-build --port 0` to get an OS-assigned free port instead. Either way it prints the URL it is serving on (`Viewer → http://127.0.0.1:<port>/`). Use that printed URL from here on, and track the server process so you can stop it cleanly later.

On SSH, containers or headless machines there may be no browser to open: add `--no-open` and, if you reach the machine over SSH, forward the printed port from your local machine with `ssh -L <port>:127.0.0.1:<port> <ssh-target>` and open `http://127.0.0.1:<port>/` locally. Also note: `agentplay view` (without `--no-build`) scans in a background thread and its first page load can be empty until you refresh.

## Verify it and hand over

Check `/api/status` on the port the viewer printed, for example `http://127.0.0.1:7317/api/status` (with `curl -s` on macOS and Linux, `curl.exe -s` or `Invoke-RestMethod` on Windows). It should return `"available": true` with a `mapCount` above 0.

Then tell me the URL, how to stop the server, and that later runs of `agentplay` rebuild only the sessions that changed.

EXECUTE NOW: complete the TODO list above until the DONE WHEN condition holds.
