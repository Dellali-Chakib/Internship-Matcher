"""Conservative source identity and meaningful public input fingerprints."""

import hashlib
import json
import re
from collections import defaultdict
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit
from uuid import UUID

from .schemas import normalized_category

TRACKING_PARAMETERS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "gclid", "fbclid", "msclkid",
})
REQUISITION_PARAMETERS = frozenset({"jobid", "job_id", "gh_jid", "requisitionid", "reqid", "jid"})


def listing_id(value: str) -> str:
    return str(UUID(value))


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def canonical_application_url(value: str) -> str:
    parsed = urlsplit(value)
    host = parsed.hostname.lower()
    if ":" in host:  # Preserve valid IPv6 syntax; no URL is contacted here.
        host = "[" + host + "]"
    port = parsed.port
    if port is not None and (parsed.scheme.lower(), port) not in {("https", 443), ("http", 80)}:
        host += ":" + str(port)
    pairs = []
    for raw_pair in parsed.query.split("&") if parsed.query else []:
        key, _, item = raw_pair.partition("=")
        key, item = unquote_plus(key), unquote_plus(item)
        if key.casefold() in TRACKING_PARAMETERS:
            continue
        # 'ref' is not generically a tracking key: strip only known source values.
        if key.casefold() == "ref" and item.casefold() in {"simplify", "ghlist"}:
            continue
        pairs.append(raw_pair)
    # Retain query order, duplicate keys, path case, trailing slash and fragment/job route.
    return urlunsplit((parsed.scheme.lower(), host, parsed.path, "&".join(pairs), parsed.fragment))


def strong_url_identity(value: str) -> bool:
    parsed = urlsplit(value)
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if any(key.casefold() in REQUISITION_PARAMETERS and item for key, item in pairs):
        return True
    # Require a numeric requisition-like leaf and a non-root path. Generic careers
    # landing pages/slugs/SPA fragments alone do not establish sufficient identity.
    leaf = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    if re.fullmatch(r"\d{3,}", leaf):
        return True
    try:
        UUID(leaf)
        return True
    except ValueError:
        return bool(re.search(r"(?:^|[_-])(?:R|REQ|JR)[_-]?\d{3,}(?:$|[_-])", leaf, re.I))


def content_fingerprint(row: dict) -> str:
    category = normalized_category(row.get("category")) or row.get("category")
    value = {
        "company": row["company_name"], "title": row["title"],
        "application_url": canonical_application_url(row["url"]),
        "active": row["active"], "visible": row["is_visible"],
        "posted": row["date_posted"], "category": category,
        "terms": sorted(set(" ".join(x.casefold().split()) for x in row.get("terms", []))),
        "locations": sorted(set(row.get("locations", []))),
        "degrees": sorted(set(row.get("degrees", []))), "sponsorship": row.get("sponsorship"),
    }
    # date_updated, source, company_url and unknown fields do not request new work.
    return digest(value)


def _context(row):
    normalized = lambda text: " ".join(text.casefold().split())
    locations = tuple(sorted(set(normalized(x) for x in row["locations"] if x.strip())))
    return (normalized(row["company"]), normalized(row["role"]), locations, row["term_status"])


def deduplicate(evaluations: list[dict], *, prior_pending: set[str] = frozenset()) -> list[dict]:
    """Annotate potential matches. Suppress only strong URL + identical context.

    Returns one group object per URL group (not O(n²) peer lists per row).
    Distinct locations/requisitions/roles never silently merge.
    """
    urls = defaultdict(list)
    for row in evaluations:
        urls[canonical_application_url(row["application_url"])].append(row)
    results = []
    for url, members in urls.items():
        if len(members) < 2:
            continue
        group_id = digest(url)
        contexts = defaultdict(list)
        for row in members:
            row["duplicate_group"] = group_id
            row["reason_codes"].append("potential_duplicate")
            row["uncertainty_reasons"].append("potential_duplicate")
            if row["classification"] != "excluded":
                contexts[_context(row)].append(row)
        aliases = {}
        if strong_url_identity(url):
            for context, peers in contexts.items():
                if len(peers) < 2 or not context[2]:  # Missing locations => uncertain identity.
                    continue
                representative = min(peers, key=lambda r: (r["id"] not in prior_pending, r["id"]))
                for row in peers:
                    if row is representative:
                        continue
                    row["duplicate_of"] = representative["id"]
                    row["actionable"] = False
                    row["reason_codes"].append("duplicate_alias")
                    aliases[row["id"]] = representative["id"]
        results.append({"group_id": group_id, "ids": sorted(row["id"] for row in members),
                        "aliases": aliases, "strong_url_identity": strong_url_identity(url)})
    return sorted(results, key=lambda group: group["group_id"])
