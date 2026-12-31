"""Shell command analysis for session maps: verbs, paths and verification.

Extracted from ``_builder_rules`` so the shell tokenizer, the network-path
guard and the verb normaliser live in one cohesive module. ``_builder_rules``
and ``builder`` import these helpers directly, keeping the original names.
"""

from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import urlsplit

_VERIFY_RE = re.compile(
    r"\b(pytest|go test|go vet|npm (?:run )?(?:test|build|lint)|pnpm (?:run )?(?:test|check|lint)"
    r"|yarn (?:test|build)|tsc\b|ruff|mypy|make (?:test|check)|cargo (?:test|clippy|check)"
    r"|vitest|jest|just test)"
)
_MULTI_VERBS = {
    "git",
    "gh",
    "aws",
    "npm",
    "pnpm",
    "yarn",
    "make",
    "cargo",
    "go",
    "uv",
    "just",
    "docker",
    "kubectl",
}

_ABS_PATH_RE = re.compile(r"(?<![\w.-])(/(?:[\w.@+-]+/)*[\w.@+-]+)")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_./@+-]+")
# A bare commit sha (`git show <sha>`, a conflict marker) is never a file path.
_HEX_RE = re.compile(r"[0-9a-f]{7,}")
_CD_RE = re.compile(r"^\s*cd\s+(['\"]?)([^'\";&|]+)\1")
_GIT_C_RE = re.compile(r"\bgit\s+-C\s+(['\"]?)([^'\"\s;&|]+)\1")


def _isabs(path: Any) -> bool:
    """`os.path.isabs`, but a rooted path like `/tmp/x` counts on every OS.

    Transcripts recorded on macOS, Linux or WSL carry POSIX paths. Windows
    stopped treating those as absolute in Python 3.13 (it now wants a drive or
    UNC root), which sent them down the relative-path branches.
    """
    if not isinstance(path, str):
        return False
    return os.path.isabs(path) or path.startswith(("/", "\\"))


def _is_remote_path(path: str) -> bool:
    """True for a UNC/device path: ``\\\\host\\share``, ``//host/share``,
    ``\\\\?\\…``, ``\\\\.\\…`` — including the mixed-separator spellings
    (``\\/host/share``, ``/\\host/share``) that Win32 also resolves as UNC.

    Reading one on Windows opens an SMB connection. Map paths come from
    transcripts, i.e. from whoever wrote the session, so probing them would let
    a poisoned transcript originate a network call — which the privacy contract
    says the tool never does. They are bucketed as ``outside-repo`` instead of
    being handed to the filesystem.
    """
    return path[:2].replace("/", "\\") == "\\\\"


# Commands that only prepare the shell. When one leads a sequence the verb belongs to
# what follows, or `cd x && make test` is filed under `cd` and `export A=1; pytest`
# under `export` — and a long-running tail gets attributed to the setup that preceded it.
_PREFIX_VERBS = {"cd", "export", "set", "unset", "source", "pushd", "popd"}

# `&&`, `||`, `;` and a newline sequence commands; a pipe does not
# (`cat x | grep y` is a grep).

# `for i in ...; do CMD; done` and `if ...; then CMD; fi` — the verb is the body's,
# not the shell keyword. `do`/`then` may follow a `;` or a newline. Opener and body
# keyword are separate so the keyword can be required to sit outside quoting.
_BLOCK_FORMS = (
    (re.compile(r"^(?:for|while|until)\b", re.S), re.compile(r"[;\n]\s*do\s+", re.S)),
    (re.compile(r"^if\b", re.S), re.compile(r"[;\n]\s*then\s+", re.S)),
)

# `$(...)` and backticks run their own commands; their words are never this line's verb.
# `P=$(uv tool dir)/x; find .` must be a `find`, not a `tool`.
_SUBSTITUTION_RE = re.compile(r"\$\([^()]*\)|`[^`]*`")


def _unquoted(line: str) -> list[bool]:
    """Per-character mask of where quoting is *not* in effect.

    A separator inside an argument is not a command boundary. Splitting on it
    hands the verb to a fragment of that argument, so ``cd "/private;token" &&
    pytest`` would be filed as ``token`` — a piece of a path written into the
    map, which the redaction contract forbids.

    Args:
        line: one shell command line.

    Returns:
        A list as long as ``line``: ``True`` for a character outside any
        quoting, ``False`` for a quote character, everything inside a matching
        pair, a backslash, and the character it escapes.
    """
    mask = [True] * len(line)
    quote = ""
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            mask[i] = False
            if ch == "\\" and quote == '"' and i + 1 < len(line):
                mask[i + 1] = False
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            mask[i] = False
        elif ch == "\\" and i + 1 < len(line):
            mask[i] = mask[i + 1] = False
            i += 2
            continue
        i += 1
    return mask


def _search_unquoted(pattern: re.Pattern[str], line: str) -> re.Match[str] | None:
    """First match of ``pattern`` in ``line`` lying wholly outside quoting, else None."""
    mask = _unquoted(line)
    for m in pattern.finditer(line):
        if all(mask[i] for i in range(m.start(), m.end())):
            return m
    return None


def _block_body(line: str) -> str | None:
    """Body of a ``for``/``while``/``until ... do`` or ``if ... then`` line, else None."""
    for opener, keyword in _BLOCK_FORMS:
        if opener.match(line) is None:
            continue
        m = _search_unquoted(keyword, line)
        if m is not None:
            return line[m.end() :].strip()
    return None


# A recorded verb is a command name, optionally with one subcommand word. Anything
# else is an argument fragment and is never written; it is filed under `sh` instead.
_VERB_SHAPE = re.compile(r"[A-Za-z0-9_.+-]{1,32}(?: [a-z][a-z0-9-]{0,24})?")
_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
_SEQUENCE_SEPS = {";", "&&", "||", "\n"}
# Launcher options whose next word is the option's value, not the command.
_LAUNCHER_OPT_ARGS = {"-u", "-g", "-h", "-p", "-C", "-D", "-U", "-r", "-t", "-s", "-k"}


class _Unbalanced(ValueError):
    """An open quote or substitution that never closes."""


def _skip_quoted(line: str, i: int) -> int:
    """Index just past the quoted span or substitution that opens at ``line[i]``.

    Handles ``'...'``, ``$'...'``, ``"..."``, ``$(...)``, ``${...}`` and backticks,
    nested as the shell nests them. Raises ``_Unbalanced`` when one never closes.
    """
    n = len(line)
    if line.startswith("$'", i):  # ANSI-C string: backslash escapes the next char
        j = i + 2
        while j < n and line[j] != "'":
            j += 2 if line[j] == "\\" else 1
        if j >= n:
            raise _Unbalanced
        return j + 1
    ch = line[i]
    if ch == "'":
        j = line.find("'", i + 1)
        if j < 0:
            raise _Unbalanced
        return j + 1
    if ch == "`":
        j = i + 1
        while j < n and line[j] != "`":
            j += 2 if line[j] == "\\" else 1
        if j >= n:
            raise _Unbalanced
        return j + 1
    if ch == '"':
        j = i + 1
        while j < n and line[j] != '"':
            if line[j] == "\\":
                j += 2
            elif line.startswith(("$(", "${"), j) or line[j] == "`":
                j = _skip_quoted(line, j)
            else:
                j += 1
        if j >= n:
            raise _Unbalanced
        return j + 1
    # `$(` or `${`: balanced up to the matching close, quotes inside respected.
    opener = line[i + 1]
    close = ")" if opener == "(" else "}"
    depth, j = 0, i + 1
    while j < n:
        c = line[j]
        if c == "\\":
            j += 2
            continue
        if c in "'\"`" or line.startswith(("$(", "${", "$'"), j):
            j = _skip_quoted(line, j)
            continue
        if c == opener:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    raise _Unbalanced


def _next_command(line: str, pos: int) -> tuple[list[tuple[str, str]], int, str]:
    """Words of the simple command starting at ``line[pos]``, honouring shell quoting.

    Returns ``(words, end, sep)``: each word as ``(raw, text)`` — ``raw`` exactly as
    written, ``text`` with quotes removed and every substitution replaced by ``$_``
    (its contents are never kept) — the index just past the separator that ended
    the command, and that separator (``""`` at end of line). A quote that never
    closes (a heredoc body, a truncated line) makes the rest one opaque word.
    """
    words: list[tuple[str, str]] = []
    raw: list[str] = []
    text: list[str] = []

    def flush() -> None:
        if raw:
            words.append(("".join(raw), "".join(text)))
            raw.clear()
            text.clear()

    n, i = len(line), pos
    while i < n:
        ch = line[i]
        if ch in " \t\r":
            flush()
            i += 1
        elif ch in ";|\n" or (
            ch == "&" and not (i and line[i - 1] in "<>") and not line.startswith("&>", i)
        ):
            flush()
            sep = line[i : i + 2] if line.startswith(("&&", "||"), i) else ch
            return words, i + len(sep), sep
        elif ch == "\\":
            raw.append(line[i : i + 2])
            text.append(line[i + 1 : i + 2])
            i += 2
        elif ch in "'\"`" or line.startswith(("$(", "${", "$'"), i):
            try:
                j = _skip_quoted(line, i)
            except _Unbalanced:  # never closes: the rest of the line is one opaque word
                raw.append(line[i:])
                text.append("$_")
                break
            raw.append(line[i:j])
            if ch in "'\"" or line.startswith("$'", i):
                inner = line[i + 2 if ch == "$" else i + 1 : j - 1]
                text.append(_SUBSTITUTION_RE.sub("$_", inner) if ch == '"' else inner)
            else:
                text.append("$_")
            i = j
        else:
            raw.append(ch)
            text.append(ch)
            i += 1
    flush()
    return words, n, ""


_VALUE_OPTS: dict[str, frozenset[str]] = {
    "git": frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}),
    "gh": frozenset({"-R", "--repo", "--hostname"}),
    "aws": frozenset({
        "--region", "--profile", "--endpoint-url", "--output", "--query", "--color",
        "--ca-bundle", "--cli-input-json", "--cli-read-timeout", "--cli-connect-timeout",
    }),
    "npm": frozenset({"--prefix", "-C", "--cwd", "--userconfig", "--globalconfig", "--registry", "--cache", "--workspace", "-w"}),
    "pnpm": frozenset({"--dir", "-C", "--prefix", "--filter", "-F", "--workspace-root"}),
    "yarn": frozenset({"--cwd", "--cache-folder", "--global-folder"}),
    "make": frozenset({"-f", "--file", "--makefile", "-C", "--directory", "-I", "--include-dir", "-o", "--old-file", "-W", "--what-if"}),
    "cargo": frozenset({"--manifest-path", "--target-dir", "--target", "--profile", "--color", "-Z"}),
    "go": frozenset({"-C"}),
    "uv": frozenset({"--directory", "--project", "--python", "-p", "--index", "--index-url", "--cache-dir"}),
    "just": frozenset({"--justfile", "-f", "--working-directory", "-d", "--set"}),
    "docker": frozenset({"--context", "-H", "--host", "--log-level"}),
    "kubectl": frozenset({"-n", "--namespace", "--context", "--kubeconfig", "--cluster", "--user", "--server", "-s"}),
}
_BOOL_FLAGS = frozenset({"--verbose", "--quiet", "--silent", "--yes", "-y", "--force", "--version", "--help", "--no-pager", "-g", "-v", "-q"})


def _sub_after_flags(rest: list[str], value_opts: frozenset[str]) -> str:
    """First positional token after subcommand flags, skipping flag values.

    Known value-taking options consume the following word. Known boolean flags and
    attached ``--flag=value`` forms skip only themselves. For an unrecognised bare
    long/short flag without ``=`` we return ``""`` (caller falls back to the bare
    program verb) so an unknown option's value can never be promoted into `verb`.
    """
    i = 0
    n = len(rest)
    while i < n:
        w = rest[i]
        if w == "--":
            return rest[i + 1] if i + 1 < n else ""
        if not w.startswith("-") or w == "-":
            return w
        if w in value_opts:
            i += 2
            continue
        if w in _BOOL_FLAGS or w.startswith("--no-") or "=" in w or (w.startswith("-") and not w.startswith("--") and len(w) > 2):
            i += 1
            continue
        return ""
    return ""


def _shell_verb(cmd: str) -> str:
    """First meaningful command word(s) of a shell line; never arguments or env values.

    The line is tokenized with shell quoting, so a quoted value — ``A="x y" cmd`` —
    is one word and is dropped whole with its assignment, never split into a
    fragment that could pose as the command. Whatever survives must still look
    like a command name (``_VERB_SHAPE``); anything else is filed as ``sh``.
    """
    line = cmd.strip()
    for _ in range(4):  # innermost-out; bounded so nesting can't spin
        collapsed = _SUBSTITUTION_RE.sub("$_", line)
        if collapsed == line:
            break
        line = collapsed
    line = line.strip()
    try:
        # `for ...; do if ...; then CMD` nests, and a block may follow setup segments
        # (`A=1; for ...`). Both loops are bounded so a pathological line can't spin.
        pos = 0
        for _ in range(4):
            body = _block_body(line)
            if body is not None:
                line, pos = body, 0
                continue
            # Walk past `cd`/`export`/`A=1`... segments.
            pos = 0
            for _ in range(8):
                words, end, sep = _next_command(line, pos)
                names = [t for r, t in words if not _ASSIGN_RE.match(r)]
                if (
                    sep in _SEQUENCE_SEPS
                    and line[end:].strip()
                    and (not names or os.path.basename(names[0].strip("()")) in _PREFIX_VERBS)
                ):
                    pos = end
                    continue
                break
            if pos == 0 or _block_body(line[pos:].strip()) is None:
                break
            line, pos = line[pos:].strip(), 0
        # Either loop can run out (deep nesting, many setup segments): tokenize the
        # command where the walk stopped rather than reuse a stale or unset `words`.
        words, _, _ = _next_command(line, pos)
    except (RecursionError, IndexError):
        return "sh"
    words = [t for r, t in words if not _ASSIGN_RE.match(r) and ("=" not in t or t.startswith("-"))]
    if not words or words[0].endswith("()") or words[1:2] == ["()"]:
        return "sh"  # nothing to run, or a function definition: its name is the author's
    first = os.path.basename(words[0].strip("()")) or "sh"
    if first in {"sudo", "time", "timeout", "nohup", "env"} and len(words) > 1:
        rest: list[str] = []
        skip = False
        for w in words[1:]:
            if skip:
                skip = False
            elif w in _LAUNCHER_OPT_ARGS and first in {"sudo", "timeout"}:
                skip = True
            elif rest or not re.fullmatch(r"-?\d+[smh]?|-\w+", w):
                rest.append(w)
        if rest:
            words = rest
            first = os.path.basename(rest[0]) or first
    verb = first[:32]
    if first in _MULTI_VERBS and len(words) > 1:
        sub = _sub_after_flags(words[1:], _VALUE_OPTS.get(first, frozenset()))
        if sub and "/" not in sub and re.fullmatch(r"[a-z][a-z0-9-]{0,24}", sub):
            verb = f"{first} {sub}"
    return verb if _VERB_SHAPE.fullmatch(verb) else "sh"


_QUOTED_RE = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
_SEGMENT_RE = re.compile(r"&&|\|\||[;|&\n]")
_ENV_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=\S*")
_LAUNCHER_ARG_RE = re.compile(r"-\S*|\d+(?:\.\d+)?[smhd]?")
_LAUNCHERS_1 = {"sudo", "nohup", "time", "timeout", "env", "command", "exec", "uvx", "npx", "bunx"}
_LAUNCHERS_2 = {
    ("uv", "run"),
    ("poetry", "run"),
    ("pipenv", "run"),
    ("hatch", "run"),
    ("pdm", "run"),
    ("pnpm", "exec"),
    ("pnpm", "dlx"),
    ("yarn", "dlx"),
}
_PYTHON_RE = re.compile(r"python(?:\d+(?:\.\d+)?)?")


def _url_host(url: str) -> str:
    """Hostname only — never userinfo (credentials), port, path, query or fragment."""
    if not re.match(r"^https?://", url, re.I):
        return ""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    # A netloc can smuggle arbitrary prose (`http://SECRET PROMPT TEXT/`), and
    # this value goes into a shareable map.
    return host[:80] if _HOST_RE.fullmatch(host) else ""


_HOST_RE = re.compile(r"[A-Za-z0-9._:-]{1,80}")


def _is_verify(cmd: str) -> bool:
    """True when some command in the line *runs* a test/lint/build tool.

    Matches the command word (after launchers such as ``uv run`` / ``python -m`` /
    ``npx`` and env assignments) of each ``&&``/``;``/``|`` segment — never an
    argument, so ``echo pytest`` or ``git commit -m "pytest"`` stay ``exec``.
    """
    for seg in _SEGMENT_RE.split(_QUOTED_RE.sub(" ", cmd)):
        words = seg.split()
        while words:
            head = os.path.basename(words[0])
            if _ENV_ASSIGN_RE.fullmatch(words[0]):
                words = words[1:]
            elif head in _LAUNCHERS_1:
                words = words[1:]
                while words and _LAUNCHER_ARG_RE.fullmatch(words[0]):
                    words = words[1:]
            elif len(words) > 1 and (head, words[1]) in _LAUNCHERS_2:
                words = words[2:]
                while words and words[0].startswith("-"):
                    words = words[1:]
            elif len(words) > 1 and _PYTHON_RE.fullmatch(head) and words[1] == "-m":
                words = words[2:]
            else:
                break
        if words and _VERIFY_RE.match(" ".join([os.path.basename(words[0]), *words[1:]])):
            return True
    return False


def _shell_paths(cmd: str, cwd: str | None) -> list[str]:
    base = cwd
    m = _CD_RE.match(cmd) or _GIT_C_RE.search(cmd)
    if m:
        base = os.path.expanduser(m.group(2).strip())
    out = [p for p in _ABS_PATH_RE.findall(cmd) if p.count("/") >= 2 and not _is_remote_path(p)]
    if base and _isabs(base) and not _is_remote_path(base) and os.path.isdir(base):
        for tok in _TOKEN_RE.findall(cmd):
            if (
                tok.startswith(("/", "-"))
                or len(tok) < 3
                or _HEX_RE.fullmatch(tok)
                or ("/" not in tok and "." not in tok[1:])
            ):
                continue
            cand = os.path.normpath(os.path.join(base, tok))
            if _is_remote_path(cand):
                # `os.path.join` lets an absolute token win, so a transcript can
                # smuggle `\\host\share` past the base check.
                continue
            if cand != os.path.normpath(base) and os.path.exists(cand):
                out.append(cand)
    seen: set[str] = set()
    return [p for p in out if not (p in seen or seen.add(p))][:8]
