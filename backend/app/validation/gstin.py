from __future__ import annotations

import re
from dataclasses import dataclass

_GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_STRUCTURE_RE = re.compile(
    r"^(?P<state>[0-9]{2})(?P<pan>[A-Z]{5}[0-9]{4}[A-Z])"
    r"(?P<entity>[1-9A-Z])(?P<z>Z)(?P<checksum>[0-9A-Z])$"
)
_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


@dataclass(frozen=True)
class GstinValidationResult:
    """Result of deterministic GSTIN structural and Mod-36 checksum checks."""

    normalized: str
    format_valid: bool
    checksum_valid: bool | None
    format_error: str | None = None
    expected_checksum: str | None = None


def _is_valid_state_code(state_str: str) -> bool:
    code = int(state_str)
    return (1 <= code <= 38) or code in {97, 99}


def compute_gstin_checksum(prefix_14: str) -> str:
    """Compute the 15th Mod-36 GSTIN check character from the first 14 characters."""
    if len(prefix_14) != 14:
        raise ValueError("GSTIN prefix must be exactly 14 characters.")
    total = 0
    for idx, ch in enumerate(prefix_14):
        cp_idx = _GSTIN_ALPHABET.index(ch)
        factor = 1 if idx % 2 == 0 else 2
        product = cp_idx * factor
        code_point = (product // 36) + (product % 36)
        total += code_point
    check_idx = (36 - (total % 36)) % 36
    return _GSTIN_ALPHABET[check_idx]


def validate_gstin(raw_gstin: str) -> GstinValidationResult:
    """Validate Indian GSTIN structure and Mod-36 checksum without external lookup."""
    candidate = raw_gstin.strip().upper()
    if len(candidate) != 15:
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error=f"GSTIN must be 15 characters (got {len(candidate)}).",
        )
    if not candidate.isalnum() or not candidate.isascii():
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error="GSTIN must contain only ASCII alphanumeric characters.",
        )

    state_part = candidate[:2]
    if not state_part.isdigit() or not _is_valid_state_code(state_part):
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error=f"Invalid GSTIN state code {state_part!r}.",
        )

    pan_part = candidate[2:12]
    if not _PAN_RE.match(pan_part):
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error="Invalid PAN structure in GSTIN positions 3-12.",
        )

    if candidate[12] == "0":
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error="Invalid entity number '0' in GSTIN position 13.",
        )

    if candidate[13] != "Z":
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error=f"Expected 'Z' in GSTIN position 14, got {candidate[13]!r}.",
        )

    match = _GSTIN_STRUCTURE_RE.match(candidate)
    if match is None:
        return GstinValidationResult(
            normalized=candidate,
            format_valid=False,
            checksum_valid=None,
            format_error="Invalid GSTIN character structure.",
        )

    expected_check = compute_gstin_checksum(candidate[:14])
    actual_check = candidate[14]
    return GstinValidationResult(
        normalized=candidate,
        format_valid=True,
        checksum_valid=(actual_check == expected_check),
        expected_checksum=expected_check,
    )
