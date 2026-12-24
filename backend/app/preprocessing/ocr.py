from __future__ import annotations

import csv
import io
import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from app.preprocessing.schemas import (
    BoundingBox,
    OcrEngineUnavailableError,
    OcrExecutionError,
)

_MAX_TSV_BYTES = 10_000_000
_REQUIRED_TSV_COLUMNS = {
    "level",
    "block_num",
    "par_num",
    "line_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
}


@dataclass(frozen=True)
class OcrWord:
    """Single word recognized by an OCR engine with normalized box and confidence."""

    text: str
    bbox: BoundingBox
    confidence: float | None
    line_key: tuple[int, int, int]


class OcrEngine(Protocol):
    """Local OCR engine interface."""

    def recognize(self, image: Image.Image, *, timeout_seconds: float) -> list[OcrWord]:
        """Run OCR on a preprocessed PIL image and return normalized OcrWords."""


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def parse_tesseract_tsv(
    tsv_text: str,
    *,
    image_width: int,
    image_height: int,
) -> list[OcrWord]:
    """Parse Tesseract TSV output into normalized OcrWord entries."""
    if image_width <= 0 or image_height <= 0:
        raise ValueError("image_width and image_height must be positive.")
    if not tsv_text.strip():
        raise OcrExecutionError("Tesseract returned empty TSV output.")

    reader = csv.DictReader(io.StringIO(tsv_text), delimiter="\t", quoting=csv.QUOTE_NONE)
    if reader.fieldnames is None or not _REQUIRED_TSV_COLUMNS.issubset(set(reader.fieldnames)):
        raise OcrExecutionError("Malformed Tesseract TSV header.")

    words: list[OcrWord] = []
    for row in reader:
        try:
            level = int(row["level"])
            if level != 5:
                continue
            word_text = (row["text"] or "").strip()
            if not word_text:
                continue

            block_num = int(row["block_num"])
            par_num = int(row["par_num"])
            line_num = int(row["line_num"])
            left = float(row["left"])
            top = float(row["top"])
            width = float(row["width"])
            height = float(row["height"])
            raw_conf = float(row["conf"])
        except (TypeError, ValueError) as exc:
            raise OcrExecutionError("Malformed numeric field in Tesseract TSV.") from exc

        if width < 0 or height < 0:
            raise OcrExecutionError("Negative bounding box dimensions in Tesseract TSV.")

        x0 = _clamp01(left / image_width)
        y0 = _clamp01(top / image_height)
        x1 = _clamp01((left + width) / image_width)
        y1 = _clamp01((top + height) / image_height)
        if x0 > x1 or y0 > y1:
            raise OcrExecutionError("Inverted bounding box in Tesseract TSV.")

        confidence: float | None = None
        if raw_conf >= 0.0:
            confidence = _clamp01(raw_conf / 100.0)

        words.append(
            OcrWord(
                text=word_text,
                bbox=BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1),
                confidence=confidence,
                line_key=(block_num, par_num, line_num),
            )
        )
    return words


class TesseractOcrEngine:
    """Local Tesseract CLI OCR engine executed with strict timeout and no shell."""

    def __init__(self, *, tesseract_cmd: str = "tesseract", lang: str = "eng") -> None:
        self._tesseract_cmd = tesseract_cmd
        self._lang = lang

    def _resolve_executable(self) -> str:
        resolved = shutil.which(self._tesseract_cmd)
        if resolved is None:
            raise OcrEngineUnavailableError(
                "Tesseract OCR executable is not installed or not found in PATH."
            )
        return resolved

    def recognize(self, image: Image.Image, *, timeout_seconds: float) -> list[OcrWord]:
        exe = self._resolve_executable()
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        try:
            proc = subprocess.run(
                [exe, "stdin", "stdout", "-l", self._lang, "--psm", "6", "tsv"],
                input=png_bytes,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OcrExecutionError("Tesseract OCR execution timed out.") from exc
        except OSError as exc:
            raise OcrEngineUnavailableError("Failed to launch Tesseract OCR process.") from exc

        if proc.returncode != 0:
            raise OcrExecutionError(f"Tesseract OCR exited with code {proc.returncode}.")
        if len(proc.stdout) > _MAX_TSV_BYTES:
            raise OcrExecutionError("Tesseract OCR output exceeded maximum allowed size.")

        tsv_text = proc.stdout.decode("utf-8", errors="replace")
        return parse_tesseract_tsv(
            tsv_text,
            image_width=image.width,
            image_height=image.height,
        )
