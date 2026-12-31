#!/usr/bin/env python3
"""Verify that the viewer bundle and built wheel/sdist contain the web UI.

Pure stdlib. Usable locally before packaging and in CI right after ``build:bundled``.
"""
from __future__ import annotations

import argparse
import http.client
import json
import sys
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_VIEWER_DIR = REPO / "python" / "src" / "agentplay" / "viewer"


def check_bundled_viewer(viewer_dir: Path | str = DEFAULT_VIEWER_DIR) -> list[str]:
    """Return a list of problems with a directory to be bundled into the package."""
    v = Path(viewer_dir)
    problems: list[str] = []
    index = v / "index.html"
    if not index.is_file() or index.stat().st_size == 0:
        problems.append(f"missing or empty {index}")
    lic = v / "THIRD_PARTY_LICENSES.txt"
    if not lic.is_file() or lic.stat().st_size == 0:
        problems.append(f"missing or empty {lic}")
    assets = v / "assets"
    js_files = list(assets.glob("*.js")) if assets.is_dir() else []
    if not js_files:
        problems.append(f"missing built JavaScript assets in {assets}")
    return problems


def verify_wheel(wheel_path: Path | str) -> list[str]:
    """Check a .whl archive actually carries the built viewer and license file."""
    problems: list[str] = []
    try:
        with zipfile.ZipFile(wheel_path) as zf:
            names = set(zf.namelist())
    except (OSError, zipfile.BadZipFile) as exc:
        return [f"cannot read wheel {wheel_path}: {exc}"]
    for required in ("agentplay/__init__.py", "agentplay/viewer/index.html", "agentplay/viewer/THIRD_PARTY_LICENSES.txt"):
        if required not in names:
            problems.append(f"wheel {Path(wheel_path).name} missing {required}")
    if not any(n.startswith("agentplay/viewer/assets/") and n.endswith(".js") for n in names):
        problems.append(f"wheel {Path(wheel_path).name} missing bundled viewer JS assets")
    return problems


def verify_sdist(tar_path: Path | str) -> list[str]:
    """Check a source distribution carries the bundled viewer under src/."""
    problems: list[str] = []
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            names = [m.name for m in tf.getmembers() if m.isfile()]
    except (OSError, tarfile.TarError) as exc:
        return [f"cannot read sdist {tar_path}: {exc}"]
    for suffix in ("/src/agentplay/viewer/index.html", "/src/agentplay/viewer/THIRD_PARTY_LICENSES.txt"):
        if not any(n.endswith(suffix) for n in names):
            problems.append(f"sdist {Path(tar_path).name} missing *{suffix}")
    return problems


def smoke_installed(package_dir: Path | None = None) -> dict:
    """Serve with the currently-imported ``agentplay`` package and verify ``GET /`` is HTML.

    Run with the target venv's interpreter (``-I`` recommended) after installing a wheel.
    """
    import agentplay
    from agentplay.server import serve
    from agentplay.store import Store

    pkg_file = Path(agentplay.__file__).resolve()
    warnings: list[str] = []
    repo_src = (REPO / "python" / "src").resolve()
    try:
        if pkg_file.is_relative_to(repo_src) or (package_dir is not None and pkg_file.is_relative_to(package_dir.resolve())):
            warnings.append(f"agentplay imported from source tree instead of installed wheel: {pkg_file}")
    except OSError:
        pass

    st = Store(Path(tempfile.mkdtemp(prefix="agentplay-wheel-smoke-")))
    srv = serve(port=0, store=st)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    status = None
    ctype = ""
    body = b""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            status = resp.status
            ctype = resp.getheader("Content-Type") or ""
            body = resp.read()
        finally:
            conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)

    ok = status == 200 and "text/html" in ctype.lower() and len(body) > 0 and not warnings
    if status != 200 or "text/html" not in ctype.lower():
        warnings.append(f"GET / returned status={status} content-type={ctype!r} bytes={len(body)}")
    return {"ok": ok, "status": status, "contentType": ctype, "package": str(pkg_file), "warnings": warnings}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--viewer-dir", type=Path, default=DEFAULT_VIEWER_DIR)
    ap.add_argument("--check-bundled", action="store_true", help="verify bundled viewer dir (default when no flags given)")
    ap.add_argument("--wheel", type=Path, action="append", default=[], help=".whl file(s) to verify")
    ap.add_argument("--sdist", type=Path, action="append", default=[], help=".tar.gz source archive(s) to verify")
    ap.add_argument("--smoke-installed", action="store_true", help="serve from the importing interpreter and verify GET /")
    args = ap.parse_args(argv)

    problems: list[str] = []
    if args.smoke_installed:
        res = smoke_installed()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.check_bundled or (not args.wheel and not args.sdist):
        problems.extend(check_bundled_viewer(args.viewer_dir))
    for w in args.wheel:
        problems.extend(verify_wheel(w))
    for t in args.sdist:
        problems.extend(verify_sdist(t))

    if problems:
        for p in problems:
            print(f"verify_package_bundle: {p}", file=sys.stderr)
        return 1
    print("verify_package_bundle: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
