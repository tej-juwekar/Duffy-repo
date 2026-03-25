"""
location_extractor.py — Extract structured location fields from planning description text.

Galway City Council descriptions consistently end with the address.
Patterns found in real data:
  "...construction of extension at 19 Monivea Road Mervue Galway"
  "...at Ballymoneen Road Ballyburke Galway"
  "...60 Salthill Road Lower Galway City H91 TRC0"
  "...Unit 1 Caireal Mor Bothair na Choiste Castlegar, Galway H91XH70"
  "...3 Bóthar Cholmáin Shantalla Galway H91 N90E"
"""

import re
from typing import Optional

# Known Galway City neighbourhoods / townlands / areas (in order of specificity)
GALWAY_AREAS = [
    # Salthill
    "salthill", "knocknacarra",
    # City centre
    "eyre square", "shop street", "quay street", "mainguard street",
    "dominick street", "abbeygate", "high street",
    # Northside
    "bohermore", "shantalla", "woodquay", "mervue", "doughiska",
    "ballybane", "ballymoneen", "castlegar", "tuam road", "headford road",
    # Westside
    "westside", "rahoon", "corrib", "moycullen road", "barna road",
    "upper salthill", "lower salthill",
    # Southside
    "renmore", "merlin park", "ballybrit", "briarhill", "parkmore",
    "coolough", "coolagh",
    # Suburbs / estates
    "newcastle", "dangan", "upper newcastle", "lower newcastle",
    "bushypark", "menlo", "terryland",
    "wellpark", "bóthar na choiste", "bothar na coiste", "kingston",
    "clybaun", "knocknacarra", "barna",
    # Industrial / business
    "tuam road industrial", "briarhill business park",
    "galway technology park", "parkmore industrial",
    # Generic galway references
    "galway city", "galway", "co. galway",
]

# Irish Eircode pattern  H91 XXXX or H91XXXX
_EIRCODE_RE = re.compile(r"\bH\d{2}\s*[A-Z0-9]{4}\b", re.IGNORECASE)

# House/unit number at start of address fragment: "19 Monivea Road", "Unit 3 ..."
_HOUSE_NUM_RE = re.compile(r"\b(\d+[A-Za-z]?)\s+([A-Z][a-z])", re.UNICODE)

# "at <address>" or "of <address>" introductory prepositions before address
_AT_RE = re.compile(
    r"\b(?:at|on lands at|located at|situate at|situate[d]? at|at lands at)\s+",
    re.IGNORECASE,
)


def extract_location(description: str) -> dict:
    """
    Parse a planning description and return structured location fields:
        {
          "area":     "Bohermore"          (neighbourhood/district, best guess),
          "address":  "14 St Bridgets Place, Bohermore, Galway",
          "eircode":  "H91 XH70"           (if present, else ""),
        }
    """
    if not description:
        return {"area": "", "address": "", "eircode": ""}

    eircode = _extract_eircode(description)
    address = _extract_address(description)
    area    = _extract_area(description)

    return {
        "area":    area,
        "address": address,
        "eircode": eircode,
    }


# ── Internal ───────────────────────────────────────────────────────────────────

def _extract_eircode(text: str) -> str:
    m = _EIRCODE_RE.search(text)
    if m:
        raw = m.group(0).upper().replace(" ", "")
        return raw[:3] + " " + raw[3:]   # normalise to "H91 XXXX"
    return ""


def _extract_area(text: str) -> str:
    """Return the most specific Galway area found in the description."""
    text_lower = text.lower()
    for area in GALWAY_AREAS:
        if area in text_lower:
            # Return the area in title case
            # Find exact casing from original text where possible
            idx = text_lower.find(area)
            return text[idx: idx + len(area)].title()
    return "Galway"   # fallback


def _extract_address(text: str) -> str:
    """
    Extract the address portion from a planning description.

    Strategy:
    1. If description has "at <address>" near the end, take from that point.
    2. Otherwise take the last sentence/clause (after the last full stop or comma cluster).
    3. Strip development-description language, keep location language.
    """
    # Try: find last "at <address>" occurrence
    matches = list(_AT_RE.finditer(text))
    if matches:
        last_match = matches[-1]
        candidate = text[last_match.end():].strip()
        # Take up to first full stop or newline
        candidate = re.split(r"[\n\r]", candidate)[0].strip()
        candidate = re.sub(r"\s+", " ", candidate)
        if 5 < len(candidate) < 200:
            return candidate

    # Fallback: take everything after the last full stop that looks like an address
    parts = re.split(r"\.\s+", text)
    for part in reversed(parts):
        part = part.strip()
        if _looks_like_address(part):
            return re.sub(r"\s+", " ", part)[:200]

    # Last resort: take the last 120 chars
    return text.strip()[-120:].strip()


def _looks_like_address(text: str) -> bool:
    """Heuristic: does this text fragment look like an address?"""
    text_lower = text.lower()
    # Contains a known area name
    has_area = any(a in text_lower for a in GALWAY_AREAS)
    # Contains "road", "street", "avenue", "close", "place", etc.
    has_road = bool(re.search(
        r"\b(road|street|avenue|close|place|lane|drive|park|way|crescent|court|"
        r"rise|grove|view|heights|gardens|estate|terrace|row|square)\b",
        text_lower))
    # Is short enough to be an address (not a full sentence)
    short_enough = len(text) < 180
    # Doesn't start with a verb-like word
    starts_with_verb = bool(re.match(
        r"^(to |for |the |a |an |permission|construction|retention|demolition|"
        r"change|development|proposed|planning)", text_lower))
    return (has_area or has_road) and short_enough and not starts_with_verb
