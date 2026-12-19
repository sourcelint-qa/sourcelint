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
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHEELS_DIR = ROOT / "site" / "assets" / "wheels"
MANIFEST_PATH = ROOT / "site" / "assets" / "manifest.json"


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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
