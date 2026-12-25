"""Conservative public metadata rules for the US software engineering feed."""
import re
from .schemas import normalized_category

STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
NAMES = set("alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|district of columbia|florida|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming".split("|"))
US = {"us","usa","u.s.","u.s.a.","united states","united states of america"}
NEGATIVE = re.compile(r'\b(?:product manage\w*|project manage\w*|program manage\w*|business development|business analy\w*|data analy\w*|data scien\w*|marketing|finance|consult\w*|it support|research scientist)\b', re.I)
DEVELOPMENT = re.compile(r'\b(?:software(?: systems)? (?:develop\w*|engineer\w*|test\w*)|(?:full[ -]?stack|front[ -]?end|back[ -]?end|web|mobile|application|ios|android) (?:develop\w*|engineer\w*)|swe|sde)\b', re.I)

def us_locations(locations):
    locations = locations or []
    # Some sources put the arrangement and country in separate array entries.
    if any(re.fullmatch(r'(?:fully |100% )?remote(?: only)?',item.strip(),re.I) for item in locations):
        if not any(re.search(r'\b(?:hybrid|on[- ]?site)\b',item,re.I) for item in locations):
            return []
    selected = []
    for location in locations:
        if re.search(r'\b(?:remote|worldwide|global)\b', location, re.I):
            continue
        cleaned=re.sub(r'\s*\((?:hybrid|on[- ]?site)\)\s*$','',location,flags=re.I)
        parts = [part.strip() for part in cleaned.split(',')]
        tail = parts[-1]
        if any(part.lower() in {'canada','australia','uk','united kingdom','ontario','british columbia'} for part in parts[:-1]):
            continue
        if len(parts)==2 and (parts[0].casefold(),tail.upper()) in {
                ('perth','WA'),('toronto','CA'),('montreal','CA'),('ottawa','CA'),
                ('calgary','CA'),('vancouver','CA'),('sydney','CA')}:
            continue
        if tail.lower() in US or (tail.lower() in NAMES and tail.lower()!='georgia') or (len(parts)==2 and tail in STATES and parts[0]):
            selected.append(location)
    return selected

def role_route(category, title, locations):
    """Only explicit development titles can reach the private verification lane."""
    if not us_locations(locations) or re.search(r'\bremote\b', title, re.I):
        return 'exclude'
    # A specialization after a dash describes the software team rather than the job family.
    primary = re.split(r'\s+[–—-]\s+', title, maxsplit=1)[0]
    if re.search(r'\bresearch (?:intern|resident|scientist|fellow)\b',primary,re.I) and not DEVELOPMENT.search(primary):
        return 'exclude'
    if NEGATIVE.search(primary) or re.search(r'\b(?:product|project|program) manager\b',title,re.I) or not DEVELOPMENT.search(title):
        return 'exclude'
    if normalized_category(category) == 'Software Engineering':
        return 'primary'
    return 'verify_responsibilities'

def in_scope(category, title, locations):
    return role_route(category,title,locations) != 'exclude'
