import tarfile
from pathlib import Path

from app.core.model_files import ModelBundle
from scripts.download_models import fetch


def test_fetch_extracts_archive_and_skips_when_present(tmp_path: Path, capsys):
    src = tmp_path / "src" / "bundle"
    src.mkdir(parents=True)
    (src / "model.onnx").write_bytes(b"x")
    archive = tmp_path / "bundle.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        tar.add(src, arcname="bundle")

    bundle = ModelBundle(kind="stt", url=archive.as_uri(), dest="bundle", required=("bundle/model.onnx",))
    root = tmp_path / "models"
    root.mkdir()

    fetch(root, bundle)
    assert (root / "bundle" / "model.onnx").read_bytes() == b"x"

    fetch(root, bundle)
    assert "already present" in capsys.readouterr().out
