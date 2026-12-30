#!/usr/bin/env python3
"""CI guard: fail if private references or credentials appear in tracked files.

Flags patterns that are wrong whatever the file: credential formats, ticket
ids, private document links, cross-repo PR references, personal home paths
and real-looking email addresses.

Uses `git ls-files` when available. Without a git checkout it falls back to
walking the working tree; `--strict` makes that situation an error instead
(CI uses it so a source tarball cannot silently turn the guard off).
"""

import argparse
import os
import re
import subprocess
import sys

# Prefixes that look like ticket ids but are standard names (UTF-8, SHA-256...).
TICKET_ALLOW = {
    "UTF", "SHA", "GPT", "ISO", "CVE", "PEP", "RFC", "AES", "RSA", "TLS", "SSL", "MD", "HTTP",
    "ASCII", "BASE", "TCP", "UDP", "CRC", "EC", "ED", "GB", "KB", "MB", "TB", "PNG", "JPEG",
    "WEBP", "UTC", "GMT", "IEEE", "ECMA", "WCAG", "NFC", "NFD", "NFKC", "NFKD", "HS", "RS",
    "ES", "PS", "SM", "ARM", "X", "TS", "JS", "CP", "IBM", "SJIS", "EUC", "GBK", "BIG", "KOI",
    "AMD", "MP", "H", "VP", "AV", "OP", "OS", "P", "T", "E", "HTML", "CSS", "ICO", "AWS",
    "ACME",  # placeholder tracker prefix used in fixtures
    "SESS",  # session-id fixture prefix used in tests
}
OK_EMAIL = re.compile(
    r"(?:^info@entelligence\.ai$)"  # the project's published contact
    r"|@(?:example\.(?:com|org|net)|[\w.-]*acme[\w.-]*|[a-z]\.co|company\.com|github\.com"
    r"|users\.noreply\.github\.com|noreply\.github\.com|anthropic\.com)$",
    re.I,
)
EMAIL = re.compile(r"(?<![:/\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")
HOME_OK = {"dev", "you", "ada", "me", "runner", "user", "name", "x", "username", "yourname"}
HOME = re.compile(r"/Users/([A-Za-z0-9._-]+)/")
WIN_HOME = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+Users[\\/]+([A-Za-z0-9._-]+)(?:[\\/]+|$)", re.I)
LINUX_HOME = re.compile(r"(?<![\w/])/home/([A-Za-z0-9._-]+)(?:/|$)")
# The same home as a Claude Code project folder name (-Users-<name>-repo) and
# a default macOS hostname (<name>s-MacBook-Pro.local).
SLUG = re.compile(r"(?<![\w-])-Users-([A-Za-z0-9._]+)-")
MAC_HOST = re.compile(r"\b([A-Za-z0-9]+)s-(?:MacBook|MBP|iMac|Mac-mini)", re.I)
TICKET = re.compile(r"\b([A-Z]{2,5})-\d{2,5}\b")

PATTERNS = {
    "private document link": re.compile(r"claude\.ai/(?:code/)?artifact/(?!AbCdEf)[A-Za-z0-9-]{8,}"),
    "cross-repo PR ref": re.compile(r"(?<!acme/)\b\w+#\d{3,5}\b"),
    "issue tracker link": re.compile(r"linear\.app"),
    "aws key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "github token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "api key": re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{24,}\b"),
}
SKIP = ("scripts/check_clean.py", "pnpm-lock.yaml", "package-lock.json", "uv.lock")
BINARY = (".png", ".jpg", ".gif", ".woff", ".woff2", ".ico", ".gz")

def scan_line(line: str) -> list[str]:
    """Return a label for every problem found in one line."""
    found = []
    for label, pat in PATTERNS.items():
        if pat.search(line):
            found.append(label)
    if any(m.group(1) not in TICKET_ALLOW for m in TICKET.finditer(line)):
        found.append("ticket id")
    homes = [m.group(1) for pat in (HOME, SLUG, MAC_HOST, WIN_HOME, LINUX_HOME) for m in pat.finditer(line)]
    if any(h.lower() not in HOME_OK for h in homes):
        found.append("personal home path")
    if any(not OK_EMAIL.search(m.group(0)) for m in EMAIL.finditer(line)):
        found.append("real-looking email")
    return found


_WALK_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache",
    ".workbuddy", "dist",
}
_WALK_SKIP_PATHS = ("python/src/agentplay/viewer",)


def _walk_files(root: str = ".") -> list[str]:
    """Every candidate text file under ``root``, skipping build/dependency dirs."""
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        dirnames[:] = [
            d for d in dirnames
            if d not in _WALK_SKIP_DIRS and not any(
                rel_dir == skip or rel_dir.startswith(skip + "/") or (rel_dir == "." and d in ("dist",))
                for skip in _WALK_SKIP_PATHS
            )
        ]
        for name in filenames:
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace("\\", "/")
            if any(rel == skip or rel.startswith(skip + "/") for skip in _WALK_SKIP_PATHS):
                continue
            out.append(rel)
    return sorted(out)


def _git_files() -> list[str]:
    """Tracked + untracked-unignored paths, NUL-separated so odd names survive.

    `git ls-files` without `-z` quotes non-ASCII paths according to
    `core.quotePath`; opening the quoted string then failed and the file was
    silently skipped by the guard.
    """
    raw = subprocess.run(
        ["git", "ls-files", "-z", "-co", "--exclude-standard"],
        capture_output=True, check=True,
    ).stdout
    return [os.fsdecode(p) for p in raw.split(b"\0") if p]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Scan files for private references or credentials.")
    ap.add_argument(
        "--strict",
        action="store_true",
        help="fail (exit 2) when git is unavailable instead of scanning the working tree",
    )
    args = ap.parse_args(argv)
    try:
        files = _git_files()
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        if args.strict:
            print(f"check_clean: --strict needs a git checkout ({type(exc).__name__})",
                  file=sys.stderr)
            return 2
        # A source tarball has no `.git`; walk the tree so the guard still runs.
        print(f"check_clean: no usable git checkout ({type(exc).__name__}); scanning the working tree",
              file=sys.stderr)
        files = _walk_files(".")
    bad = 0
    for f in filter(None, files):
        if f.endswith(SKIP) or f.endswith(BINARY):
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            print(f"{f}: unreadable ({exc.strerror or exc})", file=sys.stderr)
            bad += 1
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for label in scan_line(line):
                print(f"{f}:{n}: {label}")
                bad += 1
    if bad:
        print(f"\n{bad} problem(s). Remove them before committing.")
        return 1
    print("clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
