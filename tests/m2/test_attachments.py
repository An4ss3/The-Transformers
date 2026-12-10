from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from tests.m2.helpers import DATA, REPO, official_contexts, official_loader, png_bytes, text_pdf
from vericlaim.core.claim import Attachment
from vericlaim.core.enums import ErrorCode
from vericlaim.ingestion.attachments import (
    AttachmentError,
    AttachmentLimits,
    AttachmentLoader,
    FileKind,
)


def _att(ref: str, kind: str = "image", att_id: str = "att-1") -> Attachment:
    return Attachment(
        attachment_id=att_id, attachment_type=kind, type_origin="declared", source_ref=ref
    )


def _load_error(
    loader: AttachmentLoader, ref: str, base: Path, kind: str = "image"
) -> AttachmentError:
    with pytest.raises(AttachmentError) as excinfo:
        loader.load(_att(ref, kind), base)
    return excinfo.value


def test_official_relative_paths_resolve_inside_data() -> None:
    contexts = official_contexts()
    loader = official_loader()
    ctx = contexts["CLM-SYN-001"]
    loaded = [loader.load(a, ctx.base_dir) for a in ctx.claim.attachments]
    assert [a.display_path for a in loaded] == [
        "data/sample-claim/damage-left-side.svg",
        "data/sample-claim/repair-estimate.txt",
    ]
    assert [a.kind for a in loaded] == [FileKind.SVG, FileKind.TEXT]
    assert len(loaded[1].sha256) == 64
    sample = contexts["CLM-DEMO-001"]
    assert all(loader.load(a, sample.base_dir) for a in sample.claim.attachments)


def test_missing_file_is_missing_attachment() -> None:
    error = _load_error(official_loader(), "nope.svg", DATA / "sample-claim").error
    assert error.code is ErrorCode.MISSING_ATTACHMENT
    assert error.recoverable
    assert error.attachment_id == "att-1"


@pytest.mark.parametrize(
    "ref",
    [
        "../../pyproject.toml",
        "../../src/vericlaim/__init__.py",
        "..\\..\\README.md",
        "../../../secret.svg",
    ],
)
def test_path_traversal_rejected(ref: str) -> None:
    error = _load_error(official_loader(), ref, DATA / "sample-claim").error
    assert error.code is ErrorCode.INVALID_INPUT
    assert "escapes" in error.message
    assert not error.recoverable


@pytest.mark.parametrize(
    "ref",
    [
        str(DATA / "sample-claim" / "damage-left-side.svg"),
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "\\\\server\\share\\a.png",
        "file:///etc/passwd",
        "https://example.invalid/a.png",
    ],
)
def test_absolute_paths_and_uris_rejected(ref: str) -> None:
    error = _load_error(official_loader(), ref, DATA / "sample-claim").error
    assert error.code is ErrorCode.INVALID_INPUT
    assert "absolute" in error.message or "never fetched" in error.message


def test_symlink_escape_rejected(tmp_path: Path) -> None:
    inside, outside = tmp_path / "root", tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()
    (outside / "secret.png").write_bytes(png_bytes())
    ref = "photo.png"
    try:
        os.symlink(outside / "secret.png", inside / "photo.png")
    except (OSError, NotImplementedError):
        if sys.platform != "win32":
            pytest.skip("symlink creation not permitted on this system")
        import _winapi  # Windows: a directory junction needs no special privilege

        _winapi.CreateJunction(str(outside), str(inside / "linked"))
        ref = "linked/secret.png"
    loader = AttachmentLoader([inside])
    error = _load_error(loader, ref, inside).error
    assert error.code is ErrorCode.INVALID_INPUT
    assert "after resolving links" in error.message


def test_oversized_file_rejected(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_text("x" * 2048, encoding="utf-8")
    loader = AttachmentLoader([tmp_path], AttachmentLimits(max_text_bytes=1024))
    error = _load_error(loader, "big.txt", tmp_path, kind="pdf").error
    assert error.code is ErrorCode.INVALID_INPUT
    assert "limit" in error.message


@pytest.mark.parametrize(
    ("name", "content", "kind", "message"),
    [
        ("photo.png", b"%PDF-1.7 not a png", "image", "content does not match"),
        ("doc.pdf", b"plain text pretending", "pdf", "content does not match"),
        ("photo.svg", b"\x89PNG\r\n\x1a\nxxxx", "image", "content does not match"),
        ("estimate.txt", b"\x00\x01\x02binary", "pdf", "content does not match"),
        ("photo.gif", b"GIF89a", "image", "unsupported file extension"),
        ("photo.txt", b"text", "image", "not valid for a image"),
        ("empty.txt", b"", "pdf", "empty"),
    ],
)
def test_unsupported_or_mismatched_content_rejected(
    tmp_path: Path, name: str, content: bytes, kind: str, message: str
) -> None:
    (tmp_path / name).write_bytes(content)
    error = _load_error(AttachmentLoader([tmp_path]), name, tmp_path, kind=kind).error
    assert error.code is ErrorCode.INVALID_INPUT
    assert message in error.message


def test_directory_is_not_a_file(tmp_path: Path) -> None:
    (tmp_path / "folder.png").mkdir()
    error = _load_error(AttachmentLoader([tmp_path]), "folder.png", tmp_path).error
    assert "not a regular file" in error.message


def test_genuine_pdf_and_display_paths(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "estimate.pdf").write_bytes(text_pdf(["Total TTC: 10 EUR"]))
    loaded = AttachmentLoader([tmp_path]).load(_att("estimate.pdf", "pdf"), tmp_path / "sub")
    assert loaded.kind is FileKind.PDF
    assert loaded.display_path == "sub/estimate.pdf"
    assert str(tmp_path) not in loaded.display_path


def test_loader_requires_roots() -> None:
    with pytest.raises(ValueError, match="allowed root"):
        AttachmentLoader([])
    assert official_loader().roots == (DATA.resolve(),)
    assert REPO.resolve() not in official_loader().roots
