from pathlib import Path

from app.core.config import settings
from app.utils.file import resolve_stored_path


def test_resolves_windows_path_to_runtime_upload_dir(tmp_path, monkeypatch):
    stored = tmp_path / "original.pdf"
    stored.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    resolved = resolve_stored_path(r"D:\project\data\uploads\original.pdf")

    assert resolved == str(stored.resolve())


def test_resolves_container_path_to_runtime_upload_dir(tmp_path, monkeypatch):
    stored = tmp_path / "original.pdf"
    stored.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    resolved = resolve_stored_path("/data/uploads/original.pdf")

    assert resolved == str(stored.resolve())


def test_keeps_existing_legacy_path_as_fallback(tmp_path, monkeypatch):
    stored = tmp_path / "legacy" / "original.pdf"
    stored.parent.mkdir()
    stored.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))

    resolved = resolve_stored_path(str(stored))

    assert resolved == str(stored.resolve())
