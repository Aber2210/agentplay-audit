"""Shared constants and error types for coding-agent source adapters.

Holds the session byte cap and its error type. Every source emits source-prefixed
session ids (``local:{agent}:{file_stem}``) so collisions across sources are
impossible.
"""

from __future__ import annotations

# Hard backstop only: a transcript larger than this is rejected rather than
# parsed. It exists to catch pathological multi-GB transcripts that would
# exhaust memory, and is set high so a normal-but-heavy session never trips it.
MAX_SESSION_BYTES = 512 * 1024 * 1024  # 512 MiB (shared source + build cap)


class OversizedSessionError(Exception):
    """A session's raw transcript exceeds ``MAX_SESSION_BYTES``.

    Raised by the local source while it reads a session (and any subagent
    transcripts merged into it) when the combined size passes the cap. The
    transcript is not parsed.
    """


class NoParserError(Exception):
    """A session's agent type has no registered span parser in ``_PARSER_BY_AGENT``."""


__all__ = ["MAX_SESSION_BYTES", "NoParserError", "OversizedSessionError"]
