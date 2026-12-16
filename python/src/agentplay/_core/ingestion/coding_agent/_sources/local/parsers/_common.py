"""Small shared helpers for the per-agent parsers.

Only the pieces that were byte-identical (or would drift) across every parser
live here: the argument digest used to keep tool span ids unique, and the
pre-truncation `file_path` stamp the builder falls back to when `input.value`
was cut mid-JSON.
"""

from __future__ import annotations

import hashlib

# Cap on a single span attribute string (input/value/output); every parser
# truncates at the same width so stored maps stay bounded.
TRUNCATE = 2000


def arg_digest(value: str, length: int = 8) -> str:
    """Short, deterministic digest of a tool call's argument blob.

    Used in a span id where the transcript gives no call id: two calls to the
    same tool in the same second then stay distinct, without a counter that
    would renumber spans on every rebuild and change `content_hash`.
    """
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:length]


def file_path_attribute(args: object) -> dict[str, str]:
    """`{"file_path": ...}` when the call carries a path, else `{}`.

    Stamped onto the span *before* `input.value` is truncated so the builder can
    resolve the touched file even when the truncated JSON no longer parses.
    """
    if not isinstance(args, dict):
        return {}
    for key in ("file_path", "notebook_path", "path"):
        value = args.get(key)
        if isinstance(value, str) and value:
            return {"file_path": value}
    return {}


__all__ = ["TRUNCATE", "arg_digest", "file_path_attribute"]
