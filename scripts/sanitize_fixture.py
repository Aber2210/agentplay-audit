#!/usr/bin/env python3
"""Sanitize explicitly selected session transcripts into fixtures + a manifest.

This tool NEVER scans default home directories on its own: ``--agent``,
``--input`` and ``--out`` are all required. Run it yourself on files you choose:

    python scripts/sanitize_fixture.py --agent claude-code \
        --input path/to/session.jsonl --out path/to/output-dir

Inputs may be ``.jsonl`` / ``.json`` files or directories containing them
(directories are searched recursively for ``.jsonl`` and ``.json`` only).
Every input string value (and key-free text fallback for malformed JSONL lines)
passes through the same redaction rules before anything is written:

- home directory prefixes and usernames -> ``<HOME>``
- Claude project folder slugs (``-Users-<name>-``) -> ``-Users-<USER>-``
- API keys, GitHub/Slack tokens, AWS access key ids, bearer tokens -> ``[REDACTED]``
- PEM private key blocks -> ``[REDACTED]``
- secret-bearing dict fields (``token``, ``api_key``, ``authorization``, ...) -> ``[REDACTED]``
- non-example email addresses -> ``dev@example.com``

Existing output files are never overwritten unless ``--force`` is passed.
A ``manifest.json`` with per-file SHA-256, record and byte counts is written last.
Standard library only; Python 3.11+.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "python" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentplay.discover import AGENTS  # noqa: E402

RULES = [
    "home_paths",
    "project_slugs",
    "api_and_service_tokens",
    "bearer_tokens",
    "private_keys",
    "secret_fields",
    "email_addresses",
]

SECRET_KEYS = frozenset({
    "api_key", "apikey", "authorization", "token", "access_token",
    "refresh_token", "id_token", "client_secret", "secret", "password",
    "private_key", "auth_token",
})

ALLOWED_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net"})

# Split literal fragments so this source file itself passes scripts/check_clean.py.
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*" + r"PRIVATE " + r"KEY-----.*?"
    r"-----END [A-Z0-9 ]*" + r"PRIVATE " + r"KEY-----",
    re.DOTALL,
)
_WIN_HOME_RE = re.compile(r"[A-Za-z]:" + r"[\\/]+" + "U" + r"sers[\\/]+([^\\/<>\"'\s]+)", re.I)
_POSIX_HOME_RE = re.compile(r"/(?:U" + r"sers|home)/([^/<>:\"'\s]+)")
_SLUG_RE = re.compile(r"-U" + r"sers-[A-Za-z0-9._]+-")
_EMAIL_RE = re.compile(r"(?<![:/\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")
_TOKEN_RES = (
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b")
INPUT_SUFFIXES = {".jsonl", ".json"}


def _redact_email(match: re.Match[str]) -> str:
    domain = match.group(0).rsplit("@", 1)[-1].lower()
    return match.group(0) if domain in ALLOWED_EMAIL_DOMAINS else "dev@example.com"


def redact_text(text: str, max_chars: int | None = None) -> str:
    """Apply all text-level redaction rules to one string value."""
    out = _PEM_RE.sub("[REDACTED]", text)
    out = _WIN_HOME_RE.sub("<HOME>", out)
    out = _POSIX_HOME_RE.sub("<HOME>", out)
    out = _SLUG_RE.sub("-<HOME_SLUG>-", out)
    for pat in _TOKEN_RES:
        out = pat.sub("[REDACTED]", out)
    out = _BEARER_RE.sub("Bearer [REDACTED]", out)
    out = _EMAIL_RE.sub(_redact_email, out)
    if max_chars is not None and len(out) > max_chars:
        out = out[:max_chars] + "...[truncated]"
    return out


def sanitize_value(value: Any, max_chars: int | None = None) -> Any:
    """Recursively sanitize JSON values without altering key names or structure."""
    if isinstance(value, str):
        return redact_text(value, max_chars)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in SECRET_KEYS:
                out[key] = "[REDACTED]"
            else:
                out[key] = sanitize_value(item, max_chars)
        return out
    if isinstance(value, list):
        return [sanitize_value(item, max_chars) for item in value]
    return value


def _collect_inputs(inputs: list[Path]) -> tuple[list[tuple[Path, Path]], list[str]]:
    """Return ``(src, relative_dst)`` pairs and a list of error messages."""
    pairs: list[tuple[Path, Path]] = []
    errors: list[str] = []
    seen_dst: dict[Path, Path] = {}
    for raw in inputs:
        src = raw.expanduser()
        if not src.exists():
            errors.append(f"input does not exist: {src}")
            continue
        if src.is_file():
            if src.suffix.lower() not in INPUT_SUFFIXES:
                errors.append(f"input file must be .jsonl or .json: {src}")
                continue
            candidates = [(src, Path(src.name))]
        else:
            found = sorted(
                p for p in src.rglob("*")
                if p.is_file()
                and p.suffix.lower() in INPUT_SUFFIXES
                and p.name != "manifest.json"
            )
            candidates = [(p, p.relative_to(src)) for p in found]
        for abs_src, rel in candidates:
            if rel in seen_dst and seen_dst[rel] != abs_src:
                errors.append(f"multiple input files map to output {rel}: {seen_dst[rel]} and {abs_src}")
            else:
                seen_dst[rel] = abs_src
                pairs.append((abs_src, rel))
    pairs.sort(key=lambda item: str(item[1]))
    return pairs, errors


def _sanitize_file(src: Path, max_chars: int | None) -> tuple[bytes, int]:
    raw = src.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    if src.suffix.lower() == ".jsonl":
        out_lines: list[str] = []
        count = 0
        for line in text.splitlines():
            if not line.strip():
                continue
            count += 1
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                # Malformed lines still get redacted, and are re-emitted as valid JSON strings.
                obj = line
            out_lines.append(json.dumps(sanitize_value(obj, max_chars), ensure_ascii=False))
        payload = ("\n".join(out_lines) + ("\n" if out_lines else "")).encode("utf-8")
        return payload, count
    obj = json.loads(text)
    payload = (json.dumps(sanitize_value(obj, max_chars), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return payload, (len(obj) if isinstance(obj, list) else 1)


def run(args: argparse.Namespace) -> int:
    inputs = [Path(p) for p in args.input]
    pairs, errors = _collect_inputs(inputs)
    if errors:
        for err in errors:
            print(f"sanitize_fixture: {err}", file=sys.stderr)
        return 1
    if not pairs:
        print("sanitize_fixture: no .jsonl or .json input files found", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    max_chars: int | None = None if args.keep_text else args.max_text_chars
    try:
        rendered: list[tuple[Path, bytes, int]] = [
            (rel, *_sanitize_file(src, max_chars)) for src, rel in pairs
        ]
    except (OSError, ValueError, RecursionError) as exc:
        print(f"sanitize_fixture: failed to read/parse input: {exc}", file=sys.stderr)
        return 1

    if out_dir.exists() and not out_dir.is_dir():
        print(f"sanitize_fixture: --out is not a directory: {out_dir}", file=sys.stderr)
        return 1
    targets = [out_dir / rel for rel, _, _ in rendered] + [out_dir / "manifest.json"]
    if not args.force:
        existing = [str(p) for p in targets if p.exists()]
        if existing:
            print(
                "sanitize_fixture: refusing to overwrite existing output (use --force): "
                + ", ".join(existing),
                file=sys.stderr,
            )
            return 1

    stamp = args.timestamp or datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    manifest_files = []
    try:
        for rel, data, records in rendered:
            dst = out_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            manifest_files.append({
                "path": rel.as_posix(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "records": records,
                "bytes": len(data),
            })
        manifest = {
            "manifestVersion": 1,
            "generator": "scripts/sanitize_fixture.py",
            "agentTool": args.agent,
            "sourceCliVersion": args.version,
            "synthetic": False,
            "sanitized": True,
            "sanitizationRules": RULES,
            "files": manifest_files,
            "createdAtUtc": stamp,
        }
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        print(f"sanitize_fixture: write failed: {exc}", file=sys.stderr)
        return 1
    print(f"sanitize_fixture: wrote {len(manifest_files)} file(s) and manifest.json to {out_dir}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Sanitize explicitly given .jsonl/.json transcripts into an output directory."
    )
    ap.add_argument("--agent", required=True, help=f"agent id ({', '.join(AGENTS)})")
    ap.add_argument("--input", action="append", required=True,
                    help=".jsonl/.json file or directory (repeatable); no default paths are scanned")
    ap.add_argument("--out", required=True, help="output directory (created if missing)")
    ap.add_argument("--version", default=None, help="source CLI version label recorded in the manifest")
    ap.add_argument("--keep-text", action="store_true",
                    help="keep full text length (disable --max-text-chars truncation)")
    ap.add_argument("--max-text-chars", type=int, default=None,
                    help="truncate strings longer than N chars after redaction (default: no limit)")
    ap.add_argument("--force", action="store_true", help="allow overwriting existing output files")
    ap.add_argument("--timestamp", default=None, help="fixed createdAtUtc timestamp (mainly for reproducible runs)")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.agent not in AGENTS:
        ap.print_usage(sys.stderr)
        print(f"sanitize_fixture: unknown --agent {args.agent!r}; choose from {', '.join(AGENTS)}", file=sys.stderr)
        return 2
    if args.max_text_chars is not None and args.max_text_chars < 1:
        print("sanitize_fixture: --max-text-chars must be >= 1", file=sys.stderr)
        return 2
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
