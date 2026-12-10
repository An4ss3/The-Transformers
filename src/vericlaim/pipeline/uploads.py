"""Safe custom-claim import (M4.3): isolated temporary directory, strict file rules.

* The claim JSON and its attachments are written to a fresh temporary directory, which is
  the **only** attachment root; references outside it (``..``, absolute paths, URLs) are
  rejected by ``AttachmentLoader``.
* File names must be plain names (no directory separators, no ``..``, no drive or
  scheme), with an allowed extension. Duplicates are refused (exclusive create).
* Size and count limits apply before anything is written.
* The directory is deleted when the analysis returns; image previews needed by the UI
  are kept in memory in the run.

Uploaded claims use the official synthetic policy register. Only authorized synthetic
data may be sent to Gemini in live mode.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRun, RunMode

MAX_CLAIM_BYTES = 256 * 1024
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_ATTACHMENTS = 8
ATTACHMENT_EXTENSIONS = frozenset({".svg", ".png", ".jpg", ".jpeg", ".pdf", ".txt"})
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,99}$")


class UploadError(ValueError):
    pass


def safe_name(name: str, allowed: frozenset[str]) -> str:
    if any(ch in name for ch in ("/", "\\", ":", "\x00")) or ".." in name:
        raise UploadError(f"file name {name!r} is not a plain file name")
    if not _NAME.fullmatch(name):
        raise UploadError(f"file name {name!r} has unsupported characters")
    if Path(name).suffix.lower() not in allowed:
        raise UploadError(f"file type of {name!r} is not allowed")
    return name


@contextmanager
def staged_upload(
    claim_name: str, claim_bytes: bytes, attachments: Sequence[tuple[str, bytes]]
) -> Iterator[Path]:
    name = safe_name(claim_name, frozenset({".json"}))
    if len(claim_bytes) > MAX_CLAIM_BYTES:
        raise UploadError(f"claim file is larger than {MAX_CLAIM_BYTES} bytes")
    try:
        json.loads(claim_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UploadError(f"claim file is not valid UTF-8 JSON: {exc}") from exc
    if len(attachments) > MAX_ATTACHMENTS:
        raise UploadError(f"at most {MAX_ATTACHMENTS} attachments are accepted")
    names = [safe_name(n, ATTACHMENT_EXTENSIONS) for n, _ in attachments]
    if len({n.lower() for n in [*names, name]}) != len(names) + 1:
        raise UploadError("duplicate file names are not accepted")
    for n, data in attachments:
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise UploadError(f"{n} is larger than {MAX_ATTACHMENT_BYTES} bytes")
    with tempfile.TemporaryDirectory(prefix="vericlaim-upload-") as tmp:
        root = Path(tmp).resolve()
        for n, data in attachments:
            with (root / n).open("xb") as handle:
                handle.write(data)
        claim_path = root / name
        with claim_path.open("xb") as handle:
            handle.write(claim_bytes)
        yield claim_path


def analyze_upload(
    coordinator: Coordinator,
    claim_name: str,
    claim_bytes: bytes,
    attachments: Sequence[tuple[str, bytes]],
    *,
    mode: RunMode,
    claim_id: str | None = None,
    confirm_live_synthetic: bool = False,
    max_attempts: int | None = None,
) -> AnalysisRun:
    with staged_upload(claim_name, claim_bytes, attachments) as claim_path:
        return coordinator.analyze_file(
            claim_path,
            claim_id=claim_id,
            roots=(claim_path.parent,),
            display_root=claim_path.parent,
            mode=mode,
            confirm_live_synthetic=confirm_live_synthetic,
            max_attempts=max_attempts,
        )
