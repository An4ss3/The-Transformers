"""Secure attachment resolution and loading (M2.2).

Guarantees:

* Paths are resolved against the claim file's directory, **symlinks are resolved
  first**, and the final path must lie inside one of the authorized roots.
* Absolute paths, URLs/URIs and ``..`` escapes outside the roots are rejected.
  Nothing is ever downloaded or executed.
* Only regular files with a supported extension **and** matching content
  signature are accepted (TXT, PDF, PNG, JPEG, SVG).
* Per-kind size limits are enforced before and during reading.

Failures raise :class:`AttachmentError` carrying an M1 ``StructuredError``:
``missing_attachment`` (file absent) or ``invalid_input`` (unsafe, unsupported,
oversized or mismatched). ``invalid_input`` is fatal for *that attachment* only
(``attachment_id`` is set); the claim keeps being processed.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath

from vericlaim.core.claim import Attachment
from vericlaim.core.enums import AttachmentType, ErrorCode
from vericlaim.core.errors import StructuredError

COMPONENT = "attachment-loader"


class FileKind(StrEnum):
    TEXT = "text"
    PDF = "pdf"
    PNG = "png"
    JPEG = "jpeg"
    SVG = "svg"


MEDIA_TYPES: dict[FileKind, str] = {
    FileKind.TEXT: "text/plain",
    FileKind.PDF: "application/pdf",
    FileKind.PNG: "image/png",
    FileKind.JPEG: "image/jpeg",
    FileKind.SVG: "image/svg+xml",
}
EXTENSION_KINDS: dict[str, FileKind] = {
    ".txt": FileKind.TEXT,
    ".pdf": FileKind.PDF,
    ".png": FileKind.PNG,
    ".jpg": FileKind.JPEG,
    ".jpeg": FileKind.JPEG,
    ".svg": FileKind.SVG,
}
ATTACHMENT_KINDS: dict[AttachmentType, frozenset[FileKind]] = {
    AttachmentType.IMAGE: frozenset({FileKind.PNG, FileKind.JPEG, FileKind.SVG}),
    AttachmentType.PDF: frozenset({FileKind.PDF, FileKind.TEXT}),
    AttachmentType.AUDIO: frozenset(),
}
_URI_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclass(frozen=True)
class AttachmentLimits:
    """Configurable processing limits. Defaults suit synthetic claims on a laptop."""

    max_text_bytes: int = 1 * 1024 * 1024
    max_pdf_bytes: int = 20 * 1024 * 1024
    max_image_bytes: int = 20 * 1024 * 1024
    max_svg_bytes: int = 2 * 1024 * 1024
    max_image_pixels: int = 40_000_000
    """Decoded pixel budget per image (decompression-bomb guard)."""
    max_svg_dimension: float = 10_000.0
    """Largest accepted SVG canvas side, in SVG user units."""
    max_svg_elements: int = 5_000
    max_pdf_pages: int = 50
    max_rendered_pages: int = 3
    """Pages of a scanned PDF rendered for AI-assisted reading."""
    max_model_image_side: int = 1600
    """Longest side (pixels) of images sent to a provider; aspect ratio preserved."""

    def max_bytes(self, kind: FileKind) -> int:
        return {
            FileKind.TEXT: self.max_text_bytes,
            FileKind.PDF: self.max_pdf_bytes,
            FileKind.PNG: self.max_image_bytes,
            FileKind.JPEG: self.max_image_bytes,
            FileKind.SVG: self.max_svg_bytes,
        }[kind]


@dataclass(frozen=True)
class LoadedAttachment:
    attachment_id: str
    source_ref: str
    """Reference exactly as written in the claim."""
    display_path: str
    """Root-relative POSIX path of the resolved file (never a local absolute path)."""
    kind: FileKind
    media_type: str
    data: bytes = field(repr=False)
    sha256: str

    @property
    def size(self) -> int:
        return len(self.data)


class AttachmentError(Exception):
    def __init__(self, error: StructuredError) -> None:
        self.error = error
        super().__init__(f"{error.code.value}: {error.message}")


def _fail(attachment: Attachment, code: ErrorCode, message: str) -> AttachmentError:
    return AttachmentError(
        StructuredError(
            code=code,
            message=f"{attachment.attachment_id} ({attachment.source_ref}): {message}",
            component=COMPONENT,
            recoverable=code is not ErrorCode.INVALID_INPUT,
            attachment_id=attachment.attachment_id,
        )
    )


def _within(child: Path, root: Path) -> bool:
    child_n, root_n = os.path.normcase(str(child)), os.path.normcase(str(root))
    try:
        return os.path.commonpath([child_n, root_n]) == root_n
    except ValueError:  # different drives on Windows
        return False


def sniff_kind(data: bytes) -> FileKind | None:
    """Identify content by signature; ``None`` when it matches no supported kind."""
    if data.startswith(b"%PDF-"):
        return FileKind.PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return FileKind.PNG
    if data.startswith(b"\xff\xd8\xff"):
        return FileKind.JPEG
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<"):
        lowered = head.lower()
        if b"<svg" in lowered:
            return FileKind.SVG
        return None
    if b"\x00" in data:
        return None
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return FileKind.TEXT


class AttachmentLoader:
    """Loads claim attachments from inside authorized roots only."""

    def __init__(
        self,
        allowed_roots: list[Path] | tuple[Path, ...],
        limits: AttachmentLimits | None = None,
        *,
        display_root: Path | None = None,
    ) -> None:
        if not allowed_roots:
            raise ValueError("at least one allowed root is required")
        self.roots = tuple(Path(r).resolve(strict=True) for r in allowed_roots)
        self.limits = limits or AttachmentLimits()
        self.display_root = display_root.resolve() if display_root else None

    def resolve(self, attachment: Attachment, base_dir: Path | None) -> Path:
        ref = attachment.source_ref.strip()
        if _URI_RE.match(ref) and not PureWindowsPath(ref).drive:
            raise _fail(attachment, ErrorCode.INVALID_INPUT, "URI/URL references are never fetched")
        if (
            PurePosixPath(ref).is_absolute()
            or PureWindowsPath(ref).is_absolute()
            or (PureWindowsPath(ref).drive or ref.startswith(("\\\\", "//")))
        ):
            raise _fail(attachment, ErrorCode.INVALID_INPUT, "absolute paths are not authorized")
        if base_dir is None:
            raise _fail(
                attachment,
                ErrorCode.INVALID_INPUT,
                "no base directory: relative attachment cannot be resolved",
            )
        candidate = Path(base_dir) / Path(ref.replace("\\", "/"))
        try:
            resolved = candidate.resolve(strict=True)  # follows symlinks before containment
        except FileNotFoundError as exc:
            lexical = Path(os.path.normpath(candidate))
            if not any(_within(lexical, root) for root in self.roots):
                raise _fail(
                    attachment, ErrorCode.INVALID_INPUT, "path escapes the authorized data roots"
                ) from exc
            raise _fail(attachment, ErrorCode.MISSING_ATTACHMENT, "file not found") from exc
        except (OSError, RuntimeError) as exc:
            raise _fail(attachment, ErrorCode.INVALID_INPUT, "path cannot be resolved") from exc
        if not any(_within(resolved, root) for root in self.roots):
            raise _fail(
                attachment,
                ErrorCode.INVALID_INPUT,
                "path escapes the authorized data roots (after resolving links)",
            )
        if not resolved.is_file():
            raise _fail(attachment, ErrorCode.INVALID_INPUT, "not a regular file")
        return resolved

    def _display(self, path: Path) -> str:
        for root in (*((self.display_root,) if self.display_root else ()), *self.roots):
            if _within(path, root):
                relative = os.path.relpath(path, root)
                return PurePosixPath(*Path(relative).parts).as_posix()
        return path.name  # pragma: no cover - resolve() guarantees containment

    def load(self, attachment: Attachment, base_dir: Path | None) -> LoadedAttachment:
        path = self.resolve(attachment, base_dir)
        extension = path.suffix.lower()
        kind = EXTENSION_KINDS.get(extension)
        if kind is None:
            raise _fail(
                attachment,
                ErrorCode.INVALID_INPUT,
                f"unsupported file extension {extension or '(none)'!r}",
            )
        if kind not in ATTACHMENT_KINDS[attachment.attachment_type]:
            raise _fail(
                attachment,
                ErrorCode.INVALID_INPUT,
                f"{kind.value} file is not valid for a {attachment.attachment_type.value} "
                "attachment",
            )
        limit = self.limits.max_bytes(kind)
        size = path.stat().st_size
        if size > limit:
            raise _fail(
                attachment,
                ErrorCode.INVALID_INPUT,
                f"file is {size} bytes, above the {limit}-byte limit for {kind.value}",
            )
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise _fail(attachment, ErrorCode.INVALID_INPUT, "file grew beyond the size limit")
        if not data:
            raise _fail(attachment, ErrorCode.INVALID_INPUT, "file is empty")
        sniffed = sniff_kind(data)
        if sniffed is not kind:
            raise _fail(
                attachment,
                ErrorCode.INVALID_INPUT,
                f"content does not match the {extension} extension "
                f"(detected {sniffed.value if sniffed else 'unknown'})",
            )
        return LoadedAttachment(
            attachment_id=attachment.attachment_id,
            source_ref=attachment.source_ref,
            display_path=self._display(path),
            kind=kind,
            media_type=MEDIA_TYPES[kind],
            data=data,
            sha256=hashlib.sha256(data).hexdigest(),
        )
