"""GST state codes (first two digits of a GSTIN) and lookup from a spoken/written state name.

Used for place of supply (gst-rules skill, rule 1): works on immovable property are taxed where the
site is, so a site in another state means IGST. The LLM only reports the state *name*; the code is
looked up here, deterministically.
"""

import re

from rapidfuzz import fuzz, process

STATES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
}

_ALIASES: dict[str, str] = {
    "j&k": "01", "jk": "01", "kashmir": "01", "hp": "02", "himachal": "02", "uk": "05", "uttaranchal": "05",
    "new delhi": "07", "dl": "07", "up": "09", "mp": "23", "orissa": "21", "cg": "22", "gj": "24",
    "daman": "26", "diu": "26", "silvassa": "26", "dadra": "26", "mh": "27", "maharashtr": "27", "ka": "29",
    "karnatak": "29", "kl": "32", "tn": "33", "pondicherry": "34", "pondy": "34", "andaman": "35",
    "ts": "36", "tg": "36", "ap": "37", "wb": "19", "bengal": "19", "rj": "08", "pb": "03",
}

_CHOICES = {name.lower(): code for code, name in STATES.items()} | _ALIASES


def state_code(name: str | None) -> str | None:
    """'Goa' -> '30', 'karnatak' -> '29', '27' -> '27'. None when unknown (caller asks a question)."""
    if not name:
        return None
    key = re.sub(r"[^a-z&\s]", "", name.lower()).strip()
    digits = re.sub(r"\D", "", name)
    if digits and digits.zfill(2) in STATES and not key:
        return digits.zfill(2)
    if not key:
        return None
    if key in _CHOICES:
        return _CHOICES[key]
    if len(key) < 4:  # short tokens only match exactly; fuzzy on 'ka'/'up' is guesswork
        return None
    hit = process.extractOne(key, list(_CHOICES), scorer=fuzz.ratio, score_cutoff=85)
    return _CHOICES[hit[0]] if hit else None


def state_name(code: str | None) -> str:
    return STATES.get(code or "", "")
