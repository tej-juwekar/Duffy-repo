"""
config.py — Central configuration for the Duffy planning permissions pipeline.
"""

import os
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).parent          # E:\Duffy\solution
# DATA_DIR env var makes this portable for cloud deployment.
# Local (Windows): leave DATA_DIR unset → defaults to E:\Duffy
# Cloud (Hetzner): set DATA_DIR=/home/duffy/data in .env
DUFFY_ROOT = Path(os.getenv("DATA_DIR", str(BASE_DIR.parent)))
STATE_FILE = BASE_DIR / "state" / "processed_weeks.json"
LOG_FILE   = BASE_DIR / "logs"  / "pipeline.log"
TEMPLATE_DIR = BASE_DIR / "templates"
OUTPUT_DIR   = BASE_DIR / "output"

# ── PDF filename patterns (case-insensitive substring matching used in code) ──
# Each key maps to a list of substrings; first match wins.
PDF_PATTERNS = {
    "received":       ["planning applications received", "received  applications",
                       "received applications"],
    "granted":        ["planning applications granted"],
    "refused":        ["planning applications refused"],
    "firvalidated":   ["firvalidated", "fir validated", "first validated"],
    "invalid":        ["invalid applications"],
    "further_recd":   ["further information received"],
    "further_reqd":   ["further information requested"],
    "section5":       ["section 5"],
    "section96":      ["section 96"],
    "finger_post":    ["finger post"],
    "outdoor":        ["outdoor furniture"],
    "scaffolding":    ["scaffolding"],
    "telecomms":      ["telecommunications"],
}

# ── Highlight / flag logic ────────────────────────────────────────────────────
LARGE_DEV_KEYWORDS = [
    "apartments", "dwelling", "units", "residential", "commercial", "hotel",
    "student accommodation", "mixed use", "industrial", "warehouse",
    "data centre", "data center", "retail", "office", "creche", "crèche",
]
# Flag if description contains a number >= this adjacent to a unit keyword
LARGE_DEV_UNIT_THRESHOLD = 5

# Column name normalisation map  (raw header → clean key)
COLUMN_MAP = {
    # Received / Granted / Refused / Invalid columns
    "file number":          "file_number",
    "file no":              "file_number",
    "applicants name":      "applicant",
    "applicant name":       "applicant",
    "applicant's name":     "applicant",
    "app. type":            "app_type",
    "app type":             "app_type",
    "type":                 "app_type",
    "date received":        "date_received",
    "development description and location": "description",
    "development description":              "description",
    "description":          "description",
    "eis recd.":            "eis",
    "eis recd":             "eis",
    "eis":                  "eis",
    "prot. stru":           "protected_structure",
    "prot stru":            "protected_structure",
    "protected structure":  "protected_structure",
    "ipc lic.":             "ipc_licence",
    "ipc lic":              "ipc_licence",
    "waste lic.":           "waste_licence",
    "waste lic":            "waste_licence",
    # Granted-only columns
    "m.o. date":            "mo_date",
    "m.o date":             "mo_date",
    "mo date":              "mo_date",
    "m.o. number":          "mo_number",
    "m.o number":           "mo_number",
    "mo number":            "mo_number",
    # Section 5 / Section 96 columns
    "certificate number":   "cert_number",
    "cert. no.":            "cert_number",
    "decision":             "decision",
    "date of decision":     "decision_date",
}

# Month name → number (for folder-name parsing)
MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
