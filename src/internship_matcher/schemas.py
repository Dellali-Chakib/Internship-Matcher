"""Strict snapshot validation; raw source records are never normalized in place."""

import json
import math
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import UUID

from .errors import InvalidData

VALIDATOR_VERSION = 1
MAX_DATASET_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 100_000
CATEGORY_ALIASES = {
    "Software": "Software Engineering",
    "Product": "Product Management",
    "AI/ML/Data": "Data Science, AI & Machine Learning",
    "Quant": "Quantitative Finance",
    "Hardware": "Hardware Engineering",
}
KNOWN_CATEGORIES = frozenset(CATEGORY_ALIASES.values()) | {"Other"}
REQUIRED = frozenset({
    "source", "company_name", "id", "title", "active", "date_updated",
    "is_visible", "date_posted", "url", "locations", "company_url", "terms",
    "sponsorship",
})


def normalized_category(value: str | None) -> str | None:
    """Return a separate recognized alias, or unknown; no eligibility decision."""
    if value in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[value]
    return value if value in KNOWN_CATEGORIES else None


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidData("duplicate_json_key")
        result[key] = value
    return result


def _constant(_value):
    raise InvalidData("nonfinite_json_number")


def decode_json(data: bytes):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidData("malformed_json") from None


def _url(value: str) -> bool:
    try:
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
            return False
        parsed = urlsplit(value)
        return (parsed.scheme in {"https", "http"} and bool(parsed.hostname)
                and parsed.username is None and parsed.password is None
                and parsed.port != 0 and "\\" not in value)
    except ValueError:
        return False


def validate_dataset(data: bytes, *, now: datetime | None = None,
                     future_skew_seconds: int = 300) -> list[dict]:
    """Fail the entire snapshot on any invalid record; retain unknown fields.

    Posting times may be historical (no age/season/eligibility filtering here).
    Timestamps must be positive Unix-second integers no later than now + skew.
    Category and degrees are optional per upstream required-field declaration.
    """
    if len(data) > MAX_DATASET_BYTES:
        raise InvalidData("dataset_too_large")
    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("validation clock must be timezone aware")
    if type(future_skew_seconds) is not int or future_skew_seconds < 0:
        raise ValueError("invalid future skew")
    ceiling = math.floor(now.timestamp()) + future_skew_seconds
    records = decode_json(data)
    if not isinstance(records, list) or not 0 < len(records) <= MAX_RECORDS:
        raise InvalidData("invalid_root_or_record_count")
    identifiers = set()
    for row in records:
        if not isinstance(row, dict) or not REQUIRED <= row.keys():
            raise InvalidData("missing_required_fields")
        for key in ("source", "company_name", "id", "title", "url",
                    "company_url", "sponsorship"):
            if not isinstance(row[key], str):
                raise InvalidData("invalid_string_field")
        if any(not row[key].strip() for key in ("source", "company_name", "id", "title", "url")):
            raise InvalidData("empty_required_string")
        try:
            identifier = str(UUID(row["id"]))
        except ValueError:
            raise InvalidData("invalid_listing_id") from None
        if identifier in identifiers:
            raise InvalidData("duplicate_listing_id")
        identifiers.add(identifier)
        for key in ("active", "is_visible"):
            if type(row[key]) is not bool:
                raise InvalidData("invalid_status_boolean")
        for key in ("date_posted", "date_updated"):
            if type(row[key]) is not int or not 0 < row[key] <= ceiling:
                raise InvalidData("invalid_timestamp")
        for key in ("locations", "terms", "degrees"):
            if key not in row:  # Only degrees is optional.
                continue
            value = row[key]
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                raise InvalidData("invalid_string_array")
        if not _url(row["url"]):
            raise InvalidData("invalid_application_url")
        if row["company_url"] and not _url(row["company_url"]):
            raise InvalidData("invalid_company_url")
        if "category" in row and (not isinstance(row["category"], str) or not row["category"].strip()):
            raise InvalidData("invalid_category")
    return records
