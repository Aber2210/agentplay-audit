"""Cursor IDE composer materializer: NDJSON per chat from global ``state.vscdb``."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from ._common import (
    AgentKind,
    Session,
    _new_tmp_file,
    _pin_cache_mtime,
    _safe_component,
    _warn_unreadable_db,
    _write_bytes_private,
    cache_root,
    logger,
)
from ._cursor_store import _cursor_last_message_model, _cursor_uri_to_path


def default_state_db_path() -> Path:
    """Cursor's global ``state.vscdb`` for the current OS."""
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "Cursor" / "User" / "globalStorage" / "state.vscdb"


# ----- Discovery: Cursor IDE composers (state.vscdb) -------------------------
#
# The IDE keeps composer chats in its global ``state.vscdb`` rather than in a
# per-session store.db. They are synthesized into the same NDJSON shape as
# store.db (``cursor_store_session`` header + messages) so one parser handles both.

def cursor_composer_cache_root() -> Path:
    return cache_root() / "cursor-composer"
_CURSOR_COMPOSER_HOME_LABEL = "cursor-ide"


def _default_cursor_state_db() -> Path:
    """Cursor's global ``state.vscdb``."""
    return default_state_db_path()


def _cursor_composer_cwd(composer: dict) -> str | None:
    """Workspace path from ``workspaceIdentifier.uri``, if present."""
    ws = composer.get("workspaceIdentifier")
    if not isinstance(ws, dict):
        return None
    uri = ws.get("uri")
    if isinstance(uri, dict):
        for key in ("fsPath", "path"):
            val = uri.get(key)
            if isinstance(val, str) and val:
                return val
        external = uri.get("external")
        if isinstance(external, str) and external:
            return _cursor_uri_to_path(external)
    elif isinstance(uri, str) and uri:
        return _cursor_uri_to_path(uri)
    return None


_CURSOR_CONTEXT_PATH_CAP = 200


def _cursor_composer_context_paths(composer: dict) -> list[str]:
    """Structured file paths an IDE composer record references, for repo attribution.

    Composer chats rarely run ``git remote`` and rarely open a PR, and their
    transcripts carry few tool-call file paths - so all three git-free resolver tiers
    miss and the session ends up unattributed. Cursor does record real paths, just
    never anywhere the parser looks, and far more composer records carry one of
    these than carry a ``workspaceIdentifier`` cwd.

    Collected here, most-trustworthy first:

    * ``trackedGitRepos[].repoPath`` and ``gitWorktree`` roots — literal repo
      roots, so a leaf match is as good as a git remote;
    * ``newlyCreatedFiles[].uri`` — the dominant carrier in practice;
    * ``context.selections[].uri`` — files the user explicitly attached;
    * ``originalFileStates`` — whose dict KEYS are ``file://`` URIs of every
      file the session edited;
    * ``workspaceIdentifier.uri``, the same value ``_cursor_composer_cwd``
      returns, included because repo attribution reads file paths, not ``cwd``.

    For the same reason these travel as their own header field rather than being
    folded into ``cwd``.

    Ordering is preserved and duplicates dropped, so the strongest signal leads
    and the downstream tally sees each path once. Capped at
    ``_CURSOR_CONTEXT_PATH_CAP`` because ``originalFileStates`` grows with the
    session and the header must stay a single NDJSON line.

    Args:
        composer: One decoded ``composerData:`` record.

    Returns:
        Absolute path strings (``file://`` scheme stripped, percent-decoded), or
        ``[]`` when the record references none. A Windows URI decodes with a
        leading slash before the drive (``/C:/Users/...``); harmless here because
        the consuming tier matches path SEGMENTS, not prefixes.
    """
    out: list[str] = []
    seen: set[str] = set()

    def each(node: object) -> list:
        """Iterate only a genuine list.

        ``x or []`` still hands a truthy SCALAR straight to ``for``, and the
        resulting TypeError escapes ``_cursor_read_composers`` — which catches
        only OSError/sqlite3.Error — so one malformed record would abort composer
        discovery for the whole machine, not just skip itself.
        """
        return node if isinstance(node, list) else []

    def add(value: object) -> None:
        if not isinstance(value, str) or not value:
            return
        path = _cursor_uri_to_path(value) if value.startswith("file://") else value
        if not path or path in seen:
            return
        seen.add(path)
        out.append(path)

    def add_uri(node: object) -> None:
        """A vscode URI, stored either as an object or a bare string."""
        if isinstance(node, dict):
            for key in ("fsPath", "path", "external"):
                if isinstance(node.get(key), str) and node[key]:
                    add(node[key])
                    return
        elif isinstance(node, str):
            add(node)

    for repo in each(composer.get("trackedGitRepos")):
        if isinstance(repo, dict):
            add(repo.get("repoPath"))
    worktree = composer.get("gitWorktree")
    if isinstance(worktree, dict):
        add(worktree.get("worktreePath"))
        add(worktree.get("mainWorktreePath"))
    for created in each(composer.get("newlyCreatedFiles")):
        if isinstance(created, dict):
            add_uri(created.get("uri"))
    context = composer.get("context")
    if isinstance(context, dict):
        for selection in each(context.get("selections")):
            if isinstance(selection, dict):
                add_uri(selection.get("uri"))
    states = composer.get("originalFileStates")
    if isinstance(states, dict):
        for key in states:
            add(key)
    workspace = composer.get("workspaceIdentifier")
    if isinstance(workspace, dict):
        add_uri(workspace.get("uri"))

    return out[:_CURSOR_CONTEXT_PATH_CAP]


def _cursor_bubble_to_messages(bubble: dict, key_tail: str | None = None) -> list[dict]:
    """One IDE bubble → zero-or-more NDJSON messages the store parser understands.

    The bubble's ``createdAt`` (an ISO-8601 UTC string in real state.vscdb data,
    e.g. ``"2025-10-02T06:43:45.379Z"``) is forwarded onto every emitted message
    because it is the only per-message timestamp Cursor persists, and the parser
    times each turn from it. Store.db (CLI/ACP) messages carry no equivalent.
    """
    btype = bubble.get("type")
    text = bubble.get("text") if isinstance(bubble.get("text"), str) else ""
    raw_bid = bubble.get("bubbleId")
    bubble_id = raw_bid if isinstance(raw_bid, str) and raw_bid else None
    created_at = bubble.get("createdAt") if isinstance(bubble.get("createdAt"), str) else None
    model = None
    mi = bubble.get("modelInfo")
    if isinstance(mi, dict) and isinstance(mi.get("modelName"), str):
        model = mi["modelName"]
    provider = {"cursor": {"modelName": model}} if model else None

    out: list[dict] = []
    if btype == 1:  # user
        msg: dict = {"role": "user", "content": text}
        if bubble_id:
            msg["id"] = bubble_id
        if created_at:
            msg["createdAt"] = created_at
        if provider:
            msg["providerOptions"] = provider
        out.append(msg)
        return out

    # assistant (type 2) and anything else with signal
    tfd = bubble.get("toolFormerData")
    parts: list[dict] = []
    if text:
        parts.append({"type": "text", "text": text})
    tool_name = None
    tool_call_id = None
    tool_args: dict | str = {}
    tool_result = None
    tool_error = False
    if isinstance(tfd, dict) and tfd:
        name = tfd.get("name") or tfd.get("toolName")
        if isinstance(name, str) and name:
            tool_name = name
            raw_tc_id = tfd.get("toolCallId")
            if isinstance(raw_tc_id, str) and raw_tc_id:
                tool_call_id = raw_tc_id
            else:
                # Never fall back to a constant `call-x`: id-less tool bubbles in
                # the same session would collide and merge results across calls.
                # Prefer bubbleId, then the SQL key's tail segment, then a digest.
                seed = bubble_id or key_tail
                if not seed:
                    blob = json.dumps(
                        {"t": text, "tfd": tfd}, sort_keys=True, default=str, separators=(",", ":")
                    )
                    seed = hashlib.blake2s(blob.encode("utf-8"), digest_size=8).hexdigest()
                tool_call_id = f"call-{seed}"
            raw_args = tfd.get("params") if tfd.get("params") is not None else tfd.get("rawArgs")
            if isinstance(raw_args, dict):
                tool_args = raw_args
            elif isinstance(raw_args, str) and raw_args:
                try:
                    parsed = json.loads(raw_args)
                    tool_args = parsed if isinstance(parsed, dict) else {"raw": raw_args}
                except (TypeError, ValueError):
                    tool_args = {"raw": raw_args}
            parts.append(
                {
                    "type": "tool-call",
                    "toolCallId": tool_call_id,
                    "toolName": tool_name,
                    "args": tool_args,
                }
            )
            result = tfd.get("result")
            if result is not None:
                tool_result = result if isinstance(result, str) else json.dumps(result)
            status = tfd.get("status") or tfd.get("state")
            if (
                (
                    isinstance(status, str)
                    and ("error" in status.lower() or "fail" in status.lower())
                )
                or tfd.get("error")
                or tfd.get("isError")
            ):
                tool_error = True

    if not parts and not tool_name:
        return out

    asst: dict = {"role": "assistant", "content": parts}
    if bubble_id:
        asst["id"] = bubble_id
    if created_at:
        asst["createdAt"] = created_at
    if provider:
        asst["providerOptions"] = provider
    out.append(asst)

    if tool_name and tool_call_id is not None and tool_result is not None:
        tool_msg: dict = {
            "role": "tool",
            "content": [
                {
                    "type": "tool-result",
                    "toolCallId": tool_call_id,
                    "result": tool_result,
                    "isError": tool_error,
                }
            ],
        }
        if created_at:
            tool_msg["createdAt"] = created_at
        out.append(tool_msg)
    return out


def _composer_item(
    con: sqlite3.Connection, key: object, value: object
) -> tuple[dict, list[dict]] | None:
    """Decode one ``composerData:`` row and its bubbles into ``(header, messages)``."""
    if not isinstance(key, str) or not key.startswith("composerData:"):
        return None
    composer_id = key.split(":", 1)[1]
    if not composer_id or composer_id == "empty-state-draft":
        return None
    try:
        raw = value.decode() if isinstance(value, bytes) else value
        composer = json.loads(raw)
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(composer, dict):
        return None
    try:
        # Range, not LIKE (`ESCAPE` / case-insensitive collation disable the index).
        prefix = f"bubbleId:{composer_id}:"
        bcur = con.execute(
            "SELECT key, value FROM cursorDiskKV WHERE key >= ? AND key < ?",
            (prefix, prefix[:-1] + ";"),
        )
    except sqlite3.Error:
        return None
    # Sort by (bubble timestamp key, original row index): index tiebreak preserves
    # exact stable-sort order without comparing bubble dicts or key tails.
    scored: list[tuple[tuple[int, float], int, str, dict]] = []
    try:
        for idx, (bkey, bval) in enumerate(bcur):
            try:
                braw = bval.decode() if isinstance(bval, bytes) else bval
                bubble = json.loads(braw)
            except (TypeError, ValueError, UnicodeDecodeError):
                continue
            if isinstance(bubble, dict):
                tail = bkey.rsplit(":", 1)[-1] if isinstance(bkey, str) else ""
                scored.append((_bubble_sort_key(bubble), idx, tail, bubble))
    except sqlite3.Error:
        return None
    finally:
        bcur.close()
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]))

    bubbles = [item[3] for item in scored]
    model = None
    mc = composer.get("modelConfig")
    if isinstance(mc, dict) and isinstance(mc.get("modelName"), str):
        model = mc["modelName"]
    created = composer.get("createdAt")
    updated = _cursor_composer_last_activity_ms(composer, bubbles)
    header: dict = {
        "agentId": composer_id,
        "name": composer.get("name") if isinstance(composer.get("name"), str) else None,
        "createdAt": created if isinstance(created, int) else None,
        "updatedAt": updated if isinstance(updated, int) else None,
        "surface": "ide",
        "timezone": None,
        "cwd": _cursor_composer_cwd(composer),
        **(
            {"contextFiles": _ctx_paths}
            if (_ctx_paths := _cursor_composer_context_paths(composer))
            else {}
        ),
        "contextUsed": composer.get("contextTokensUsed")
        if isinstance(composer.get("contextTokensUsed"), int)
        else None,
        "contextWindow": composer.get("contextTokenLimit")
        if isinstance(composer.get("contextTokenLimit"), int)
        else None,
    }
    if model:
        header["model"] = model

    messages: list[dict] = []
    for item in scored:
        messages.extend(_cursor_bubble_to_messages(item[3], key_tail=item[2]))
    if not messages:
        return None
    return header, messages


def _cursor_read_composers(
    db_path: Path,
) -> Iterator[tuple[dict, list[dict]]]:
    """Stream ``(header, messages)`` per composer with ≥1 bubble from ``state.vscdb``.

    Uses bounded ``fetchmany`` batches and per-composer bubble queries rather than
    buffering every row of ``cursorDiskKV`` in memory. Closes every cursor and the
    connection (via ``ExitStack`` LIFO, after temp-dir registration) before any
    copied snapshot directory is removed. Never raises; decode/query errors on a
    recognised store are skipped quietly, connect/copy errors warn once.
    """
    if not db_path.is_file():
        return
    try:
        with contextlib.ExitStack() as stack:
            con: sqlite3.Connection | None = None
            try:
                # Read the LIVE store, read-only: a deferred read transaction on WAL
                # is a genuine snapshot and never blocks Cursor's own writers.
                con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
                con.execute("BEGIN DEFERRED")
            except sqlite3.Error:
                # Close any partially opened handle before rebinding `con` so a
                # failed `BEGIN DEFERRED` never leaks the first connection.
                if con is not None:
                    con.close()
                    con = None
                tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="cursor_composer_"))
                copy = Path(tmp) / "state.vscdb"
                shutil.copy2(db_path, copy)
                for suffix in ("-wal", "-shm"):
                    side = Path(str(db_path) + suffix)
                    if side.is_file():
                        shutil.copy2(side, Path(str(copy) + suffix))
                con = sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro", uri=True)
            # Registered AFTER TemporaryDirectory: LIFO runs con.close() first.
            stack.callback(con.close)
            try:
                ccur = con.execute(
                    "SELECT key, value FROM cursorDiskKV WHERE key >= ? AND key < ?",
                    ("composerData:", "composerData;"),
                )
            except sqlite3.Error:
                return
            try:
                while True:
                    batch = ccur.fetchmany(64)
                    if not batch:
                        break
                    for key, value in batch:
                        item = _composer_item(con, key, value)
                        if item is not None:
                            yield item
            finally:
                ccur.close()
    except (OSError, sqlite3.Error) as exc:
        _warn_unreadable_db("cursor_composer", db_path, exc)


def _bubble_sort_key(bubble: dict) -> tuple[int, float]:
    """Chronological key tolerant of mixed/missing bubble timestamps."""
    value = bubble.get("createdAt")
    if isinstance(value, bool):
        return (2, 0.0)
    if isinstance(value, (int, float)):
        return (0, float(value))
    if isinstance(value, str) and value:
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return (1, 0.0)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return (0, when.timestamp() * 1000)
    return (1, 0.0)


def _cursor_composer_last_activity_ms(composer: dict, bubbles: list[dict]) -> int | None:
    """Epoch-ms of a composer's newest real MESSAGE.

    The record-level ``lastUpdatedAt`` is not per-message truth. It is absent
    on most composer records, and it drifts in BOTH directions against the
    conversation's own messages: bumped without any message changing, and
    observed running days behind bubbles that kept arriving. Either direction
    makes it useless as a freshness signal.

    Bubble ``createdAt`` is the only per-message timestamp Cursor persists, so
    it is what "when did this session last do work" has to mean. Note the type
    split: bubbles carry an ISO-8601 STRING while the composer record carries
    epoch MILLISECONDS, which is why this returns ms and parses accordingly.

    Args:
        composer: The decoded ``composerData:`` record.
        bubbles: Its decoded ``bubbleId:`` records, in any order.

    Returns:
        Epoch milliseconds of the newest datable bubble; failing that the
        record's own fields, so a conversation whose bubbles carry no parseable
        timestamp still resolves to something real. None when nothing is
        datable at all — the caller must not substitute "now".
    """
    # None-sentinel, not 0: a bubble parsed as exactly epoch
    # zero is a real — if bizarre — timestamp, and a zero sentinel would
    # conflate it with "no datable bubble at all" and skip this branch.
    newest: int | None = None
    for bubble in bubbles:
        value = bubble.get("createdAt")
        if not isinstance(value, str) or not value:
            continue
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        ts = int(when.timestamp() * 1000)
        newest = ts if newest is None else max(newest, ts)
    if newest is not None:
        return newest
    for key in ("lastUpdatedAt", "conversationCheckpointLastUpdatedAt", "createdAt"):
        value = composer.get(key)
        if isinstance(value, int) and value > 0:
            return value
    return None


def find_cursor_composer_candidates(
    *,
    state_db: Path | None = None,
    cache_root: Path | None = None,
) -> Iterator[Session]:
    """Yield Sessions for IDE composer chats in ``state.vscdb``.

    Materializes the same ``cursor_store_session`` NDJSON shape as
    :func:`find_cursor_store_candidates`.
    """
    db_path = state_db or _default_cursor_state_db()
    root = (cache_root or cursor_composer_cache_root()) / _CURSOR_COMPOSER_HOME_LABEL
    for header, messages in _cursor_read_composers(db_path):
        session_id = header.get("agentId") or "session"
        if not header.get("model"):
            msg_model = _cursor_last_message_model(messages)
            if msg_model:
                header = {**header, "model": msg_model}

        rel = Path(f"{_safe_component(session_id, 'session')}.jsonl")
        abs_path = root / rel
        record = {"type": "cursor_store_session", **header}
        lines = [json.dumps(record, separators=(",", ":"))]
        lines.extend(json.dumps(m, separators=(",", ":")) for m in messages)
        data = ("\n".join(lines) + "\n").encode()
        cwd = header.get("cwd")
        # Split semantics: `updatedAt` is derived by
        # `_cursor_composer_last_activity_ms`, which already distinguishes
        # "no datable bubble" (None) from a genuine epoch-zero bubble (0) — so
        # it is read None-aware and a 0 is pinned as a real timestamp. Raw
        # record ints are different: a `createdAt: 0` means the field was
        # unset, exactly the way the derivation's own `> 0` gates read record
        # fields, so the fallback keeps the truthy gate.
        mtime_ms = header.get("updatedAt")
        if mtime_ms is None:
            mtime_ms = header.get("createdAt") or None

        # Readers take this file's FILESYSTEM mtime as the session's
        # timestamp, so rewriting every composer on every run would stamp all
        # of them "now" and re-qualify year-old conversations for the
        # look-back window. Skip the write when the bytes are identical, then
        # pin the mtime to the conversation's newest message.
        #
        # `prior_mtime` covers a conversation with no datable bubble AND no
        # record timestamp: there is nothing to pin to, so a later content
        # change would otherwise stamp it "now" and pull an undated
        # conversation into the look-back window. Keeping the timestamp the
        # file already had is the only honest choice.
        try:
            prior_mtime = abs_path.stat().st_mtime if abs_path.is_file() else None
        except OSError:
            prior_mtime = None
        try:
            unchanged = (
                abs_path.is_file()
                and abs_path.stat().st_size == len(data)
                and abs_path.read_bytes() == data
            )
        except OSError:
            unchanged = False
        if not unchanged:
            tmp_path: Path | None = None
            try:
                abs_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                # Atomic: unchanged files are never rewritten, so a .jsonl
                # truncated by a crash mid-write would otherwise be permanent.
                # Unique temp names prevent cross-process temp clobbering.
                tmp_path = _new_tmp_file(abs_path)
                _write_bytes_private(tmp_path, data)
                os.replace(tmp_path, abs_path)
            except OSError as exc:
                logger.debug("cursor_composer materialize failed %s: %s", abs_path, exc)
                if tmp_path is not None:
                    with contextlib.suppress(OSError):
                        tmp_path.unlink()
                continue
        if mtime_ms is None:
            # Undatable. Restore the timestamp the file already carried rather
            # than letting a rewrite advance it; a brand-new undated cache has
            # no prior evidence, so it keeps the write time and ages out of the
            # window normally instead of returning on every build.
            if prior_mtime is not None:
                # Through the verifying helper, not a bare suppressed utime.
                # An unverified restore has the same failure mode as an
                # unverified pin: the file silently keeps its write time and
                # the session re-qualifies on every build.
                if not _pin_cache_mtime(abs_path, prior_mtime * 1000):
                    logger.debug(
                        "cursor_composer: could not restore the previous cache "
                        "mtime for %s; this undated session will be re-read "
                        "on the next run until it can",
                        abs_path,
                    )
            else:
                logger.debug(
                    "cursor_composer: %s carries no datable message or record "
                    "timestamp; its cache keeps the write time",
                    abs_path,
                )
        elif not _pin_cache_mtime(abs_path, mtime_ms):
            # Do not skip the next write for a file whose timestamp we could
            # not pin. Silently continuing leaves the just-written mtime, which
            # is "now", and the unchanged-content guard would then make sure
            # this file is never revisited to correct it. Yield the session (the data is fine) but say so,
            # so a machine that cannot pin timestamps is diagnosable instead of
            # quietly leaving every session looking changed on each run.
            logger.debug(
                "cursor_composer: could not pin cache mtime for %s; this "
                "session will be re-read on the next run until it can",
                abs_path,
            )
        try:
            st = abs_path.stat()
        except OSError:
            continue
        try:
            # None = undated: the file's own (kept/restored) mtime is the only
            # evidence there is — and it is truer than the old `0 → 1970`
            # collapse this replaces.
            mtime = (
                datetime.fromtimestamp(mtime_ms / 1000, tz=UTC)
                if mtime_ms is not None
                else datetime.fromtimestamp(st.st_mtime, tz=UTC)
            )
        except (OverflowError, OSError, ValueError):
            mtime = datetime.fromtimestamp(st.st_mtime, tz=UTC)
        yield Session(
            agent=AgentKind.CURSOR,
            home_label=_CURSOR_COMPOSER_HOME_LABEL,
            abs_path=abs_path,
            rel_path=rel,
            size_bytes=st.st_size,
            mtime=mtime,
            cwd=Path(cwd) if cwd else None,
            secret_findings=[],
        )
