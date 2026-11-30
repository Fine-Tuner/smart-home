"""Versioned static URLs, so a phone never keeps an old script or stylesheet after a change.

Every asset URL carries `?v=<content hash>`. JS modules import each other by relative path ("./sheet.js"),
which would skip the version, so the page also gets an import map that points each module at its versioned URL.
Versioned responses can then be cached for a year (`CACHE_FOREVER`): a new file is a new URL.

The hash is recomputed when the file's mtime changes, so editing CSS or JS under `--reload` needs no restart.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"
PREFIX = "/static/"
CACHE_FOREVER = "public, max-age=31536000, immutable"

_versions: dict[str, tuple[float, str]] = {}  # path → (mtime, hash)


def version(path: str) -> str:
    f = STATIC / path
    mtime = f.stat().st_mtime
    hit = _versions.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    v = hashlib.sha256(f.read_bytes()).hexdigest()[:10]
    _versions[path] = (mtime, v)
    return v


def url(path: str) -> str:
    """`/static/<path>?v=<hash>` for templates."""
    return f"{PREFIX}{path}?v={version(path)}"


def import_map() -> str:
    """JSON for <script type="importmap">: every module's plain URL → its versioned URL."""
    modules = sorted(p.relative_to(STATIC).as_posix() for p in (STATIC / "js").glob("*.js"))
    # "</" cannot appear in the JSON (paths and hex only), so it is safe inside a script element.
    return json.dumps({"imports": {f"{PREFIX}{m}": url(m) for m in modules}})


def precache() -> list[str]:
    """Versioned URLs the service worker keeps for the offline page: every stylesheet, module and icon."""
    files = [*STATIC.glob("css/*.css"), *STATIC.glob("js/*.js"), *STATIC.glob("icons/*.png"), STATIC / "icon.svg"]
    return sorted(url(p.relative_to(STATIC).as_posix()) for p in files)


def bundle_version() -> str:
    """One hash over all asset versions: a new service worker (and cache) whenever any file changes."""
    return hashlib.sha256("".join(precache()).encode()).hexdigest()[:10]

