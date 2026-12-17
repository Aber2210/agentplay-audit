"""Decode agents that keep sessions in a database into NDJSON transcripts.

OpenCode (``opencode.db``), Cursor CLI/agent (``store.db``), Cursor IDE composer
chats (``state.vscdb``), Kiro (session directories) and Trae (workspaceStorage
``state.vscdb``) do not write one plain file per session. Each ``find_*_candidates``
generator below decodes those stores and writes one NDJSON transcript per session
into a local cache under ``~/.agentplay/cache/<agent>/``, which the parsers in
``agentplay._core`` then read like any other transcript. Consuming the generator
performs the writes.

Everything here is read-only against the agent's own files: SQLite stores are
opened ``mode=ro&immutable=1`` or copied to a temp dir first. Nothing here makes a
network call.

The implementation is split per agent (``_opencode``, ``_cursor_store``,
``_cursor_composer``, ``_kiro``, ``_trae``) over shared primitives in ``_common``.
This facade re-exports the public finders plus the private helpers that ``discover``
and the regression tests reach for.
"""

from __future__ import annotations

from ._common import (
    AgentKind,
    HomeSpec,
    Session,
    _pin_cache_mtime,  # noqa: F401
    _read_stamp,  # noqa: F401
    _safe_component,  # noqa: F401
    _sqlite_ro_uri,  # noqa: F401
    _warn_once,  # noqa: F401
    _warn_unreadable_db,  # noqa: F401
    _warned,  # noqa: F401
    _write_bytes_private,  # noqa: F401
    _write_digest,  # noqa: F401
    _write_private,  # noqa: F401
    _write_stamp,  # noqa: F401
    cache_root,
)
from ._cursor_composer import (
    _CURSOR_COMPOSER_HOME_LABEL,  # noqa: F401
    _CURSOR_CONTEXT_PATH_CAP,  # noqa: F401
    _cursor_bubble_to_messages,  # noqa: F401
    _cursor_composer_context_paths,  # noqa: F401
    _cursor_composer_cwd,  # noqa: F401
    _cursor_composer_last_activity_ms,  # noqa: F401
    _cursor_read_composers,  # noqa: F401
    _default_cursor_state_db,  # noqa: F401
    _default_state_db_path,  # noqa: F401
    cursor_composer_cache_root,
    find_cursor_composer_candidates,
)
from ._cursor_store import (
    _CURSOR_F_CHILD_ID,  # noqa: F401
    _CURSOR_F_CONTEXT,  # noqa: F401
    _CURSOR_F_CTX_USED,  # noqa: F401
    _CURSOR_F_CTX_WINDOW,  # noqa: F401
    _CURSOR_F_SURFACE,  # noqa: F401
    _CURSOR_F_TIMEZONE,  # noqa: F401
    _CURSOR_F_UPDATED_AT,  # noqa: F401
    _CURSOR_F_WORKSPACE_URI,  # noqa: F401
    _cursor_decode_meta,  # noqa: F401
    _cursor_last_message_model,  # noqa: F401
    _cursor_parse_protobuf,  # noqa: F401
    _cursor_read_copied,  # noqa: F401
    _cursor_read_store_db,  # noqa: F401
    _cursor_read_varint,  # noqa: F401
    _cursor_uri_to_path,  # noqa: F401
    _cursor_utf8,  # noqa: F401
    _find_cursor_store_dbs,  # noqa: F401
    cursor_store_cache_root,
    find_cursor_store_candidates,
)
from ._kiro import (
    _kiro_cwd,  # noqa: F401
    _kiro_read_events,  # noqa: F401
    _kiro_source_mtime,  # noqa: F401
    _kiro_synthesize,  # noqa: F401
    find_kiro_candidates,
    kiro_cache_root,
)
from ._opencode import (
    _opencode_db,  # noqa: F401
    _opencode_json,  # noqa: F401
    _opencode_synthesize,  # noqa: F401
    find_opencode_candidates,
    opencode_cache_root,
)
from ._trae import (
    TRAE_MEMENTO_KEY,  # noqa: F401
    _trae_ms_to_iso,  # noqa: F401
    _trae_read_blob,  # noqa: F401
    _trae_synthesize,  # noqa: F401
    _trae_workspace_path,  # noqa: F401
    find_trae_candidates,
    trae_cache_root,
)

__all__ = [
    "AgentKind",
    "HomeSpec",
    "Session",
    "cache_root",
    "cursor_composer_cache_root",
    "cursor_store_cache_root",
    "find_cursor_composer_candidates",
    "find_cursor_store_candidates",
    "find_kiro_candidates",
    "find_opencode_candidates",
    "find_trae_candidates",
    "kiro_cache_root",
    "opencode_cache_root",
    "trae_cache_root",
]
