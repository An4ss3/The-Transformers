"""Bound multipart bodies before handing them to the existing claim importer."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Request
from pydantic import Field, ValidationError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from vericlaim.core.base import ContractModel, Identifier
from vericlaim.pipeline.models import RunMode
from vericlaim.pipeline.uploads import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS, MAX_CLAIM_BYTES

MAX_UPLOAD_BODY_BYTES = MAX_ATTACHMENTS * MAX_ATTACHMENT_BYTES + MAX_CLAIM_BYTES + 64 * 1024


class _BodyTooLarge(MultiPartException):
    pass


class UploadRequestError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


class UploadOptions(ContractModel):
    mode: RunMode = RunMode.DETERMINISTIC
    claim_id: Identifier | None = None
    confirm_live_synthetic: bool = False
    max_attempts: Annotated[int, Field(ge=0, le=50)] | None = None


async def _bounded_body(request: Request) -> AsyncIterator[bytes]:
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_UPLOAD_BODY_BYTES:
            raise _BodyTooLarge("upload body too large")
        yield chunk


async def _read(file: UploadFile, maximum: int) -> bytes:
    data = await file.read(maximum + 1)
    if len(data) > maximum:
        raise UploadRequestError("uploaded file exceeds the size limit", 413)
    return data


async def read_upload(
    request: Request,
) -> tuple[str, bytes, list[tuple[str, bytes]], UploadOptions]:
    if request.headers.get("content-type", "").partition(";")[0] != "multipart/form-data":
        raise UploadRequestError("expected multipart/form-data", 415)
    parser = MultiPartParser(
        request.headers,
        _bounded_body(request),
        max_files=1 + MAX_ATTACHMENTS,
        max_fields=4,
        max_part_size=512,
    )
    try:
        form = await parser.parse()
    except _BodyTooLarge as exc:
        raise UploadRequestError(str(exc), 413) from exc
    except (MultiPartException, ValueError) as exc:
        raise UploadRequestError("invalid or oversized multipart form") from exc

    try:
        claim = form.getlist("claim")
        attachments = form.getlist("attachments")
        if len(claim) != 1 or not isinstance(claim[0], UploadFile):
            raise UploadRequestError("expected one claim JSON file")
        if any(not isinstance(file, UploadFile) for file in attachments):
            raise UploadRequestError("attachments must be files")
        flags = {}
        allowed = {"mode", "claim_id", "confirm_live_synthetic", "max_attempts"}
        for name, value in form.multi_items():
            if name in {"claim", "attachments"}:
                continue
            if name not in allowed or name in flags or not isinstance(value, str):
                raise UploadRequestError("unexpected or repeated upload option")
            flags[name] = value
        try:
            options = UploadOptions.model_validate(flags)
        except ValidationError as exc:
            raise UploadRequestError("invalid upload options") from exc
        if options.mode is RunMode.LIVE and not options.confirm_live_synthetic:
            raise UploadRequestError(
                "live mode requires explicit confirmation of synthetic data", 400
            )
        attachment_bytes = [
            (file.filename or "", await _read(file, MAX_ATTACHMENT_BYTES))
            for file in attachments
            if isinstance(file, UploadFile)
        ]
        claim_bytes = await _read(claim[0], MAX_CLAIM_BYTES)
        return claim[0].filename or "", claim_bytes, attachment_bytes, options
    finally:
        await form.close()
