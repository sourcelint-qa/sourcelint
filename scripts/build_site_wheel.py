"""Build the pure-Python SourceLint wheel and sync it into ``site/assets/``.

Usage::

    python scripts/build_site_wheel.py

Outputs:
    * ``site/assets/wheels/sourcelint-<version>-py3-none-any.whl``
    * ``site/assets/manifest.json`` (version + wheel filename for ``site/scan.html``)

No local machine paths, personal metadata, or temporary files are written into
``site/assets/``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHEELS_DIR = ROOT / "site" / "assets" / "wheels"
MANIFEST_PATH = ROOT / "site" / "assets" / "manifest.json"
SITE_DIR = ROOT / "site"

# Versioned asset references (cache busting) and visible version labels in the static site.
_VERSION_PATTERNS = [
    (re.compile(r'((?:href|src)="\./(?:styles\.css|i18n\.js|app\.js|scan\.js))(?:\?v=[^"]*)?"'),
     lambda v: rf'\g<1>?v={v}"'),
    (re.compile(r'(new Worker\("\./worker\.js)(?:\?v=[^"]*)?"'), lambda v: rf'\g<1>?v={v}"'),
    (re.compile(r'(<span class="brand-version">)v[0-9.]+(</span>)'),
     lambda v: r"\g<1>v" + ".".join(v.split(".")[:2]) + r"\g<2>"),
    (re.compile(r"(SourceLint v)[0-9]+\.[0-9]+\.[0-9]+( · 0\.29)"), lambda v: rf"\g<1>{v}\g<2>"),
    (re.compile(r'("softwareVersion": ")[^"]*(")'), lambda v: rf"\g<1>{v}\g<2>"),
]


def _sync_site_versions(version: str) -> list[str]:
    """Rewrite cache-busting ``?v=`` params and version labels in ``site/`` files."""
    changed: list[str] = []
    for name in ("index.html", "scan.html", "scan.js", "i18n.js"):
        path = SITE_DIR / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new = text
        for pattern, repl in _VERSION_PATTERNS:
            new = pattern.sub(repl(version), new)
        if new != text:
            path.write_text(new, encoding="utf-8", newline="")
            changed.append(name)
    return changed


def _read_version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    import sourcelint  # noqa: PLC0415

    return str(sourcelint.__version__)


def main() -> int:
    version = _read_version()
    with tempfile.TemporaryDirectory(prefix="sourcelint_wheel_") as tmp:
        out_dir = Path(tmp)
        cmd = [sys.executable, "-m", "build", "--wheel", "--outdir", str(out_dir), str(ROOT)]
        subprocess.run(cmd, check=True)

        wheels = sorted(out_dir.glob("sourcelint-*.whl"))
        if not wheels:
            raise RuntimeError("No wheel produced by python -m build --wheel")
        wheel_src = wheels[-1]

        WHEELS_DIR.mkdir(parents=True, exist_ok=True)
        for old in WHEELS_DIR.glob("*.whl"):
            old.unlink()

        wheel_dst = WHEELS_DIR / wheel_src.name
        shutil.copy2(wheel_src, wheel_dst)

    manifest = {
        "name": "sourcelint",
        "version": version,
        "wheel": wheel_dst.name,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(f"Synced wheel   : {wheel_dst.relative_to(ROOT).as_posix()}")
    print(f"Wrote manifest : {MANIFEST_PATH.relative_to(ROOT).as_posix()}")
    changed = _sync_site_versions(version)
    print(f"Site versions  : {', '.join(changed) if changed else 'already v' + version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
