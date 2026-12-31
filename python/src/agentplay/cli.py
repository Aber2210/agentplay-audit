"""Command line: ``agentplay [view|build|list|export|import|agents|cache]``.

Run with no arguments to build maps for your sessions and open the viewer.
"""

from __future__ import annotations

import argparse
import copy
import gzip
import hashlib
import hmac
import json
import logging
import math
import os
import re
import sys
import threading
import warnings
import webbrowser
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from collections import Counter

from . import __version__, discover, pipeline
from .store import ReindexRefused, Store

_TTY = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _b(s: str) -> str:
    return f"\033[1m{s}\033[0m" if _TTY else s


def _dim(s: str) -> str:
    return f"\033[2m{s}\033[0m" if _TTY else s


def _bad_arg(message: str) -> Any:
    print(f"agentplay: {message}", file=sys.stderr)
    raise SystemExit(2)


def _since(value: str | None) -> datetime | None:
    """Parse ``30d`` / ``12h`` / ``2026-09-01`` (bad or overflowing values exit 2 cleanly)."""
    if not value:
        return None
    m = re.fullmatch(r"(\d+)([dhw])", value.strip())
    if m:
        n, unit = int(m.group(1)), m.group(2)
        try:
            delta = {"d": timedelta(days=n), "h": timedelta(hours=n), "w": timedelta(weeks=n)}[unit]
            return datetime.now(UTC) - delta
        except (OverflowError, ValueError):
            _bad_arg(f"--since {value!r} is out of range; use 30d, 12h, 2w or YYYY-MM-DD")
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        _bad_arg(f"can't read --since {value!r}; use 30d, 12h, 2w or YYYY-MM-DD")


def _positive_int(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a positive integer, got {value!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(f"expected a positive integer, got {value!r}")
    return n


def _port_number(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"port must be an integer 0-65535, got {value!r}") from None
    if not 0 <= n <= 65535:
        raise argparse.ArgumentTypeError(f"port must be between 0 and 65535, got {n}")
    return n


def _agents(value: str | None) -> set[str] | None:
    if not value:
        return None
    wanted = {a.strip() for a in value.split(",") if a.strip()}
    unknown = wanted - set(discover.AGENTS)
    if unknown:
        _bad_arg(f"unknown agent(s) {sorted(unknown)}; choose from {', '.join(discover.AGENTS)}")
    return wanted


def _safe_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) else 0.0


def _safe_int(value: Any) -> int:
    return max(0, int(_safe_float(value)))


# --------------------------------------------------------------------------- build
# True while a progress bar is on screen, so log lines know to wipe it first.
_progress_live = False


def _progress(done: int, total: int, _sid: str) -> None:
    global _progress_live
    if not sys.stderr.isatty() or total == 0:
        return
    width = 24
    fill = int(width * done / total)
    sys.stderr.write(f"\r  building maps [{'█' * fill}{' ' * (width - fill)}] {done}/{total}")
    _progress_live = done < total
    if not _progress_live:
        sys.stderr.write("\r" + " " * 60 + "\r")
    sys.stderr.flush()


class _LogHandler(logging.StreamHandler):
    """Writes log records to the terminal without tearing the progress bar."""

    def emit(self, record: logging.LogRecord) -> None:
        if _progress_live:
            self.stream.write("\r\x1b[2K")  # the next progress tick redraws the bar
        super().emit(record)


class _LogFormatter(logging.Formatter):
    """``agentplay: warning: message``; ``-v`` adds the logger name."""

    def formatMessage(self, record: logging.LogRecord) -> str:  # logging API
        record.level = record.levelname.lower()
        return super().formatMessage(record)


def _log_handler(stream: TextIO, *, verbose: bool) -> logging.Handler:
    handler = _LogHandler(stream)
    fmt = "agentplay: %(level)s: %(name)s: %(message)s" if verbose else "agentplay: %(level)s: %(message)s"
    handler.setFormatter(_LogFormatter(fmt))
    return handler


def _configure_logging(verbose: bool) -> None:
    """Route every log record through one stderr handler owned by the CLI."""
    root = logging.getLogger()
    root.handlers[:] = [h for h in root.handlers if not isinstance(h, _LogHandler)]
    root.addHandler(_log_handler(sys.stderr, verbose=verbose))
    root.setLevel(logging.DEBUG if verbose else logging.WARNING)


_SKIP_LABELS = {
    "no_conversation": "no conversation",
    "empty_or_unreadable": "empty or unreadable",
    "detection_failed": "unrecognized format",
    "empty_events": "no events",
    "empty_store_session": "no messages",
    "no_spans": "no messages",
    "too_large": "too large",
    "imported_not_continued": "imported",
    "imported_not_overwritten": "imported (kept)",
}


def _breakdown(reasons: Counter) -> str:
    """`` (4 no conversation, 2 subagent)``, or nothing when nothing was skipped."""
    if not reasons:
        return ""
    parts = ", ".join(
        f"{n} {_SKIP_LABELS.get(reason, reason.replace('_', ' '))}" for reason, n in reasons.most_common()
    )
    return f" ({parts})"


def _skip_breakdown(rep: pipeline.BuildReport) -> str:
    return _breakdown(rep.skip_reasons)


def _skip_file_breakdown(rep: pipeline.BuildReport) -> str:
    return _breakdown(rep.skip_file_reasons)


def _agent_breakdown(rep: pipeline.BuildReport) -> str:
    """``claude-code 44 · codex 5 · 3 not built``: per-agent counts that add up to ``found``.

    ``by_agent`` counts only the sessions that were built or already fresh, so
    the sessions skipped or failed this run are shown as one remainder.
    """
    parts = [f"{a or 'unknown'} {n}" for a, n in rep.by_agent.most_common()]
    rest = rep.found - sum(rep.by_agent.values())
    if rest > 0:
        parts.append(f"{rest} not built")
    return " · ".join(parts) or "none"


def _print_error_summary(rep: pipeline.BuildReport) -> None:
    """Print the first 3 failure summaries to stderr (never stdout, so --json stays clean)."""
    if not rep.errors:
        return
    for err in rep.errors[:3]:
        one_line = " ".join(str(err).split())
        print(f"  ! {one_line[:160]}", file=sys.stderr)
    remaining = len(rep.errors) - 3
    if remaining > 0:
        print(
            f"  ... and {remaining} more failure(s) ({len(rep.errors)} total). "
            "Re-run with -v to see all error details.",
            file=sys.stderr,
        )
    else:
        print("  Re-run with -v to see full error details.", file=sys.stderr)


def cmd_build(args: argparse.Namespace, *, quiet: bool = False) -> pipeline.BuildReport:
    if getattr(args, "path_mode", None) == "hashed" and not os.environ.get("AGENTPLAY_HMAC_KEY"):
        print("agentplay: --path-mode hashed needs AGENTPLAY_HMAC_KEY; building with dirs_only instead.",
              file=sys.stderr)
    rep = pipeline.build_all(
        agents=_agents(args.agents),
        since=_since(args.since),
        rebuild=args.rebuild,
        path_mode=args.path_mode,
        limit=args.limit,
        titles=not args.no_titles,
        progress=_progress,
    )
    if not quiet and rep.errors and not getattr(args, "verbose", False):
        _print_error_summary(rep)
    if getattr(args, "json", False) and not quiet:
        print(json.dumps({**rep.__dict__, "by_agent": dict(rep.by_agent)}, indent=2))
        return rep
    if quiet:
        # The caller owns the output: the viewer prints a one-liner when the
        # background scan lands.
        return rep
    print(f"Found {_b(str(rep.found))} sessions  {_dim(_agent_breakdown(rep))}")
    failed = f", {rep.failed} failed" if rep.failed else ""
    # Files that never became a session are counted apart from `found`: printed
    # together with the session counts they looked like they should add up.
    files = (
        f", {rep.skipped_files} file{'s' if rep.skipped_files != 1 else ''} skipped"
        f"{_skip_file_breakdown(rep)}"
        if rep.skipped_files
        else ""
    )
    print(f"Built {rep.built} new, {rep.unchanged} unchanged, {rep.skipped} skipped{_skip_breakdown(rep)}{failed}{files} "
          f"in {rep.seconds}s. Nothing left this machine.")
    if rep.failed and args.verbose:
        for e in rep.errors[:20]:
            print("  " + _dim(e))
    if rep.found == 0:
        print("\nNo sessions found. Looked in: " + ", ".join(
            str(p) for ps in discover.Homes.default().__dict__.values() for p in ps))
        print("Set AGENTPLAY_CLAUDE_HOMES (or _CODEX_, _CURSOR_, ...) if your agent keeps them elsewhere.")
    return rep


# --------------------------------------------------------------------------- view
def _background_scan(args: argparse.Namespace, scan_state: dict | None = None) -> None:
    """Scan for new sessions beside a running viewer.

    Failures are reported and dropped: a bad transcript must not take the viewer
    down with it, and everything already built stays servable. Progress is mirrored
    into ``scan_state`` (when provided) for `/api/status`.
    """
    try:
        rep = cmd_build(args, quiet=True)
        if rep.errors and not getattr(args, "verbose", False):
            _print_error_summary(rep)
        if scan_state is not None:
            scan_state.update(
                found=rep.found, built=rep.built, unchanged=rep.unchanged,
                skipped=rep.skipped, failed=rep.failed,
            )
    except Exception as exc:  # the viewer outlives a failed scan
        if scan_state is not None:
            scan_state["error"] = type(exc).__name__
        print(_dim(f"Scan failed: {type(exc).__name__}: {exc}"), file=sys.stderr, flush=True)
        return
    finally:
        if scan_state is not None:
            scan_state["running"] = False
    built = f"{rep.built} new" if rep.built else "nothing new"
    skipped = f", {rep.skipped} skipped{_skip_breakdown(rep)}" if rep.skipped else ""
    failed = f", {rep.failed} failed" if rep.failed else ""
    print(_dim(f"Scan done: {built} of {rep.found} sessions{skipped}{failed} in {rep.seconds}s."), flush=True)


def _open_browser(url: str, port: int) -> None:
    """Open the viewer URL, or print a manual URL and SSH forwarding hint."""
    try:
        opened = webbrowser.open(url)
    except Exception:
        opened = False
    remote = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))
    if not opened:
        print(
            f"Could not open a browser automatically. Open {url} in your browser manually.",
            file=sys.stderr,
            flush=True,
        )
    if not opened or remote:
        print(
            f"On a remote/SSH machine, forward the port from your local computer with: "
            f"ssh -L {port}:127.0.0.1:{port} <ssh-host> (then open http://127.0.0.1:{port}/).",
            file=sys.stderr,
            flush=True,
        )


def cmd_view(args: argparse.Namespace) -> int:
    from .server import serve, viewer_root

    # Serve first, then scan in the background. A scan can take a long time
    # (decoding database-backed agents such as Cursor dominates it), and
    # everything already built is servable immediately; the index is re-read
    # as new maps land.
    scan_state: dict | None = None
    if not args.no_build:
        # Fixed key set: only values are updated from the scanner thread while the
        # HTTP thread reads snapshots (never insert new keys concurrently).
        scan_state = {"running": True, "found": 0, "built": 0, "unchanged": 0, "skipped": 0, "failed": 0, "error": None}
    httpd = serve(args.port, scan_state=scan_state) if scan_state is not None else serve(args.port)
    port = httpd.server_address[1]
    if args.port and port != args.port:
        print(f"Port {args.port} is busy; using {port} instead.", file=sys.stderr, flush=True)
    url = f"http://127.0.0.1:{port}/"
    if viewer_root() is None:
        print(_dim("The web viewer is not bundled in this install (source checkout?). The API is still up; "
                   "run `make viewer` to build it."))
    # Flushed: stdout is block-buffered when it is not a tty, and "the viewer is
    # ready" is worthless to anything wrapping or piping us if it arrives at exit.
    print(f"Viewer → {_b(url)}   {_dim('(Ctrl+C to stop)')}", flush=True)
    if not args.no_build:
        print(_dim("Scanning for new sessions in the background…"), flush=True)
        threading.Thread(target=_background_scan, args=(args, scan_state), daemon=True).start()
    if not args.no_open:
        timer = threading.Timer(0.3, lambda: _open_browser(url, port))
        timer.daemon = True
        timer.start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        httpd.server_close()
    return 0


# --------------------------------------------------------------------------- list
def cmd_list(args: argparse.Namespace) -> int:
    st = Store()
    rows = [r for r in st.rows() if r.get("role") not in ("subagent", "helper")][: args.limit or 30]
    # Checked before the --json branch on purpose: an unusable index is an error on
    # both exits. Returning "[]" with status 0 told scripts the store was empty
    # (REVIEW-2026-11-12-tpir.md F-03, second exit).
    if not rows and not st.index and st.index_recovered:
        files = f" ({st.index_files_skipped} unreadable map file(s))" if st.index_files_skipped else ""
        print(
            f"agentplay: index.json was unusable and maps/ yielded no sessions{files}; "
            "nothing to list.",
            file=sys.stderr,
        )
        if args.json:
            print(json.dumps([]))
        return 1
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No maps yet. Run `agentplay build`.")
        return 0
    for r in rows:
        cost = f"${_safe_float(r.get('costUsd')):.2f}"
        mins = _safe_float(r.get("durationMs")) / 60000
        title = str(r.get("sessionTitle") or "")[:60]
        started = str(r.get("startedAt") or "")[:16].replace("T", " ")
        tool_name = str(r.get("agentTool") or "")[:14]
        print(f"{started}  {tool_name:<14} "
              f"{cost:>8} {mins:6.0f}m {_safe_int(r.get('calls')):5} calls  {_safe_int(r.get('errors')):3} err  {title}")
        print("  " + _dim(str(r.get("sessionId") or "")))
    return 0


# --------------------------------------------------------------------------- export / agents
def cmd_reindex(args: argparse.Namespace) -> int:
    """Rebuild index.json from maps/. The escape hatch for a store that looks wrong."""
    try:
        count, skipped, dropped = Store().reindex(force=bool(getattr(args, "force", False)))
    except ReindexRefused as exc:
        print(f"agentplay: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"agentplay: could not write rebuilt index: {exc}", file=sys.stderr)
        return 1
    note = f"; {skipped} map file(s) unreadable" if skipped else ""
    if dropped:
        # Silent deletion is the failure this command exists to repair, so it says what
        # it dropped and why the row went away.
        note += f"; dropped {dropped} row(s) that had no map file"
    print(f"Reindexed {count} session(s) from maps/{note}.")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    st = Store()
    sid = args.session
    if sid not in st.index:
        matches = [k for k in st.index if k.endswith(sid) or sid in k]
        if len(matches) != 1:
            print(f"agentplay: {'no' if not matches else 'several'} sessions match {sid!r}.", file=sys.stderr)
            return 2
        sid = matches[0]
    doc = st.get(sid)
    if doc is None:
        print("agentplay: map file missing; run `agentplay build --rebuild`.", file=sys.stderr)
        return 1
    doc = copy.deepcopy(doc)
    cur_mode = doc["session"].get("pathMode") or "relative"
    req_mode = getattr(args, "path_mode", None)
    if req_mode and req_mode != cur_mode:
        if cur_mode != "relative":
            print(
                f"agentplay: stored map is in {cur_mode} mode; cannot convert it to {req_mode} "
                "without rebuilding from its local source transcript.",
                file=sys.stderr,
            )
            return 2
        key_str = os.environ.get("AGENTPLAY_HMAC_KEY", "")
        key = key_str.encode("utf-8") if key_str else None
        eff = "dirs_only" if req_mode == "hashed" and not key else req_mode
        for item in doc.get("files", []):
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                item["path"] = _export_redact_rel(item["path"], eff, key)
        doc["session"]["pathMode"] = eff
    if getattr(args, "strip_remote", False):
        for item in doc.get("repos", []):
            if isinstance(item, dict):
                item.pop("remote", None)
    body = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    out = Path(args.output or f"{re.sub(r'[^A-Za-z0-9._-]+', '_', sid)}.json.gz")
    try:
        payload = gzip.compress(body) if out.suffix == ".gz" else body
        out.write_bytes(payload)
    except OSError as exc:
        # Same shape as every other error path in this file: one line, non-zero
        # exit. A missing parent directory used to escape as a traceback (F-02).
        print(f"agentplay: can't write {out}: {exc}", file=sys.stderr)
        return 1
    labels = ((r.get("name") if getattr(args, "strip_remote", False) else (r.get("remote") or r.get("name"))) for r in doc.get("repos", []))
    repos = ", ".join(label for label in labels if label) or "none"
    mode = doc["session"].get("pathMode")
    hint = "" if mode in ("dirs_only", "hashed") else " Rebuild with --path-mode dirs_only to hide file names, or pass --path-mode / --strip-remote to export to redact only the copy."
    # Size from the bytes we just wrote: `out.stat()` after a successful write can
    # still fail if something else removes the file in between (N-08).
    print(f"Wrote {out} ({len(payload) // 1024} KB). It contains no prompt or output text, but it does "
          f"contain repo names ({repos}) and {len(doc.get('files', []))} file paths "
          f"(path mode: {mode}).{hint}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from . import builder

    st = Store()
    n = 0
    failed = False
    for raw in args.files:
        path = Path(raw)
        try:
            doc = _read_imported_map(path)
        except (OSError, EOFError, ValueError, RecursionError) as exc:
            print(f"agentplay: can't read {path}: {exc}", file=sys.stderr)
            failed = True
            break
        if not isinstance(doc, dict) or doc.get("schema") not in (builder.SCHEMA, builder.LEGACY_SCHEMA):
            print(f"agentplay: {path} is not a agentplay/v1 document", file=sys.stderr)
            failed = True
            break
        problem = _import_shape_problem(doc)
        if problem:
            print(f"agentplay: {path} {problem}", file=sys.stderr)
            failed = True
            break
        sid = str(doc["session"]["id"] or "")
        started = doc["session"]["startedAt"]
        # Overwriting the same id would silently replace an existing record (including a
        # revised map sent back from another machine); compare content first.
        force = bool(getattr(args, "force", False))
        row = st.index.get(sid)
        # A map on disk with no row is still a record: `get()` cannot see it (the row
        # is where the key comes from), so the index alone cannot answer "would this
        # import destroy something" (N-11).
        orphan = row is None and st.map_exists(sid)
        if row is not None or orphan:
            # An orphan has no row, so `get()` cannot see it; read the file directly.
            # Without this the same bytes on disk looked like "different content" and
            # a re-import was refused (N-17).
            existing = st.get(sid) if row is not None else st.read_map(sid)
            if existing is not None:
                old_hash = builder.content_hash(existing)
                new_hash = builder.content_hash(doc)
                if old_hash == new_hash:
                    # Same bytes: re-importing is a no-op. Rewriting the map would
                    # only reset its provenance; a title is metadata, so it may change.
                    if row is None:
                        # The map is fine and the index lost its row: adopt it rather
                        # than asking for --force over identical content.
                        adopted = {**builder.summary(existing), "sessionId": sid,
                                   "sessionDate": started[:10],
                                   "sessionTitle": args.title or None,
                                   "contentHash": old_hash}
                        # Only a map that says it came from elsewhere keeps that flag.
                        # Marking a locally built map as imported makes `build` skip it
                        # forever, so its transcript would never refresh the map (NC-2).
                        prov = existing.get("provenance")
                        if isinstance(prov, dict) and prov.get("source") == "import":
                            adopted["imported"] = str(prov.get("file") or "imported")
                        st.adopt(sid, adopted)
                        print(
                            f"agentplay: session {sid} had a map file and no index row; "
                            "adopted it (same content)",
                            file=sys.stderr,
                        )
                    elif args.title:
                        st.index[sid]["sessionTitle"] = args.title
                    n += 1
                    continue
                if not force:
                    if row is None:
                        # Different bytes *and* no row: saying "different content" would
                        # hide that the index lost the map (N-11's message is the one
                        # that tells the user what actually happened).
                        print(
                            f"agentplay: session {sid} has a map file on disk but no index row; "
                            "use --force to replace it",
                            file=sys.stderr,
                        )
                    else:
                        print(
                            f"agentplay: session {sid} already exists with different content; "
                            "use --force to replace it",
                            file=sys.stderr,
                        )
                    failed = True
                    break
                print(
                    f"agentplay: replaced existing session {sid} (--force; content hash "
                    f"{old_hash[:12]} -> {new_hash[:12]})",
                    file=sys.stderr,
                )
            elif not force:
                # Still a record the user knows about, on either side of the index.
                where = (
                    f"is indexed but its map file ({row.get('key')}.json) cannot be read"
                    if row is not None
                    else "has a map file on disk but no index row"
                )
                print(
                    f"agentplay: session {sid} {where}; use --force to replace it",
                    file=sys.stderr,
                )
                failed = True
                break
            else:
                why = "previous map file was unreadable" if row is not None else "previous map had no index row"
                print(f"agentplay: replaced existing session {sid} (--force; {why})", file=sys.stderr)
        # Where this map came from, stored in the map itself: the index is derived
        # data and a rebuild has to be able to recover the "do not overwrite me" flag.
        doc["provenance"] = {
            "source": "import",
            "file": path.name,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        try:
            st.put(doc, {**builder.summary(doc), "sessionId": sid, "sessionDate": started[:10],
                         "sessionTitle": args.title or None, "contentHash": builder.content_hash(doc),
                         "imported": str(path)})
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"agentplay: can't import {path}: {exc}", file=sys.stderr)
            failed = True
            break
        n += 1
    # Persist before reporting an error: a mid-loop failure must not leave maps
    # already written this run as orphans outside the index. If saving itself fails,
    # report it cleanly (never claim success) without discarding the error message.
    try:
        st.save_index()
    except OSError as exc:
        print(f"agentplay: could not save index after import: {exc}", file=sys.stderr)
        failed = True
    if failed:
        if n:
            print(f"agentplay: imported {n} map(s) before the error", file=sys.stderr)
        return 1
    print(f"Imported {n} map(s).")
    return 0


# An imported map is untrusted input (a teammate's file, a download). Both caps
# exist because a 10 KB gzip can expand to gigabytes, and `json.loads` on a
# deeply nested document raises RecursionError, which used to escape as a
# traceback after the map had already been written.
MAX_IMPORT_BYTES = 64 * 1024 * 1024
MAX_IMPORT_DOC_BYTES = 96 * 1024 * 1024


def _read_imported_map(path: Path) -> object:
    """Read one map file, bounding both the file and its decompressed size."""
    size = path.stat().st_size
    if size > MAX_IMPORT_BYTES:
        raise ValueError(f"{size // (1024 * 1024)} MB exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MB cap")
    with open(path, "rb") as fh:
        head = fh.read(2)
    if head == b"\x1f\x8b":
        with gzip.open(path, "rb") as gz:
            data = gz.read(MAX_IMPORT_DOC_BYTES + 1)
        if len(data) > MAX_IMPORT_DOC_BYTES:
            raise ValueError(
                f"expands past the {MAX_IMPORT_DOC_BYTES // (1024 * 1024)} MB cap"
            )
    else:
        data = path.read_bytes()
    return json.loads(data)


_TOTAL_NUMERIC_KEYS = ("calls", "requests", "subagents", "errors", "filesTouched", "costUsd", "tokens", "userTurns")
_TOTAL_OPT_NUM_KEYS = (
    "retries", "delays", "delayMs", "maxContext", "compactions", "llmLatencyP50", "llmLatencyP95",
    "outputTokens", "prsCreated", "filesCreated", "filesDeleted", "tasks", "commits", "prsMerged",
    "prsClosed", "prComments", "ticketsCreated", "ticketsUpdated", "artifacts", "skillsCreated",
    "skillsUpdated", "modelSwitches", "promptChars", "promptImages", "promptUrls",
)
_EVENT_OPT_STR = (
    "tool", "verb", "cat", "server", "skill", "subagentType", "model", "child", "host", "errClass",
    "stop", "source", "hook", "hookEvent", "srcUuid", "cause", "trigger", "url", "tracker", "action",
    "id", "title", "from", "to", "repo", "sha", "name",
)
_EVENT_OPT_NUM = (
    "outBytes", "dur", "in", "cw", "cr", "out", "cost", "chars", "exitCode", "latency", "toolCalls",
    "textChars", "ms", "preTokens", "postTokens", "files", "ins", "del", "number",
)
_EVENT_OPT_INT = ("seq", "retryOf", "attempt", "ref", "task", "images", "urls")
_TOUCHES = frozenset({"hit", "read", "edit"})


def _num_field(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _int_field(value: Any) -> bool:
    return _num_field(value) and float(value).is_integer()


def _nonneg_int_field(value: Any) -> bool:
    return _int_field(value) and value >= 0


def _opt_str_ok(container: dict, key: str) -> bool:
    return key not in container or container[key] is None or isinstance(container[key], str)


def _opt_num_ok(container: dict, key: str) -> bool:
    return key not in container or container[key] is None or _num_field(container[key])


def _opt_bool_ok(container: dict, key: str) -> bool:
    return key not in container or container[key] is None or isinstance(container[key], bool)


def _derived_totals(doc: dict) -> dict[str, Any]:
    from ._builder_rules import _NON_CALL_KINDS

    evs = [e for e in doc.get("events", []) if isinstance(e, dict)]
    llm = [e for e in evs if e.get("kind") == "llm"]
    agents = [a for a in doc.get("agents", []) if isinstance(a, dict)] if isinstance(doc.get("agents", []), list) else []
    touched = {
        t["file"]
        for e in evs
        for t in (e.get("targets") if isinstance(e.get("targets"), list) else [])
        if isinstance(t, dict) and "file" in t
    }
    tokens = sum(
        (e.get("in") or 0) + (e.get("cw") or 0) + (e.get("cr") or 0) + (e.get("out") or 0)
        for e in llm
        if all(e.get(k) is None or _num_field(e.get(k)) for k in ("in", "cw", "cr", "out"))
    )
    return {
        "calls": sum(1 for e in evs if e.get("kind") not in _NON_CALL_KINDS),
        "requests": len(llm),
        "subagents": max(0, len(agents) - 1) if agents else 0,
        "errors": sum(1 for e in evs if e.get("err") is True),
        "filesTouched": len(touched),
        "costUsd": round(sum(e.get("cost") for e in llm if _num_field(e.get("cost"))), 4),
        "tokens": tokens,
        "userTurns": sum(1 for e in evs if e.get("kind") == "user"),
    }


def _export_redact_rel(rel: str, mode: str, key: bytes | None) -> str:
    """Same formula as builder.MapBuilder._redact_rel, without instantiating a builder."""
    parts = rel.split("/")
    if mode == "dirs_only" or not key:
        return "/".join(parts[:-1] + ["•" + hashlib.sha256(rel.encode()).hexdigest()[:6]])
    return "/".join(hmac.new(key, p.encode(), hashlib.sha256).hexdigest()[:10] for p in parts)


def _import_shape_problem(doc: dict) -> str | None:
    """Why this document cannot be imported, or None when it can.

    Structural checks only, so a half-written or hand-edited map is rejected
    before `store.put` writes an orphan file that the index never learns about.
    Non-finite numbers are rejected too: one `Infinity` in `totals` makes
    `index.json` invalid JSON and takes the whole session list down with it.
    """
    session = doc.get("session")
    if not isinstance(session, dict):
        return "has no session object"
    sid = session.get("id")
    started = session.get("startedAt")
    if not isinstance(sid, str) or not sid:
        return "has no string session.id"
    if not isinstance(started, str) or not started:
        return "has no session.id / session.startedAt"
    if not isinstance(doc.get("totals"), dict):
        return "has no totals object"
    totals = doc["totals"]
    # Reject non-finite floats and lone surrogates up front: `inf`/`nan` would poison
    # index.json, and `ensure_ascii=False` + UTF-8 encoding proves the document can
    # actually be written to disk. `UnicodeEncodeError` subclasses `ValueError`, so it
    # must be caught first to keep its own message accurate.
    try:
        json.dumps(doc, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return "contains characters that cannot be encoded as UTF-8"
    except ValueError:
        return "contains a non-finite number"
    except RecursionError:
        return "is nested too deeply"
    # `totals` subkeys are additive (docs/format.md): missing (or null) subkeys default
    # to 0 for the index summary, while present non-numeric values are rejected.
    bad_totals = [
        key
        for key in _TOTAL_NUMERIC_KEYS
        if key in totals and totals[key] is not None and not _num_field(totals[key])
    ]
    if bad_totals:
        return f"has totals without numeric {', '.join(bad_totals)}"
    # Fill missing/null numeric totals from actual events (never write authoritative
    # zeros over real events, which would also hide the session from /api/sessions).
    computed = _derived_totals(doc)
    for key in _TOTAL_NUMERIC_KEYS:
        if totals.get(key) is None:
            totals[key] = computed[key]
    for rkey in ("errorsBySource", "errorsByClass"):
        if rkey in totals and (
            not isinstance(totals[rkey], dict)
            or not all(_num_field(v) for v in totals[rkey].values())
        ):
            return f"has malformed totals.{rkey} (expected an object of numeric counts)"
    for okey in _TOTAL_OPT_NUM_KEYS:
        if not _opt_num_ok(totals, okey):
            return f"has non-numeric totals.{okey}"

    # session fields strict in the viewer's zod schema
    for skey in ("durationMs",):
        if not _opt_num_ok(session, skey):
            return f"has non-numeric session.{skey}"
    if "models" in session and (not isinstance(session["models"], list) or not all(isinstance(m, str) for m in session["models"])):
        return "has non-array or non-string session.models"
    if "skippedLines" in session and session["skippedLines"] is not None and not _nonneg_int_field(session["skippedLines"]):
        return "has negative or non-integer session.skippedLines"
    for skey in ("pathMode", "outcome", "role", "parentSessionId", "cliVersion"):
        if not _opt_str_ok(session, skey):
            return f"has non-string session.{skey}"
    if not _opt_bool_ok(session, "truncated"):
        return "has non-boolean session.truncated"

    if not isinstance(doc.get("events"), list):
        return "has no events array"
    for ev in doc["events"]:
        if (
            not isinstance(ev, dict)
            or not isinstance(ev.get("kind"), str)
            or not ev["kind"]
            or not _num_field(ev.get("t"))
            or ev["t"] < 0
        ):
            return "has malformed events entries (each event needs a string kind and non-negative numeric t)"
        for ikey in _EVENT_OPT_INT:
            if ikey in ev and ev[ikey] is not None and not _int_field(ev[ikey]):
                return f"has non-integer events[].{ikey}"
        for nkey in _EVENT_OPT_NUM:
            if not _opt_num_ok(ev, nkey):
                return f"has non-numeric events[].{nkey}"
        for skey in _EVENT_OPT_STR:
            if not _opt_str_ok(ev, skey):
                return f"has non-string events[].{skey}"
        if "agent" in ev and ev["agent"] is not None and not isinstance(ev["agent"], str):
            return "has non-string events[].agent"
        if not _opt_bool_ok(ev, "err") or not _opt_bool_ok(ev, "thinking") or not _opt_bool_ok(ev, "retry"):
            return "has non-boolean events[] flag"
        # zod declares targets: z.array(...).optional() — explicit null also fails zod.
        if "targets" in ev:
            targets = ev["targets"]
            if not isinstance(targets, list):
                return "has non-array events[].targets"
            for t in targets:
                if not isinstance(t, dict) or t.get("touch") not in _TOUCHES:
                    return "has malformed events[].targets (each needs touch hit/read/edit)"
                if "file" in t and t["file"] is not None and not _nonneg_int_field(t["file"]):
                    return "has invalid target file index"
                if "scope" in t and t["scope"] != "outside":
                    return "has invalid target scope"
                if not _opt_str_ok(t, "label"):
                    return "has non-string target label"

    repos = doc.get("repos", [])
    prs = doc.get("prs", [])
    files = doc.get("files", [])
    if not isinstance(repos, list) or not isinstance(prs, list) or not isinstance(files, list):
        return "has non-array repos/prs/files"
    if not all(isinstance(r, dict) and isinstance(r.get("name"), str) and isinstance(r.get("id"), str) for r in repos):
        return "has malformed repos entries"
    if not all(isinstance(f, dict) and _int_field(f.get("id")) and isinstance(f.get("repo"), str) and isinstance(f.get("path"), str) for f in files):
        return "has malformed files entries (each file needs integer id, string repo and path)"
    for f in files:
        for nk in ("reads", "edits", "hits"):
            if not _opt_num_ok(f, nk):
                return f"has non-numeric files[].{nk}"
    if not all(
        isinstance(pr, dict)
        and isinstance(pr.get("provider"), str)
        and _num_field(pr.get("number"))
        and isinstance(pr.get("url"), str)
        and _int_field(pr.get("seq"))
        for pr in prs
    ):
        return "has malformed prs entries"
    return None


def cmd_agents(_args: argparse.Namespace) -> int:
    homes = discover.Homes.default()
    present = homes.present()
    for agent in discover.AGENTS:
        paths = present.get(agent)
        mark = "●" if paths else "○"
        print(f"  {mark} {agent:<15} {', '.join(map(str, paths)) if paths else _dim('not found')}")
    return 0


# --------------------------------------------------------------------------- cache
def _human_bytes(n: int) -> str:
    n = max(0, int(n))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def cmd_cache_status(args: argparse.Namespace) -> int:
    from .store import cache_status

    try:
        data = cache_status(agent=args.agent)
    except ValueError as exc:
        print(f"agentplay: invalid --agent {args.agent!r}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    print(f"Cache root: {data.get('cacheRoot', '')}")
    agents = data.get("agents") or {}
    if not agents:
        print("No managed caches found.")
    for name, info in sorted(agents.items()):
        files = int(info.get("files", 0))
        size_bytes = int(info.get("bytes", 0))
        print(f"  {name:<16} {files:>6} file(s)  {_human_bytes(size_bytes)} ({size_bytes} bytes)")
    return 0


def cmd_cache_clear(args: argparse.Namespace) -> int:
    from .store import clear_cache

    if not args.agent and not args.all:
        print(
            "agentplay: refusing to clear caches without an explicit scope; "
            "pass --agent <name> or --all.",
            file=sys.stderr,
        )
        return 2
    try:
        data = clear_cache(agent=args.agent if not args.all else None)
    except ValueError as exc:
        print(f"agentplay: invalid --agent {args.agent!r}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    cleared = data.get("cleared") or []
    freed = int(data.get("bytesFreed", 0))
    scope = ", ".join(str(c) for c in cleared) if cleared else "nothing"
    print(f"Cleared {len(cleared)} cache item(s) ({scope}) from {data.get('cacheRoot', '')}; "
          f"freed {_human_bytes(freed)} ({freed} bytes).")
    return 0


# --------------------------------------------------------------------------- parser
def _build_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--since", help="only sessions changed since (30d, 12h, 2w, YYYY-MM-DD)")
    p.add_argument("--agents", help=f"comma-separated subset of: {', '.join(discover.AGENTS)}")
    p.add_argument("--rebuild", action="store_true", help="rebuild every selected map")
    p.add_argument("--path-mode", default="relative", choices=["relative", "dirs_only", "hashed"],
                   help="how file paths are recorded in maps (default: relative)")
    p.add_argument("--limit", type=_positive_int, help="newest N sessions only")
    p.add_argument("--no-titles", action="store_true", help="don't keep local session titles in the index")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="agentplay",
        description="Replay your coding-agent sessions as a map and a timeline. Local only.",
    )
    ap.add_argument("--version", action="version", version=f"agentplay {__version__}")
    ap.add_argument("-v", "--verbose", action="store_true")
    # Also accepted after the subcommand. SUPPRESS leaves the top-level value alone
    # when it isn't repeated there.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd")

    v = sub.add_parser("view", parents=[common], help="build maps and open the viewer (default)")
    _build_flags(v)
    v.add_argument("--port", type=_port_number, default=7317)
    v.add_argument("--no-open", action="store_true", help="don't open a browser")
    v.add_argument("--no-build", action="store_true", help="serve what's already built")
    v.set_defaults(fn=cmd_view)

    b = sub.add_parser("build", parents=[common], help="build maps for new or changed sessions")
    _build_flags(b)
    b.add_argument("--json", action="store_true")
    b.set_defaults(fn=cmd_build)

    ls = sub.add_parser("list", parents=[common], help="list built sessions")
    ls.add_argument("--limit", type=_positive_int)
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(fn=cmd_list)

    rx = sub.add_parser("reindex", parents=[common],
                        help="rebuild the index from maps/ (use when list looks wrong)")
    rx.add_argument("--force", action="store_true",
                    help="rebuild even when maps/ is empty and the index is not")
    rx.set_defaults(fn=cmd_reindex)

    e = sub.add_parser("export", parents=[common], help="write one session's map to a file you can share or open elsewhere")
    e.add_argument("session", help="session id (or a unique suffix of one)")
    e.add_argument("-o", "--output", help="output path (.json or .json.gz)")
    e.add_argument(
        "--path-mode",
        choices=["relative", "dirs_only", "hashed"],
        default=None,
        help="redact file names in the exported copy (does not change your local store)",
    )
    e.add_argument("--strip-remote", action="store_true", help="omit repos[].remote from the exported copy")
    e.set_defaults(fn=cmd_export)

    im = sub.add_parser("import", parents=[common], help="add map files (someone else's, or another machine's) to your local store")
    im.add_argument("files", nargs="+", help=".json or .json.gz map files")
    im.add_argument("--title", help="title to show in the session list")
    im.add_argument(
        "--force",
        action="store_true",
        help=(
            "replace an existing session with the same id when its content differs, "
            "or when only its map file is left on disk (no index row)"
        ),
    )
    im.set_defaults(fn=cmd_import)

    a = sub.add_parser("agents", parents=[common], help="show which agents were found on this machine")
    a.set_defaults(fn=cmd_agents)

    c = sub.add_parser("cache", help="inspect or clear managed decode caches (never touches maps/)")
    csub = c.add_subparsers(dest="cache_cmd", required=True)
    cs = csub.add_parser("status", parents=[common], help="show cache files and sizes per agent")
    cs.add_argument("--agent", help="only show this agent's cache")
    cs.add_argument("--json", action="store_true", help="print raw status JSON")
    cs.set_defaults(fn=cmd_cache_status)
    cc = csub.add_parser("clear", parents=[common], help="clear one agent's cache, or all with --all")
    scope = cc.add_mutually_exclusive_group()
    scope.add_argument("--agent", help="only clear this agent's cache")
    scope.add_argument("--all", action="store_true", help="clear every managed agent cache")
    cc.add_argument("--json", action="store_true", help="print raw clear result JSON")
    cc.set_defaults(fn=cmd_cache_clear)
    return ap


def _utf8_stdio() -> None:
    """Write UTF-8 to a pipe or file, whatever the locale says.

    On Windows a redirected stream falls back to the ANSI code page (cp1252),
    which cannot encode the marks we print (`●`, `→`) or a session title in most
    scripts, so `agentplay agents | ...` and any agent running us crashed. A
    console is left alone: it already takes Unicode.
    """
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    ap = parser()
    args = ap.parse_args(argv)
    _utf8_stdio()
    _configure_logging(args.verbose)
    if not sys.warnoptions:
        # Python's advice for applications: warnings (from dependencies, or from
        # parsing a transcript's own code) are not the user's to act on.
        # `-W` or PYTHONWARNINGS still opts back in.
        warnings.simplefilter("ignore")
    if not getattr(args, "fn", None):
        args = ap.parse_args(["view", *(sys.argv[1:] if argv is None else argv)])
    try:
        rv = args.fn(args)
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        # Disk/bind failures surface as one stderr line and exit 1, never a traceback.
        print(f"agentplay: {exc}", file=sys.stderr)
        return 1
    if isinstance(rv, pipeline.BuildReport):
        # Machine callers must not see exit 0 when sessions failed to build.
        # Normal filtered skips (skipped > 0 with failed == 0) still exit 0.
        return 1 if rv.failed else 0
    return 0 if rv is None else int(rv)


if __name__ == "__main__":
    sys.exit(main())
