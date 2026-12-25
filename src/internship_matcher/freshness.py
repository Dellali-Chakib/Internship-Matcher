"""Pure public-metadata filtering, never private qualification matching."""

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from .schemas import normalized_category

MAX_JOB_AGE_HOURS = 24
ROLE_PATTERN = (
    r"\b(?:software|developer|development|programmer|frontend|backend|fullstack|"
    r"devops|firmware|swe|sde|qa|api|ai|ml)\b|"
    r"\b(?:front[ -]?end|back[ -]?end|full[ -]?stack|machine learning|"
    r"artificial intelligence|site reliability|quality assurance)\b|"
    r"\b(?:application|mobile|data|cloud|platform|infrastructure|automation|"
    r"test|testing)\s+(?:engineering|engineer|development|developer)\b"
)
IRRELEVANT_PATTERN = (
    r"\b(?:accounting|accountant|recruiter|recruiting|human resources|"
    r"nursing|nurse|retail|waiter|waitress|marketing|sales representative)\b"
)
SOFTWARE_CATEGORIES = frozenset({"Software Engineering", "Data Science, AI & Machine Learning"})
SEASON = re.compile(r"(?:summer|spring|winter|fall|autumn)\s+\d{4}\Z")


@dataclass(frozen=True)
class FilterPolicy:
    max_age_hours: float = MAX_JOB_AGE_HOURS
    unknown_terms: str = "review"  # review or exclude; never silently confirmed.
    ambiguous_roles: str = "review"  # review, include, exclude.
    extra_role_terms: tuple[str, ...] = ()  # Literal phrases, not untrusted regex.

    us_software_only: bool = False

    def __post_init__(self):
        if (isinstance(self.max_age_hours, bool) or not isinstance(self.max_age_hours, (int, float))
                or not math.isfinite(self.max_age_hours) or not 0 < self.max_age_hours <= 8760
                or self.unknown_terms not in {"review", "exclude"}
                or self.ambiguous_roles not in {"review", "include", "exclude"}
                or not isinstance(self.extra_role_terms, tuple)
                or len(self.extra_role_terms) > 100
                or any(not isinstance(x, str) or not x.strip() or len(x) > 100 for x in self.extra_role_terms)):
            raise ValueError("invalid_public_filter_policy")


def utc_clock(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("clock_requires_timezone")
    return now.astimezone(UTC)


def term_status(terms) -> str:
    values = {" ".join(value.casefold().split()) for value in (terms or [])}
    if "summer 2027" in values:
        return "summer_2027"
    if values and all(SEASON.fullmatch(value) for value in values):
        return "incompatible"
    return "unknown"


class PreliminaryFilter:
    def __init__(self, policy: FilterPolicy):
        self.policy = policy
        self.relevant = re.compile(ROLE_PATTERN, re.I)
        self.irrelevant = re.compile(IRRELEVANT_PATTERN, re.I)
        self.extra = [re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
                      for term in policy.extra_role_terms]

    def role(self, row: dict) -> tuple[str, str]:
        title, category = row["title"], normalized_category(row.get("category"))
        positive = bool(self.relevant.search(title) or any(p.search(title) for p in self.extra))
        negative = bool(self.irrelevant.search(title))
        if positive and not negative:
            return "relevant", "role_title_evidence"
        if negative and (positive or category in SOFTWARE_CATEGORIES):
            return "ambiguous", "role_evidence_conflict"
        if negative:
            return "irrelevant", "role_clearly_irrelevant"
        if category in SOFTWARE_CATEGORIES:
            return "relevant", "role_category_evidence"
        return "ambiguous", "role_ambiguous"

    def evaluate(self, row: dict, now: datetime, *, original_posted_at: int | None = None) -> dict:
        """Input is schema-validated. Missing core metadata at ingestion still fails closed."""
        now = utc_clock(now)
        posted = row["date_posted"] if original_posted_at is None else original_posted_at
        age = now.timestamp() - posted
        exclusions, uncertainties = [], []
        if row["active"] is not True:
            exclusions.append("closed")
        if row["is_visible"] is not True:
            exclusions.append("hidden")
        if age < 0:
            exclusions.append("future_posting")
        elif age >= self.policy.max_age_hours * 3600:
            exclusions.append("expired")
        season = term_status(row.get("terms"))
        if season == "incompatible":
            exclusions.append("incompatible_terms")
        elif season == "unknown":
            uncertainties.append("terms_unknown")
            if self.policy.unknown_terms == "exclude":
                exclusions.append("unknown_terms_policy")
        if self.policy.us_software_only:
            from .software_scope import in_scope
            if not in_scope(row.get('category'),row['title'],row.get('locations')):
                exclusions.append('outside_software_us_scope')
        role, role_reason = self.role(row)
        if role == "irrelevant":
            exclusions.append("role_clearly_irrelevant")
        elif role == "ambiguous":
            uncertainties.append(role_reason)
            if self.policy.ambiguous_roles == "exclude":
                exclusions.append("ambiguous_role_policy")
        if normalized_category(row.get("category")) is None:
            uncertainties.append("category_unknown")
        sponsorship = row.get("sponsorship", "").strip()
        if sponsorship not in {"Offers Sponsorship", "Does Not Offer Sponsorship", "U.S. Citizenship is Required"}:
            uncertainties.append("sponsorship_unknown")
        elif sponsorship != "Offers Sponsorship":
            uncertainties.append("authorization_requires_private_check")
        degrees = row.get("degrees") or []
        if not degrees:
            uncertainties.append("degrees_unknown")
        elif any(x.casefold() in {"master's", "phd", "mba", "jd", "md", "do", "dds", "dvm", "pharmd"}
                 for x in degrees):
            uncertainties.append("advanced_degree_requirement_ambiguous")
        else:
            uncertainties.append("degree_eligibility_requires_private_check")
        if not row.get("locations") or all(not x.strip() for x in row["locations"]):
            uncertainties.append("locations_unknown")
        review = season == "unknown" or (role == "ambiguous" and self.policy.ambiguous_roles != "include")
        classification = "excluded" if exclusions else "review" if review else "preliminary"
        return {
            "id": row["id"], "company": row["company_name"], "role": row["title"],
            "locations": row.get("locations", []), "application_url": row["url"],
            "source_posted_at": row["date_posted"], "original_posted_at": posted,
            "age_seconds": age, "normalized_category": normalized_category(row.get("category")),
            "term_status": season, "role_classification": role,
            "classification": classification, "actionable": classification == "preliminary",
            "reason_codes": sorted(set(exclusions + uncertainties + [role_reason])),
            "exclusion_reasons": sorted(set(exclusions)),
            "uncertainty_reasons": sorted(set(uncertainties)),
        }
