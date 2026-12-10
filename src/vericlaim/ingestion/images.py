"""Safe image decoding, SVG sanitization/rasterization and model-input preparation.

SVG handling (``docs/M2_MULTIMODAL_EXTRACTION.md``):

* The SVG is parsed with the standard library only after rejecting DOCTYPE,
  ENTITY and processing-instruction content (no entity expansion, no external
  DTD). Active or externally linked content is **rejected**, not stripped:
  ``<script>``, ``<foreignObject>``, XInclude/``<link>``, event-handler
  attributes, ``javascript:``, any ``href``/``src``/``url(...)`` that is not a
  same-document ``#fragment`` (``data:`` images included), and in CSS any escape,
  at-rule (``@import``, ``@font-face``) or non-``url()`` resource function.
* By default text-bearing elements (``<text>``, ``<title>``, ``<desc>``,
  ``<metadata>``) are removed **before** rasterization. The official synthetic
  SVGs print the expected answer in text; removing it forces genuine visual
  analysis. The removal is recorded as a preprocessing step.
* Rasterization uses PyMuPDF (MuPDF) in memory; no external resource is fetched
  because none can survive the checks above.

Raster images are decoded with Pillow after a pixel-budget check
(decompression-bomb guard), EXIF orientation is applied and the image is
downscaled (aspect ratio preserved) only when larger than the model-input limit.
"""

from __future__ import annotations

import io
import re
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError

from vericlaim.core.enums import ErrorCode
from vericlaim.ingestion.attachments import AttachmentLimits, FileKind, LoadedAttachment

pymupdf.TOOLS.mupdf_display_errors(False)

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
_FORBIDDEN_ELEMENTS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "embed",
        "object",
        "audio",
        "video",
        "animate",
        "animatemotion",
        "animatetransform",
        "set",
        "handler",
        "listener",
        "include",
        "link",
        "font-face-uri",
        "color-profile",
    }
)
_TEXT_ELEMENTS = frozenset({"text", "title", "desc", "metadata", "tspan", "textpath"})
_URL_IN_STYLE = re.compile(r"url\(\s*['\"]?\s*([^)'\"]*)", re.I)
_CSS_FUNCTION = re.compile(r"\b(url|image-set|image|src|element|cross-fade)\s*\(", re.I)


class ImageProcessingError(ValueError):
    """The image is unsafe, malformed or outside the processing limits."""

    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class PreparedImage:
    """Image bytes ready for a provider, with the transformations applied."""

    data: bytes = field(repr=False)
    media_type: str
    width: int
    height: int
    original_width: int | float
    original_height: int | float
    source_kind: FileKind
    steps: tuple[str, ...]
    synthetic_rendering: bool
    """True for rasterized vector drawings (not photographs)."""

    def metadata(self) -> dict[str, object]:
        return {
            "source_format": self.source_kind.value,
            "model_input_media_type": self.media_type,
            "original_size": [self.original_width, self.original_height],
            "model_input_size": [self.width, self.height],
            "steps": list(self.steps),
            "synthetic_rendering": self.synthetic_rendering,
        }


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _check_href(value: str) -> None:
    """Only same-document ``#fragment`` references are allowed.

    Embedded ``data:`` images are refused too: MuPDF would decode them without the
    pixel-budget check applied to raster attachments.
    """
    if value.strip().startswith("#"):
        return
    raise ImageProcessingError(f"SVG references external or embedded content: {value[:60]!r}")


def _check_css(css: str) -> None:
    """Validate CSS from a ``style`` attribute or ``<style>`` element."""
    if "\\" in css:
        raise ImageProcessingError("SVG CSS escapes are rejected")
    if "@" in css:
        raise ImageProcessingError("SVG CSS at-rules (@import, @font-face, ...) are rejected")
    for match in _CSS_FUNCTION.finditer(css):
        if match.group(1).lower() != "url":
            raise ImageProcessingError(f"SVG CSS function {match.group(1)}() is rejected")
    for match in _URL_IN_STYLE.finditer(css):
        _check_href(match.group(1) or "")


def sanitize_svg(
    data: bytes, limits: AttachmentLimits, *, strip_text: bool = True
) -> tuple[bytes, list[str]]:
    """Validate an untrusted SVG and return safe bytes plus the steps applied."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImageProcessingError("SVG is not valid UTF-8") from exc
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ImageProcessingError("SVG with DOCTYPE/ENTITY declarations is rejected")
    if re.search(r"<\?(?!xml\s)", text):
        raise ImageProcessingError("SVG processing instructions are rejected")
    try:
        # DOCTYPE/ENTITY were rejected above, so expat cannot expand entities or load a DTD.
        root = ET.fromstring(text)  # noqa: S314
    except ET.ParseError as exc:
        raise ImageProcessingError(
            f"malformed SVG: {exc}", code=ErrorCode.EXTRACTION_FAILED
        ) from exc
    if _local(root.tag) != "svg":
        raise ImageProcessingError("root element is not <svg>")
    elements = list(root.iter())
    if len(elements) > limits.max_svg_elements:
        raise ImageProcessingError(f"SVG has more than {limits.max_svg_elements} elements")
    for element in elements:
        name = _local(element.tag)
        if name in _FORBIDDEN_ELEMENTS:
            raise ImageProcessingError(f"SVG contains forbidden element <{name}>")
        for attr, value in element.attrib.items():
            attr_name = _local(attr)
            if attr_name.startswith("on"):
                raise ImageProcessingError(f"SVG contains event handler attribute {attr_name}")
            if attr_name in {"href", "src"}:
                _check_href(value)
            if "javascript:" in value.lower():
                raise ImageProcessingError("SVG contains a javascript: URI")
            if attr_name == "style":
                _check_css(value)
            for match in _URL_IN_STYLE.finditer(value):  # presentation attrs: fill="url(#g)"
                _check_href(match.group(1) or "")
        if name == "style":
            _check_css("".join(element.itertext()))
    steps = ["svg_validated"]
    if strip_text:
        removed = 0
        for parent in list(root.iter()):
            for child in list(parent):
                if _local(child.tag) in _TEXT_ELEMENTS:
                    parent.remove(child)
                    removed += 1
        for key in [k for k in root.attrib if _local(k) in {"aria-labelledby", "aria-label"}]:
            del root.attrib[key]
        steps.append(f"svg_text_removed:{removed}")
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    return ET.tostring(root, encoding="utf-8"), steps


def rasterize_svg(
    attachment: LoadedAttachment, limits: AttachmentLimits, *, strip_text: bool = True
) -> PreparedImage:
    safe, steps = sanitize_svg(attachment.data, limits, strip_text=strip_text)
    try:
        doc = pymupdf.open(stream=safe, filetype="svg")
    except Exception as exc:  # MuPDF raises several internal types
        raise ImageProcessingError(
            f"SVG could not be rendered: {type(exc).__name__}", code=ErrorCode.EXTRACTION_FAILED
        ) from exc
    with doc:
        if doc.page_count != 1:
            raise ImageProcessingError("SVG did not render to exactly one page")
        rect = doc[0].rect
        width, height = rect.width, rect.height
        if width <= 0 or height <= 0:
            raise ImageProcessingError("SVG has an empty canvas")
        if max(width, height) > limits.max_svg_dimension:
            raise ImageProcessingError(f"SVG canvas {width:g}x{height:g} exceeds the limit")
        scale = min(1.0, limits.max_model_image_side / max(width, height))
        pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        png = pix.tobytes("png")
        steps.append(f"rasterized:{pix.width}x{pix.height}")
    return PreparedImage(
        data=png,
        media_type="image/png",
        width=pix.width,
        height=pix.height,
        original_width=round(width, 2),
        original_height=round(height, 2),
        source_kind=FileKind.SVG,
        steps=tuple(steps),
        synthetic_rendering=True,
    )


def prepare_raster(attachment: LoadedAttachment, limits: AttachmentLimits) -> PreparedImage:
    expected = {FileKind.PNG: "PNG", FileKind.JPEG: "JPEG"}[attachment.kind]
    steps: list[str] = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(attachment.data))
            if image.format != expected:
                raise ImageProcessingError(f"decoded format {image.format} is not {expected}")
            original = image.size
            if original[0] * original[1] > limits.max_image_pixels:
                raise ImageProcessingError(
                    f"image {original[0]}x{original[1]} exceeds the pixel budget"
                )
            image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageProcessingError("image exceeds the decompression-bomb limit") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ImageProcessingError(
            f"malformed image: {type(exc).__name__}", code=ErrorCode.EXTRACTION_FAILED
        ) from exc
    orientation = image.getexif().get(0x0112, 1)
    if orientation != 1:
        image = ImageOps.exif_transpose(image)
        steps.append(f"exif_orientation_{orientation}_applied")
    if image.mode not in {"RGB", "L"}:
        steps.append(f"mode_{image.mode}_to_RGB")
        image = image.convert("RGB")
    if max(image.size) > limits.max_model_image_side:
        before = image.size
        image.thumbnail(
            (limits.max_model_image_side, limits.max_model_image_side), Image.Resampling.LANCZOS
        )
        steps.append(f"resized:{before[0]}x{before[1]}->{image.size[0]}x{image.size[1]}")
    if min(image.size) < 32:
        raise ImageProcessingError(
            f"image {image.size[0]}x{image.size[1]} is too small", code=ErrorCode.LOW_QUALITY
        )
    buffer = io.BytesIO()
    if attachment.kind is FileKind.JPEG:
        image.save(buffer, format="JPEG", quality=90)
        media = "image/jpeg"
    else:
        image.save(buffer, format="PNG")
        media = "image/png"
    return PreparedImage(
        data=buffer.getvalue(),
        media_type=media,
        width=image.size[0],
        height=image.size[1],
        original_width=original[0],
        original_height=original[1],
        source_kind=attachment.kind,
        steps=tuple(steps),
        synthetic_rendering=False,
    )


def prepare_image(
    attachment: LoadedAttachment, limits: AttachmentLimits, *, strip_svg_text: bool = True
) -> PreparedImage:
    if attachment.kind is FileKind.SVG:
        return rasterize_svg(attachment, limits, strip_text=strip_svg_text)
    if attachment.kind in {FileKind.PNG, FileKind.JPEG}:
        return prepare_raster(attachment, limits)
    raise ImageProcessingError(f"{attachment.kind.value} is not an image")
