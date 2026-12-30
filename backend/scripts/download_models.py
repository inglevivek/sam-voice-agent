"""Download the VAD, STT and TTS models into MODELS_DIR. Safe to re-run: skips bundles already present,
and resumes a partial download (<dest>.part) after a dropped connection.

Usage (inside the backend container):  python -m scripts.download_models
"""

import os
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from app.core import model_files


def _complete(root: Path, bundle: model_files.ModelBundle) -> bool:
    return all((root / p).exists() for p in bundle.required)


def _download(url: str, part: Path, attempts: int = 50) -> None:
    """Download to `part`, resuming with a Range request after each failure."""
    for attempt in range(1, attempts + 1):
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})  # noqa: S310 fixed https URLs
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                if have and resp.status != 206:  # server ignored the Range: start again
                    have = 0
                total = have + int(resp.headers.get("Content-Length", 0))
                with part.open("ab" if have else "wb") as out:
                    while chunk := resp.read(1 << 16):
                        out.write(chunk)
                        have += len(chunk)
                        print(f"\r  {have / 1e6:.1f} / {total / 1e6:.1f} MB", end="", flush=True)
            print()
            return
        except urllib.error.HTTPError as exc:
            if exc.code == 416:  # range past the end: already complete
                return
            raise
        except (TimeoutError, OSError) as exc:
            print(f"\n  attempt {attempt} interrupted ({exc.__class__.__name__}), resuming")
            time.sleep(min(30, 2 * attempt))
    sys.exit(f"gave up on {url} after {attempts} attempts; re-run to resume")


def fetch(root: Path, bundle: model_files.ModelBundle) -> None:
    if _complete(root, bundle):
        print(f"{bundle.kind}: already present")
        return
    print(f"{bundle.kind}: downloading {bundle.url}")
    part = root / f"{bundle.dest}.part"
    _download(bundle.url, part)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        if bundle.url.endswith(".tar.bz2"):
            with tarfile.open(part, "r:bz2") as tar:
                tar.extractall(tmp, filter="data")  # "data" filter blocks path traversal and links out of tmp
            target = root / bundle.dest
            shutil.rmtree(target, ignore_errors=True)
            shutil.move(Path(tmp) / bundle.dest, target)
        else:
            shutil.move(part, root / bundle.dest)
    part.unlink(missing_ok=True)
    if not _complete(root, bundle):
        sys.exit(f"{bundle.kind}: downloaded but required files are missing: {bundle.required}")
    print(f"{bundle.kind}: ok")


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MODELS_DIR", "/models"))
    root.mkdir(parents=True, exist_ok=True)
    for bundle in (model_files.VAD, model_files.TTS, model_files.STT):  # smallest first
        fetch(root, bundle)


if __name__ == "__main__":
    main()
