"""Small shared helpers."""

from __future__ import annotations

import contextlib
import logging

logger = logging.getLogger("agentplay")


def cli_positional_args(words: list[str], value_opts: frozenset[str] = frozenset()) -> list[str]:
    """Positional tokens after a CLI program name, skipping options and their values.

    ``value_opts`` lists exact option tokens that consume the next word (for example
    ``"-R"`` or ``"--repo"``). Attached forms (``--repo=x`` or ``-Rowner/repo``) and
    bare boolean flags are skipped without eating the next positional word.
    """
    out: list[str] = []
    i = 0
    n = len(words)
    while i < n:
        w = words[i]
        if w == "--":
            out.extend(words[i + 1 :])
            break
        if w.startswith("-") and w != "-":
            if w in value_opts and i + 1 < n:
                i += 2
                continue
            i += 1
            continue
        out.append(w)
        i += 1
    return out


class captured(contextlib.AbstractContextManager):  # noqa: N801 - reads like suppress()
    """Suppress and log any exception raised inside the block.

    Used on best-effort paths (metadata, enrichment) where one odd record must
    never fail a whole map build. The exception is logged at debug level so
    ``--verbose`` surfaces it.
    """

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            return False
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            return False
        logger.debug("suppressed %s: %s", exc_type.__name__, exc)
        return True
