"""Decode agents that keep sessions in a database into NDJSON transcripts.

OpenCode (``opencode.db``), Cursor CLI/agent (``store.db``), Cursor IDE composer
chats (``state.vscdb``), Kiro (session directories) and Trae (workspaceStorage
``state.vscdb``) do not write one plain file per session. Each ``find_*_candidates``
generator below decodes those stores and writes one NDJSON transcript per session
into a local cache under ``~/.agentplay/cache/<agent>/``, which the parsers in
``agentplay._core`` then read like any other transcript. Consuming the generator
performs the writes.

Everything here is read-only against the agent's own files: SQLite stores are
copied (with WAL sidecars) to a private temp dir first, or opened ``mode=ro``. Nothing here makes a
network call.

The implementation is split per agent (``_opencode``, ``_cursor_store``,
``_cursor_composer``, ``_kiro``, ``_trae``) over shared primitives in ``_common``.
This facade exposes only the public finders/cache roots; callers that need
internals import them from the owning submodule.
"""

from __future__ import annotations

from ._common import (
    AgentKind,
    HomeSpec,
    Session,
    cache_root,
)
from ._cursor_composer import (
    cursor_composer_cache_root,
    default_state_db_path,
    find_cursor_composer_candidates,
)
from ._cursor_store import (
    cursor_store_cache_root,
    find_cursor_store_candidates,
)
from ._kiro import (
    find_kiro_candidates,
    kiro_cache_root,
)
from ._opencode import (
    find_opencode_candidates,
    opencode_cache_root,
)
from ._trae import (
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
    "default_state_db_path",
    "find_cursor_composer_candidates",
    "find_cursor_store_candidates",
    "find_kiro_candidates",
    "find_opencode_candidates",
    "find_trae_candidates",
    "kiro_cache_root",
    "opencode_cache_root",
    "trae_cache_root",
]
