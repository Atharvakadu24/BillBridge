from __future__ import annotations

import io
import subprocess
import uuid

import pytest
from PIL import Image

from app.config import PreprocessingSettings
from app.preprocessing.ocr import (
    OcrWord,
    TesseractOcrEngine,
    parse_tesseract_tsv,
)
from app.preprocessing.pipeline import (
    normalize_bbox,
    preprocess_document,
    preprocess_image_bytes,
    preprocess_pdf_bytes,
)
from app.preprocessing.schemas import (
    COORDINATE_SYSTEM,
    BoundingBox,
    OcrEngineUnavailableError,
    OcrExecutionError,
    PermanentPreprocessingError,
)

pytestmark = pytest.mark.unit


def build_minimal_pdf(page_texts: list[str]) -> bytes:
    """Build a valid multi-page PDF 1.4 with optional text streams using Helvetica."""
    objects: list[bytes] = []

    def _add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    catalog_id = _add(b"")  # placeholder 1
    pages_id = _add(b"")  # placeholder 2
    font_id = _add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text_line in page_texts:
        escaped = text_line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", "replace")
        content_id = _add(
            f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
            + stream_data
            + b"\nendstream"
        )
        page_id = _add(
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode(
        "ascii"
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


class _StubOcrEngine:
    def __init__(self, words: list[OcrWord] | None = None) -> None:
        self.calls: list[tuple[int, int]] = []
        self._words = (
            words
            if words is not None
            else [
                OcrWord(
                    text="INVOICE",
                    bbox=BoundingBox(x0=0.1, y0=0.1, x1=0.3, y1=0.2),
                    confidence=0.95,
                    line_key=(1, 1, 1),
                ),
                OcrWord(
                    text="TOTAL",
                    bbox=BoundingBox(x0=0.1, y0=0.3, x1=0.25, y1=0.4),
                    confidence=0.91,
                    line_key=(1, 1, 2),
                ),
            ]
        )

    def recognize(self, image: Image.Image, *, timeout_seconds: float) -> list[OcrWord]:
        self.calls.append(image.size)
        return list(self._words)


def test_bounding_box_validates_normalized_coordinates() -> None:
    box = BoundingBox(x0=0.1, y0=0.2, x1=0.5, y1=0.6)
    assert box.x0 == 0.1

    for bad in (
        {"x0": -0.1, "y0": 0.0, "x1": 0.5, "y1": 0.5},
        {"x0": 0.6, "y0": 0.0, "x1": 0.5, "y1": 0.5},
        {"x0": 0.0, "y0": 0.0, "x1": 1.2, "y1": 0.5},
        {"x0": float("nan"), "y0": 0.0, "x1": 0.5, "y1": 0.5},
    ):
        with pytest.raises(ValueError):
            BoundingBox(**bad)

    with pytest.raises(PermanentPreprocessingError):
        normalize_bbox(x0=10, y0=10, x1=20, y1=20, page_width=0, page_height=100)


def test_digital_pdf_extracts_text_layer_without_running_ocr() -> None:
    pdf_bytes = build_minimal_pdf(
        [
            "BillBridge Invoice 1001 GSTIN 27AAACB1234F1Z5 Total INR 1180",
            "Page Two Line Item Consulting Services Amount 1000",
        ]
    )
    ocr = _StubOcrEngine()
    res = preprocess_pdf_bytes(
        pdf_bytes,
        document_id=uuid.uuid4(),
        settings=PreprocessingSettings(),
        ocr_engine=ocr,
    )

    assert res.processing_path == "text_layer"
    assert res.page_count == 2
    assert res.status == "succeeded"
    assert ocr.calls == []
    assert res.pages[0].coordinate_system == COORDINATE_SYSTEM
    assert "BillBridge" in res.pages[0].text
    assert all(w.confidence is None for w in res.pages[0].words)


def test_mixed_pdf_falls_back_to_ocr_only_for_unusable_pages() -> None:
    pdf_bytes = build_minimal_pdf(
        [
            "BillBridge Digital Page One GSTIN 27AAACB1234F1Z5 Total 1000",
            "ab",  # Too short -> unusable text layer, triggers OCR fallback for page 2
        ]
    )
    ocr = _StubOcrEngine()
    res = preprocess_pdf_bytes(
        pdf_bytes,
        document_id=uuid.uuid4(),
        settings=PreprocessingSettings(),
        ocr_engine=ocr,
    )

    assert res.processing_path == "mixed"
    assert res.page_count == 2
    assert res.pages[0].processing_path == "text_layer"
    assert res.pages[1].processing_path == "ocr"
    assert len(ocr.calls) == 1
    assert res.pages[1].words[0].confidence == 0.95


def test_empty_ocr_page_marks_empty_with_warning() -> None:
    img = Image.new("RGB", (200, 100), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    ocr = _StubOcrEngine(words=[])
    res = preprocess_image_bytes(
        buf.getvalue(),
        document_id=uuid.uuid4(),
        mime_type="image/png",
        settings=PreprocessingSettings(),
        ocr_engine=ocr,
    )

    assert res.processing_path == "empty"
    assert res.status == "succeeded_with_warnings"
    assert res.pages[0].words == []
    assert len(res.warnings) == 1


def test_image_exif_orientation_transposes_before_ocr() -> None:
    img = Image.new("RGB", (100, 200), color="white")
    exif = img.getexif()
    exif[274] = 6  # Rotate 90 CW -> transposed size becomes (200, 100)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    ocr = _StubOcrEngine()
    res = preprocess_image_bytes(
        buf.getvalue(),
        document_id=uuid.uuid4(),
        mime_type="image/jpeg",
        settings=PreprocessingSettings(),
        ocr_engine=ocr,
    )

    assert res.pages[0].width == 200.0
    assert res.pages[0].height == 100.0
    assert ocr.calls == [(200, 100)]


def test_invalid_inputs_and_resource_limits_raise_permanent_errors() -> None:
    ocr = _StubOcrEngine()
    doc_id = uuid.uuid4()

    # Corrupt PDF
    with pytest.raises(PermanentPreprocessingError):
        preprocess_pdf_bytes(
            b"%PDF-1.4\ncorrupt",
            document_id=doc_id,
            settings=PreprocessingSettings(),
            ocr_engine=ocr,
        )

    # Corrupt image
    with pytest.raises(PermanentPreprocessingError):
        preprocess_image_bytes(
            b"not-an-image",
            document_id=doc_id,
            mime_type="image/png",
            settings=PreprocessingSettings(),
            ocr_engine=ocr,
        )

    # Unsupported MIME type
    with pytest.raises(PermanentPreprocessingError):
        preprocess_document(
            b"data",
            document_id=doc_id,
            mime_type="text/plain",
            settings=PreprocessingSettings(),
            ocr_engine=ocr,
        )

    # Excessive PDF page count
    three_page_pdf = build_minimal_pdf(["Page 1 text", "Page 2 text", "Page 3 text"])
    with pytest.raises(PermanentPreprocessingError, match="page count"):
        preprocess_pdf_bytes(
            three_page_pdf,
            document_id=doc_id,
            settings=PreprocessingSettings(max_pdf_pages=2),
            ocr_engine=ocr,
        )

    # Oversized image dimensions
    img = Image.new("RGB", (50, 50), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    with pytest.raises(PermanentPreprocessingError, match="limits"):
        preprocess_image_bytes(
            buf.getvalue(),
            document_id=doc_id,
            mime_type="image/png",
            settings=PreprocessingSettings(max_image_dimension=40),
            ocr_engine=ocr,
        )


def test_parse_tesseract_tsv_and_engine_error_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t10\t20\t40\t10\t92.5\tInvoice\n"
        "5\t1\t1\t1\t2\t1\t10\t40\t30\t10\t-1\t\n"
    )
    words = parse_tesseract_tsv(tsv, image_width=100, image_height=100)
    assert len(words) == 1
    assert words[0].text == "Invoice"
    assert words[0].confidence == pytest.approx(0.925)
    assert words[0].bbox == BoundingBox(x0=0.1, y0=0.2, x1=0.5, y1=0.3)

    with pytest.raises(OcrExecutionError):
        parse_tesseract_tsv("bad\theader\n1\t2\n", image_width=100, image_height=100)

    # Missing executable
    monkeypatch.setattr("app.preprocessing.ocr.shutil.which", lambda _cmd: None)
    engine = TesseractOcrEngine()
    with pytest.raises(OcrEngineUnavailableError):
        engine.recognize(Image.new("L", (10, 10)), timeout_seconds=5.0)

    # Timeout
    monkeypatch.setattr("app.preprocessing.ocr.shutil.which", lambda _cmd: "tesseract")

    def _timeout(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd="tesseract", timeout=1.0)

    monkeypatch.setattr("app.preprocessing.ocr.subprocess.run", _timeout)
    with pytest.raises(OcrExecutionError, match="timed out"):
        engine.recognize(Image.new("L", (10, 10)), timeout_seconds=1.0)
