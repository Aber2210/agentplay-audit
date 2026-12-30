"""Separator-agnostic handling of transcript paths.

Every path here arrives as a *string* recorded on someone else's machine, and on
Windows the two producers disagree:

* ``git rev-parse --show-toplevel`` — which the CLI stamps into the manifest's
  ``repo_roots`` — always emits forward slashes, even on Windows:
  ``C:/Users/Ada/repo``.
* tool-call file paths inside a transcript are whatever the agent saw, which on
  Windows is native and backslashed: ``C:\\Users\\Ada\\repo\\src\\main.py``.

The callers compare with ``"/"`` throughout (``startswith(root + "/")``,
``rstrip("/").rsplit("/", 1)``). Against a Windows pair those comparisons would
never match: file ops would stay unresolved, sessions would not be attributed to
a repo, and project names would be the whole path instead of its last segment.

Normalizing at the boundary keeps that POSIX-shaped code correct without
teaching every call site about backslashes. Deliberately string-only: these are
remote paths from another OS, so `pathlib` — which applies the *local*
platform's rules — would be wrong here.
"""

from __future__ import annotations


def to_posix(path: str) -> str:
    """Rewrite backslash separators as forward slashes, dropping trailing ones.

    Args:
        path: A path string produced on any platform.

    Returns:
        The path with ``/`` separators and no trailing separator; a bare root
        keeps its slash (``"/"`` stays ``"/"``).

    Example:
        >>> to_posix("C:\\\\Users\\\\Ada\\\\repo\\\\")
        'C:/Users/Ada/repo'
        >>> to_posix("/home/ada/repo")
        '/home/ada/repo'
    """
    if not path:
        return path
    normalized = path.replace("\\", "/")
    stripped = normalized.rstrip("/")
    return stripped or normalized[:1]


def basename(path: str) -> str:
    """Last segment of a path, whichever separator it uses.

    Replaces the POSIX-only ``path.rstrip("/").rsplit("/", 1)[-1]`` idiom, which
    hands back the *entire* string for a backslashed Windows path — surfacing
    ``C:\\Users\\Ada\\repo`` as a project name instead of ``repo``.

    Args:
        path: A path string produced on any platform.

    Returns:
        The final segment, or ``""`` when the input is empty.

    Example:
        >>> basename("C:\\\\Users\\\\Ada\\\\repo")
        'repo'
        >>> basename("/home/ada/repo/")
        'repo'
    """
    return to_posix(path).rsplit("/", 1)[-1] if path else ""
