from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Literal

from app.extraction.schemas import ExtractedInvoiceProposal
from app.grounding.schemas import (
    DocumentGroundingResultData,
    FieldGroundingResult,
    GroundingCandidate,
    GroundingSummary,
)
from app.preprocessing.schemas import PreprocessedDocument, PreprocessedWord

_FUZZY_MIN_LENGTH = 6
_FUZZY_THRESHOLD = 0.88
_MAX_CANDIDATES = 10

_OUTER_PUNCT_RE = re.compile(r"^[\s.,:;()\[\]{}'\"`]+|[\s.,:;()\[\]{}'\"`]+$")
_WHITESPACE_RE = re.compile(r"\s+")
_CURRENCY_STRIP_RE = re.compile(
    r"(?:INR|RS\.?|₹|USD|EUR|GBP|/-|%)",
    re.IGNORECASE,
)
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%Y/%m/%d",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%B-%Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
)

FieldKind = Literal["identifier", "date", "decimal", "text", "short_text"]


def _is_valid_word(word: PreprocessedWord) -> bool:
    if not word.text.strip():
        return False
    b = word.bbox
    coords = (b.x0, b.y0, b.x1, b.y1)
    if any(not math.isfinite(c) for c in coords):
        return False
    if b.x0 < 0.0 or b.y0 < 0.0 or b.x1 > 1.0 or b.y1 > 1.0:
        return False
    return b.x0 <= b.x1 and b.y0 <= b.y1


def _normalize_text(value: str, *, case_sensitive: bool = False) -> str:
    nfkc = unicodedata.normalize("NFKC", value)
    collapsed = _WHITESPACE_RE.sub(" ", nfkc).strip()
    stripped = _OUTER_PUNCT_RE.sub("", collapsed).strip()
    return stripped if case_sensitive else stripped.casefold()


def _normalize_identifier(value: str) -> str:
    nfkc = unicodedata.normalize("NFKC", value)
    return _WHITESPACE_RE.sub("", nfkc).strip().upper()


def _parse_decimal_candidate(text: str) -> Decimal | None:
    nfkc = unicodedata.normalize("NFKC", text)
    cleaned = _CURRENCY_STRIP_RE.sub("", nfkc)
    cleaned = cleaned.replace(",", "")
    cleaned = _OUTER_PUNCT_RE.sub("", cleaned).strip()
    if not cleaned:
        return None
    if any(ch.isalpha() for ch in cleaned):
        return None
    try:
        parsed = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _parse_date_candidate(text: str) -> date | None:
    nfkc = unicodedata.normalize("NFKC", text)
    cleaned = _WHITESPACE_RE.sub(" ", nfkc)
    cleaned = _OUTER_PUNCT_RE.sub("", cleaned).strip()
    if not cleaned or len(cleaned) > 32:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _span_confidence(words: list[PreprocessedWord]) -> float | None:
    confs = [w.confidence for w in words if w.confidence is not None]
    if not confs:
        return None
    return min(confs)


def _match_identifier_on_page(
    target: str,
    page_index: int,
    words: list[PreprocessedWord],
) -> list[tuple[int, int, GroundingCandidate]]:
    target_trimmed = unicodedata.normalize("NFKC", target).strip()
    target_norm = _normalize_identifier(target)
    if not target_norm:
        return []

    matches: list[tuple[int, int, GroundingCandidate]] = []
    n = len(words)
    for i in range(n):
        joined_exact = ""
        joined_norm = ""
        for j in range(i, min(n, i + 4)):
            w_text = unicodedata.normalize("NFKC", words[j].text).strip()
            joined_exact = f"{joined_exact} {w_text}".strip() if j > i else w_text
            joined_norm = f"{joined_norm}{_normalize_identifier(w_text)}"

            if len(joined_norm) > len(target_norm) + 4:
                break

            span_words = words[i : j + 1]
            bboxes = [w.bbox for w in span_words]
            if joined_exact == target_trimmed:
                matches.append(
                    (
                        i,
                        j,
                        GroundingCandidate(
                            matched_text=" ".join(w.text for w in span_words),
                            page_index=page_index,
                            bboxes=bboxes,
                            ocr_confidence=_span_confidence(span_words),
                            match_method="exact",
                            similarity=1.0,
                        ),
                    )
                )
                break
            if joined_norm == target_norm:
                matches.append(
                    (
                        i,
                        j,
                        GroundingCandidate(
                            matched_text=" ".join(w.text for w in span_words),
                            page_index=page_index,
                            bboxes=bboxes,
                            ocr_confidence=_span_confidence(span_words),
                            match_method="normalized",
                            similarity=1.0,
                        ),
                    )
                )
                break
    return matches


def _match_date_on_page(
    target_date: date,
    page_index: int,
    words: list[PreprocessedWord],
) -> list[tuple[int, int, GroundingCandidate]]:
    iso_target = target_date.isoformat()
    matches: list[tuple[int, int, GroundingCandidate]] = []
    n = len(words)
    for i in range(n):
        for span_len in (1, 2, 3):
            j = i + span_len - 1
            if j >= n:
                break
            span_words = words[i : j + 1]
            raw_span = " ".join(w.text for w in span_words)
            if span_len == 1 and raw_span.strip() == iso_target:
                matches.append(
                    (
                        i,
                        j,
                        GroundingCandidate(
                            matched_text=raw_span,
                            page_index=page_index,
                            bboxes=[w.bbox for w in span_words],
                            ocr_confidence=_span_confidence(span_words),
                            match_method="exact",
                            similarity=1.0,
                        ),
                    )
                )
                break
            parsed = _parse_date_candidate(raw_span)
            if parsed == target_date:
                matches.append(
                    (
                        i,
                        j,
                        GroundingCandidate(
                            matched_text=raw_span,
                            page_index=page_index,
                            bboxes=[w.bbox for w in span_words],
                            ocr_confidence=_span_confidence(span_words),
                            match_method="normalized",
                            similarity=1.0,
                        ),
                    )
                )
                break
    return matches


def _match_decimal_on_page(
    target_dec: Decimal,
    raw_target: str,
    page_index: int,
    words: list[PreprocessedWord],
) -> list[tuple[int, int, GroundingCandidate]]:
    matches: list[tuple[int, int, GroundingCandidate]] = []
    for i, word in enumerate(words):
        stripped = word.text.strip()
        if stripped == raw_target:
            matches.append(
                (
                    i,
                    i,
                    GroundingCandidate(
                        matched_text=word.text,
                        page_index=page_index,
                        bboxes=[word.bbox],
                        ocr_confidence=word.confidence,
                        match_method="exact",
                        similarity=1.0,
                    ),
                )
            )
            continue
        parsed = _parse_decimal_candidate(stripped)
        if parsed is not None and parsed == target_dec:
            matches.append(
                (
                    i,
                    i,
                    GroundingCandidate(
                        matched_text=word.text,
                        page_index=page_index,
                        bboxes=[word.bbox],
                        ocr_confidence=word.confidence,
                        match_method="normalized",
                        similarity=1.0,
                    ),
                )
            )
    return matches


def _match_text_on_page(
    target: str,
    page_index: int,
    words: list[PreprocessedWord],
    *,
    allow_fuzzy: bool,
) -> list[tuple[int, int, GroundingCandidate]]:
    target_exact = _WHITESPACE_RE.sub(" ", target).strip()
    target_norm = _normalize_text(target, case_sensitive=False)
    if not target_norm:
        return []

    target_tokens = target_norm.split()
    t_len = len(target_tokens)
    min_span = max(1, t_len - 1) if allow_fuzzy and t_len > 1 else t_len
    max_span = min(len(words), t_len + 1) if allow_fuzzy else t_len

    matches: list[tuple[int, int, GroundingCandidate]] = []
    n = len(words)
    for i in range(n):
        for span_len in range(min_span, max_span + 1):
            j = i + span_len - 1
            if j >= n:
                break
            span_words = words[i : j + 1]
            raw_span = " ".join(w.text for w in span_words)
            norm_span_exact = _WHITESPACE_RE.sub(" ", raw_span).strip()
            bboxes = [w.bbox for w in span_words]

            if span_len == t_len and norm_span_exact == target_exact:
                matches.append(
                    (
                        i,
                        j,
                        GroundingCandidate(
                            matched_text=raw_span,
                            page_index=page_index,
                            bboxes=bboxes,
                            ocr_confidence=_span_confidence(span_words),
                            match_method="exact",
                            similarity=1.0,
                        ),
                    )
                )
                continue

            norm_span = _normalize_text(raw_span, case_sensitive=False)
            if span_len == t_len and norm_span == target_norm:
                matches.append(
                    (
                        i,
                        j,
                        GroundingCandidate(
                            matched_text=raw_span,
                            page_index=page_index,
                            bboxes=bboxes,
                            ocr_confidence=_span_confidence(span_words),
                            match_method="normalized",
                            similarity=1.0,
                        ),
                    )
                )
                continue

            if (
                allow_fuzzy
                and len(target_norm) >= _FUZZY_MIN_LENGTH
                and norm_span
                and norm_span[0] == target_norm[0]
            ):
                ratio = SequenceMatcher(None, target_norm, norm_span).ratio()
                if ratio >= _FUZZY_THRESHOLD:
                    matches.append(
                        (
                            i,
                            j,
                            GroundingCandidate(
                                matched_text=raw_span,
                                page_index=page_index,
                                bboxes=bboxes,
                                ocr_confidence=_span_confidence(span_words),
                                match_method="fuzzy",
                                similarity=round(ratio, 4),
                            ),
                        )
                    )
    return matches


def _dedupe_and_rank_matches(
    raw_matches: list[tuple[int, int, GroundingCandidate]],
) -> list[GroundingCandidate]:
    if not raw_matches:
        return []

    tier_rank = {"exact": 0, "normalized": 1, "fuzzy": 2}
    best_tier = min(tier_rank[m[2].match_method] for m in raw_matches)
    at_best_tier = [m for m in raw_matches if tier_rank[m[2].match_method] == best_tier]

    # Deduplicate overlapping spans on the same page, keeping the highest-similarity span.
    at_best_tier.sort(key=lambda m: (-m[2].similarity, m[2].page_index, m[0], m[1]))
    selected: list[tuple[int, int, GroundingCandidate]] = []
    for start, end, cand in at_best_tier:
        overlaps = any(
            s_cand.page_index == cand.page_index and not (end < s_start or start > s_end)
            for s_start, s_end, s_cand in selected
        )
        if not overlaps:
            selected.append((start, end, cand))

    selected.sort(key=lambda m: (m[2].page_index, m[0], m[1]))
    return [m[2] for m in selected[:_MAX_CANDIDATES]]


def _ground_field(
    field_path: str,
    value: str | Decimal | date | None,
    kind: FieldKind,
    pages_words: list[tuple[int, list[PreprocessedWord]]],
) -> FieldGroundingResult:
    if value is None or (isinstance(value, str) and not value.strip()):
        return FieldGroundingResult(
            field_path=field_path,
            proposed_value=None if value is None else value,
            status="missing",
            match_method="none",
        )

    if isinstance(value, date):
        proposed_str = value.isoformat()
    elif isinstance(value, Decimal):
        proposed_str = str(value)
    else:
        proposed_str = value

    all_matches: list[tuple[int, int, GroundingCandidate]] = []
    for page_index, words in pages_words:
        if kind == "identifier":
            all_matches.extend(_match_identifier_on_page(proposed_str, page_index, words))
        elif kind == "date" and isinstance(value, date):
            all_matches.extend(_match_date_on_page(value, page_index, words))
        elif kind == "decimal" and isinstance(value, Decimal):
            all_matches.extend(_match_decimal_on_page(value, proposed_str, page_index, words))
        elif kind == "text":
            all_matches.extend(
                _match_text_on_page(proposed_str, page_index, words, allow_fuzzy=True)
            )
        elif kind == "short_text":
            all_matches.extend(
                _match_text_on_page(proposed_str, page_index, words, allow_fuzzy=False)
            )

    candidates = _dedupe_and_rank_matches(all_matches)
    if not candidates:
        return FieldGroundingResult(
            field_path=field_path,
            proposed_value=proposed_str,
            status="ungrounded",
            match_method="none",
        )

    if len(candidates) == 1:
        only = candidates[0]
        return FieldGroundingResult(
            field_path=field_path,
            proposed_value=proposed_str,
            status="grounded",
            matched_text=only.matched_text,
            page_index=only.page_index,
            bboxes=only.bboxes,
            ocr_confidence=only.ocr_confidence,
            match_method=only.match_method,
            candidates=candidates,
        )

    return FieldGroundingResult(
        field_path=field_path,
        proposed_value=proposed_str,
        status="ambiguous",
        match_method=candidates[0].match_method,
        ambiguity_reason=f"Matched {len(candidates)} distinct OCR spans.",
        candidates=candidates,
    )


def ground_invoice_proposal(
    proposal: ExtractedInvoiceProposal,
    preprocessed: PreprocessedDocument,
) -> DocumentGroundingResultData:
    """Deterministically ground all ExtractedInvoiceProposal fields against OCR words."""
    pages_words: list[tuple[int, list[PreprocessedWord]]] = [
        (page.page_index, [w for w in page.words if _is_valid_word(w)])
        for page in preprocessed.pages
    ]

    results: list[FieldGroundingResult] = [
        _ground_field("header.supplier_name", proposal.header.supplier_name, "text", pages_words),
        _ground_field(
            "header.supplier_gstin", proposal.header.supplier_gstin, "identifier", pages_words
        ),
        _ground_field("header.buyer_name", proposal.header.buyer_name, "text", pages_words),
        _ground_field("header.buyer_gstin", proposal.header.buyer_gstin, "identifier", pages_words),
        _ground_field(
            "header.invoice_number", proposal.header.invoice_number, "identifier", pages_words
        ),
        _ground_field("header.invoice_date", proposal.header.invoice_date, "date", pages_words),
        _ground_field(
            "header.place_of_supply", proposal.header.place_of_supply, "text", pages_words
        ),
    ]

    for idx, item in enumerate(proposal.line_items):
        prefix = f"line_items[{idx}]"
        results.extend(
            [
                _ground_field(f"{prefix}.description", item.description, "text", pages_words),
                _ground_field(
                    f"{prefix}.hsn_sac_code", item.hsn_sac_code, "identifier", pages_words
                ),
                _ground_field(f"{prefix}.quantity", item.quantity, "decimal", pages_words),
                _ground_field(f"{prefix}.unit", item.unit, "short_text", pages_words),
                _ground_field(f"{prefix}.rate", item.rate, "decimal", pages_words),
                _ground_field(
                    f"{prefix}.taxable_value", item.taxable_value, "decimal", pages_words
                ),
                _ground_field(f"{prefix}.tax_rate", item.tax_rate, "decimal", pages_words),
                _ground_field(f"{prefix}.cgst_amount", item.cgst_amount, "decimal", pages_words),
                _ground_field(f"{prefix}.sgst_amount", item.sgst_amount, "decimal", pages_words),
                _ground_field(f"{prefix}.igst_amount", item.igst_amount, "decimal", pages_words),
                _ground_field(f"{prefix}.cess_amount", item.cess_amount, "decimal", pages_words),
            ]
        )

    results.extend(
        [
            _ground_field(
                "totals.taxable_total", proposal.totals.taxable_total, "decimal", pages_words
            ),
            _ground_field("totals.cgst_total", proposal.totals.cgst_total, "decimal", pages_words),
            _ground_field("totals.sgst_total", proposal.totals.sgst_total, "decimal", pages_words),
            _ground_field("totals.igst_total", proposal.totals.igst_total, "decimal", pages_words),
            _ground_field("totals.cess_total", proposal.totals.cess_total, "decimal", pages_words),
            _ground_field("totals.round_off", proposal.totals.round_off, "decimal", pages_words),
            _ground_field(
                "totals.grand_total", proposal.totals.grand_total, "decimal", pages_words
            ),
            _ground_field("totals.currency", proposal.totals.currency, "short_text", pages_words),
        ]
    )

    summary = GroundingSummary(
        total_fields=len(results),
        grounded_count=sum(1 for r in results if r.status == "grounded"),
        ambiguous_count=sum(1 for r in results if r.status == "ambiguous"),
        ungrounded_count=sum(1 for r in results if r.status == "ungrounded"),
        missing_count=sum(1 for r in results if r.status == "missing"),
    )

    return DocumentGroundingResultData(
        document_id=preprocessed.document_id,
        extraction_schema_version=proposal.schema_version,
        preprocessing_schema_version=preprocessed.schema_version,
        fields=results,
        summary=summary,
    )
