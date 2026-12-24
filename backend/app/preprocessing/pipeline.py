from __future__ import annotations

import io
import time
import uuid
from typing import Any

import pdfplumber
import pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException
from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import PreprocessingSettings
from app.preprocessing.ocr import OcrEngine, OcrWord
from app.preprocessing.schemas import (
    COORDINATE_SYSTEM,
    PREPROCESSING_SCHEMA_VERSION,
    BoundingBox,
    OcrExecutionError,
    PermanentPreprocessingError,
    PreprocessedDocument,
    PreprocessedPage,
    PreprocessedWord,
)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def normalize_bbox(
    *,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    page_width: float,
    page_height: float,
) -> BoundingBox:
    """Normalize pixel/point coordinates (top-left origin) into [0.0, 1.0] page bounds."""
    if page_width <= 0 or page_height <= 0:
        raise PermanentPreprocessingError("Page dimensions must be positive.")
    nx0 = _clamp01(x0 / page_width)
    ny0 = _clamp01(y0 / page_height)
    nx1 = _clamp01(x1 / page_width)
    ny1 = _clamp01(y1 / page_height)
    if nx0 > nx1 or ny0 > ny1:
        raise PermanentPreprocessingError("Invalid inverted word bounding box.")
    return BoundingBox(x0=nx0, y0=ny0, x1=nx1, y1=ny1)


def _is_text_layer_usable(
    words: list[dict[str, Any]],
    raw_text: str,
    settings: PreprocessingSettings,
) -> bool:
    non_ws_chars = len("".join(raw_text.split()))
    return (
        len(words) >= settings.min_text_layer_words
        and non_ws_chars >= settings.min_text_layer_chars
    )


def _preprocess_pil_image(
    image: Image.Image,
    settings: PreprocessingSettings,
) -> Image.Image:
    """Apply restrained, coordinate-preserving preprocessing before OCR."""
    oriented = ImageOps.exif_transpose(image)
    width, height = oriented.size
    if width <= 0 or height <= 0:
        raise PermanentPreprocessingError("Image has invalid zero dimensions.")
    if width > settings.max_image_dimension or height > settings.max_image_dimension:
        raise PermanentPreprocessingError("Image dimensions exceed configured maximum.")
    if width * height > settings.max_image_pixels:
        raise PermanentPreprocessingError("Image pixel count exceeds configured maximum.")

    grayscale = oriented.convert("L")
    return ImageOps.autocontrast(grayscale, cutoff=1)


def _reconstruct_ocr_text(ocr_words: list[OcrWord]) -> str:
    if not ocr_words:
        return ""
    lines: list[str] = []
    current_key = ocr_words[0].line_key
    current_tokens: list[str] = []
    for word in ocr_words:
        if word.line_key != current_key:
            lines.append(" ".join(current_tokens))
            current_key = word.line_key
            current_tokens = [word.text]
        else:
            current_tokens.append(word.text)
    if current_tokens:
        lines.append(" ".join(current_tokens))
    return "\n".join(lines)


def _run_ocr_on_image(
    image: Image.Image,
    *,
    page_index: int,
    page_width: float,
    page_height: float,
    settings: PreprocessingSettings,
    ocr_engine: OcrEngine,
    doc_deadline: float,
) -> PreprocessedPage:
    remaining = doc_deadline - time.monotonic()
    if remaining <= 0:
        raise OcrExecutionError("Document OCR processing timeout exceeded.")
    page_timeout = min(settings.ocr_timeout_per_page_seconds, remaining)

    prepared = _preprocess_pil_image(image, settings)
    ocr_words = ocr_engine.recognize(prepared, timeout_seconds=page_timeout)

    if not ocr_words:
        return PreprocessedPage(
            page_index=page_index,
            width=page_width,
            height=page_height,
            coordinate_system=COORDINATE_SYSTEM,
            processing_path="empty",
            text="",
            words=[],
            warnings=["No text recognized on page."],
        )

    words = [
        PreprocessedWord(
            text=w.text,
            bbox=w.bbox,
            confidence=w.confidence,
            page_index=page_index,
        )
        for w in ocr_words
    ]
    return PreprocessedPage(
        page_index=page_index,
        width=page_width,
        height=page_height,
        coordinate_system=COORDINATE_SYSTEM,
        processing_path="ocr",
        text=_reconstruct_ocr_text(ocr_words),
        words=words,
    )


def preprocess_image_bytes(
    data: bytes,
    *,
    document_id: uuid.UUID,
    mime_type: str,
    settings: PreprocessingSettings,
    ocr_engine: OcrEngine,
) -> PreprocessedDocument:
    """Load, validate, preprocess, and OCR a JPG or PNG image."""
    if not data:
        raise PermanentPreprocessingError("Image file is empty.")

    try:
        with Image.open(io.BytesIO(data)) as img:
            raw_w, raw_h = img.size
            if (
                raw_w <= 0
                or raw_h <= 0
                or raw_w > settings.max_image_dimension
                or raw_h > settings.max_image_dimension
                or (raw_w * raw_h) > settings.max_image_pixels
            ):
                raise PermanentPreprocessingError("Image dimensions exceed configured limits.")
            oriented = ImageOps.exif_transpose(img)
            width, height = oriented.size
            if (
                width <= 0
                or height <= 0
                or width > settings.max_image_dimension
                or height > settings.max_image_dimension
                or (width * height) > settings.max_image_pixels
            ):
                raise PermanentPreprocessingError("Image dimensions exceed configured limits.")
            oriented.load()
            doc_deadline = time.monotonic() + settings.ocr_timeout_document_seconds
            page = _run_ocr_on_image(
                oriented,
                page_index=0,
                page_width=float(width),
                page_height=float(height),
                settings=settings,
                ocr_engine=ocr_engine,
                doc_deadline=doc_deadline,
            )
    except Image.DecompressionBombError as exc:
        raise PermanentPreprocessingError("Image exceeds decompression bomb pixel limit.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise PermanentPreprocessingError("Malformed or corrupt image file.") from exc

    doc_warnings = list(page.warnings)
    return PreprocessedDocument(
        schema_version=PREPROCESSING_SCHEMA_VERSION,
        document_id=document_id,
        mime_type=mime_type,
        processing_path=page.processing_path,
        page_count=1,
        status="succeeded_with_warnings" if doc_warnings else "succeeded",
        warnings=doc_warnings,
        pages=[page],
    )


def _render_pdf_page(
    pdf_doc: pdfium.PdfDocument,
    page_index: int,
    settings: PreprocessingSettings,
) -> Image.Image:
    page = pdf_doc[page_index]
    scale = settings.pdf_render_dpi / 72.0
    width_pt, height_pt = page.get_size()
    est_w = int(width_pt * scale)
    est_h = int(height_pt * scale)
    if (
        est_w <= 0
        or est_h <= 0
        or est_w > settings.max_image_dimension
        or est_h > settings.max_image_dimension
        or (est_w * est_h) > settings.max_image_pixels
    ):
        raise PermanentPreprocessingError("Rendered PDF page exceeds pixel/dimension limits.")
    bitmap = page.render(scale=scale)
    try:
        return bitmap.to_pil()
    finally:
        bitmap.close()


def preprocess_pdf_bytes(
    data: bytes,
    *,
    document_id: uuid.UUID,
    settings: PreprocessingSettings,
    ocr_engine: OcrEngine,
) -> PreprocessedDocument:
    """Extract digital text layer per page, falling back to OCR for scanned pages."""
    if not data:
        raise PermanentPreprocessingError("PDF file is empty.")

    doc_deadline = time.monotonic() + settings.ocr_timeout_document_seconds
    pages_out: list[PreprocessedPage] = []
    doc_warnings: list[str] = []
    pdf_render_doc: pdfium.PdfDocument | None = None

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            page_count = len(pdf.pages)
            if page_count == 0:
                raise PermanentPreprocessingError("PDF contains zero pages.")
            if page_count > settings.max_pdf_pages:
                raise PermanentPreprocessingError(
                    f"PDF page count ({page_count}) exceeds limit of {settings.max_pdf_pages}."
                )

            for idx, page in enumerate(pdf.pages):
                page_w = float(page.width)
                page_h = float(page.height)
                if page_w <= 0 or page_h <= 0:
                    raise PermanentPreprocessingError("PDF page has invalid dimensions.")

                raw_words = page.extract_words(keep_blank_chars=False, use_text_flow=True) or []
                raw_text = page.extract_text() or ""

                if _is_text_layer_usable(raw_words, raw_text, settings):
                    norm_words = [
                        PreprocessedWord(
                            text=w["text"],
                            bbox=normalize_bbox(
                                x0=float(w["x0"]),
                                y0=float(w["top"]),
                                x1=float(w["x1"]),
                                y1=float(w["bottom"]),
                                page_width=page_w,
                                page_height=page_h,
                            ),
                            confidence=None,
                            page_index=idx,
                        )
                        for w in raw_words
                        if str(w.get("text", "")).strip()
                    ]
                    pages_out.append(
                        PreprocessedPage(
                            page_index=idx,
                            width=page_w,
                            height=page_h,
                            coordinate_system=COORDINATE_SYSTEM,
                            processing_path="text_layer",
                            text=raw_text.strip(),
                            words=norm_words,
                        )
                    )
                else:
                    if pdf_render_doc is None:
                        try:
                            pdf_render_doc = pdfium.PdfDocument(data)
                        except pdfium.PdfiumError as exc:
                            raise PermanentPreprocessingError(
                                "Failed to open PDF for page rendering."
                            ) from exc
                    rendered_img = _render_pdf_page(pdf_render_doc, idx, settings)
                    ocr_page = _run_ocr_on_image(
                        rendered_img,
                        page_index=idx,
                        page_width=page_w,
                        page_height=page_h,
                        settings=settings,
                        ocr_engine=ocr_engine,
                        doc_deadline=doc_deadline,
                    )
                    pages_out.append(ocr_page)
                    doc_warnings.extend(ocr_page.warnings)
    except PDFPasswordIncorrect as exc:
        raise PermanentPreprocessingError(
            "Encrypted or password-protected PDFs are not supported."
        ) from exc
    except PdfminerException as exc:
        inner = exc.args[0] if exc.args else None
        if isinstance(inner, PDFPasswordIncorrect):
            raise PermanentPreprocessingError(
                "Encrypted or password-protected PDFs are not supported."
            ) from exc
        raise PermanentPreprocessingError("Malformed or corrupt PDF document.") from exc
    except (PDFSyntaxError, pdfium.PdfiumError, OSError, ValueError) as exc:
        if isinstance(exc, PermanentPreprocessingError):
            raise
        raise PermanentPreprocessingError("Malformed or corrupt PDF document.") from exc
    finally:
        if pdf_render_doc is not None:
            pdf_render_doc.close()

    paths = {p.processing_path for p in pages_out}
    if paths == {"text_layer"}:
        doc_path = "text_layer"
    elif paths == {"ocr"}:
        doc_path = "ocr"
    elif paths == {"empty"}:
        doc_path = "empty"
    elif "ocr" in paths and "text_layer" in paths:
        doc_path = "mixed"
    elif "text_layer" in paths:
        doc_path = "text_layer"
    elif "ocr" in paths:
        doc_path = "ocr"
    else:
        doc_path = "empty"

    return PreprocessedDocument(
        schema_version=PREPROCESSING_SCHEMA_VERSION,
        document_id=document_id,
        mime_type="application/pdf",
        processing_path=doc_path,  # type: ignore[arg-type]
        page_count=len(pages_out),
        status="succeeded_with_warnings" if doc_warnings else "succeeded",
        warnings=doc_warnings,
        pages=pages_out,
    )


def preprocess_document(
    data: bytes,
    *,
    document_id: uuid.UUID,
    mime_type: str,
    settings: PreprocessingSettings,
    ocr_engine: OcrEngine,
) -> PreprocessedDocument:
    """Route a supported document (PDF, JPG, PNG) through the normalized pipeline."""
    if mime_type == "application/pdf":
        return preprocess_pdf_bytes(
            data,
            document_id=document_id,
            settings=settings,
            ocr_engine=ocr_engine,
        )
    if mime_type in {"image/jpeg", "image/png"}:
        return preprocess_image_bytes(
            data,
            document_id=document_id,
            mime_type=mime_type,
            settings=settings,
            ocr_engine=ocr_engine,
        )
    raise PermanentPreprocessingError(f"Unsupported document MIME type: {mime_type}")
