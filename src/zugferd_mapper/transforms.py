from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

# Comprehensive German & English legacy unit labels -> UN/ECE Rec 20 & Rec 21 codes
BUILTIN_UNIT_MAP: dict[str, str] = {
    # Pieces / Units
    "stk": "H87",
    "stk.": "H87",
    "stück": "H87",
    "stueck": "H87",
    "st": "H87",
    "st.": "H87",
    "pc": "H87",
    "pcs": "H87",
    "pcs.": "H87",
    "piece": "H87",
    "pieces": "H87",
    "ea": "C62",
    "each": "C62",
    "unit": "C62",
    "units": "C62",
    "einheit": "C62",
    "eh": "C62",
    "c62": "C62",
    "h87": "H87",
    # Lump sum / flat rate
    "psch": "LS",
    "psch.": "LS",
    "pauschal": "LS",
    "pauschale": "LS",
    "lump sum": "LS",
    "ls": "LS",
    # Time
    "std": "HUR",
    "std.": "HUR",
    "stunde": "HUR",
    "stunden": "HUR",
    "h": "HUR",
    "hr": "HUR",
    "hrs": "HUR",
    "hour": "HUR",
    "hours": "HUR",
    "hur": "HUR",
    "min": "MIN",
    "minute": "MIN",
    "minuten": "MIN",
    "tag": "DAY",
    "tage": "DAY",
    "day": "DAY",
    "days": "DAY",
    "mon": "MON",
    "monat": "MON",
    "monate": "MON",
    "month": "MON",
    # Weight / Mass
    "kg": "KGM",
    "kilogramm": "KGM",
    "kgm": "KGM",
    "g": "GRM",
    "gr": "GRM",
    "gramm": "GRM",
    "grm": "GRM",
    "t": "TNE",
    "to": "TNE",
    "tonne": "TNE",
    "tonnen": "TNE",
    "tne": "TNE",
    # Length / Area / Volume
    "m": "MTR",
    "lfm": "MTR",
    "lfdm": "MTR",
    "meter": "MTR",
    "mtr": "MTR",
    "cm": "CMT",
    "cmt": "CMT",
    "mm": "MMT",
    "mmt": "MMT",
    "km": "KMT",
    "kmt": "KMT",
    "m2": "MTK",
    "m²": "MTK",
    "qm": "MTK",
    "mtk": "MTK",
    "m3": "MTQ",
    "m³": "MTQ",
    "cbm": "MTQ",
    "mtq": "MTQ",
    "l": "LTR",
    "ltr": "LTR",
    "liter": "LTR",
    "ml": "MLT",
    "mlt": "MLT",
    # Energy
    "kwh": "KWH",
    "mwh": "MWH",
    # Packaging / Sets (Rec 21)
    "set": "SET",
    "satz": "SET",
    "paar": "PR",
    "pr": "PR",
    "pack": "XPK",
    "pkg": "XPK",
    "pck": "XPK",
    "packung": "XPK",
    "xpk": "XPK",
    "karton": "XCT",
    "kt": "XCT",
    "ctn": "XCT",
    "xct": "XCT",
    "palette": "XPX",
    "pal": "XPX",
    "xpx": "XPX",
    "rolle": "XRO",
    "rol": "XRO",
    "xro": "XRO",
}

COUNTRY_NAME_MAP: dict[str, str] = {
    "deutschland": "DE",
    "germany": "DE",
    "de": "DE",
    "d": "DE",
    "österreich": "AT",
    "oesterreich": "AT",
    "austria": "AT",
    "at": "AT",
    "schweiz": "CH",
    "switzerland": "CH",
    "ch": "CH",
    "frankreich": "FR",
    "france": "FR",
    "fr": "FR",
    "niederlande": "NL",
    "netherlands": "NL",
    "nl": "NL",
    "belgien": "BE",
    "belgium": "BE",
    "be": "BE",
    "italien": "IT",
    "italy": "IT",
    "it": "IT",
    "spanien": "ES",
    "spain": "ES",
    "es": "ES",
    "polen": "PL",
    "poland": "PL",
    "pl": "PL",
}


def parse_decimal(value: Any) -> Decimal | None:
    """Parse German ('1.234,56', '123,45-') and English ('1,234.56', '-123.45') decimals cleanly."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))

    s = str(value).strip()
    if not s:
        return None

    # Strip currency symbols and spaces
    s = re.sub(r"[€$£]|EUR|USD|CHF", "", s, flags=re.IGNORECASE).strip()
    s = s.replace(" ", "").replace("\u00a0", "").replace("'", "")

    # Handle trailing minus sign common in SAP / old German ERPs ('1.234,56-')
    negative = False
    if s.endswith("-"):
        negative = True
        s = s[:-1]
    elif s.startswith("-"):
        negative = True
        s = s[1:]
    elif s.startswith("+"):
        s = s[1:]

    if not s:
        return None

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # German format: 1.234.567,89
            s = s.replace(".", "").replace(",", ".")
        else:
            # English format: 1,234,567.89
            s = s.replace(",", "")
    elif "," in s:
        # Check whether comma is decimal separator (most common in DE) or single thousands sep
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2, 3, 4, 5, 6):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")

    try:
        dec = Decimal(s)
        return -dec if negative else dec
    except InvalidOperation as exc:
        raise ValueError(f"Cannot parse decimal from {value!r}") from exc


DATE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(\d{4})-(\d{2})-(\d{2})$"), "ymd"),
    (re.compile(r"^(\d{4})(\d{2})(\d{2})$"), "ymd"),
    (re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$"), "dmy"),
    (re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{2})$"), "dmy2"),
    (re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$"), "dmy"),
    (re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$"), "dmy"),
]

GERMAN_MONTHS: dict[str, int] = {
    "januar": 1,
    "jan": 1,
    "februar": 2,
    "feb": 2,
    "märz": 3,
    "maerz": 3,
    "mrz": 3,
    "april": 4,
    "apr": 4,
    "mai": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "oktober": 10,
    "okt": 10,
    "november": 11,
    "nov": 11,
    "dezember": 12,
    "dez": 12,
}


def parse_date_value(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    s = str(value).strip()
    if not s:
        return None

    # Strip ISO timestamp suffix if present
    if "T" in s and len(s) >= 10 and s[4] == "-":
        s = s[:10]

    for pattern, order in DATE_PATTERNS:
        m = pattern.match(s)
        if m:
            a, b, c = m.groups()
            if order == "ymd":
                return date(int(a), int(b), int(c))
            if order == "dmy":
                return date(int(c), int(b), int(a))
            if order == "dmy2":
                yr = int(c)
                yr = 2000 + yr if yr < 70 else 1900 + yr
                return date(yr, int(b), int(a))

    # Spoken German dates like '15. Dezember 2026'
    m_de = re.match(r"^(\d{1,2})\.?\s+([A-Za-zÄäÖöÜüß]+)\.?\s+(\d{4})$", s)
    if m_de:
        day_s, month_s, year_s = m_de.groups()
        month_num = GERMAN_MONTHS.get(month_s.lower().rstrip("."))
        if month_num:
            return date(int(year_s), month_num, int(day_s))

    raise ValueError(f"Cannot parse date from {value!r}")


def map_unit_code(
    value: Any,
    custom_map: dict[str, str] | None = None,
    default_code: str = "C62",
) -> str:
    if value is None:
        return default_code
    raw = str(value).strip()
    if not raw:
        return default_code

    if custom_map:
        if raw in custom_map:
            return custom_map[raw]
        low_custom = {k.lower(): v for k, v in custom_map.items()}
        if raw.lower() in low_custom:
            return low_custom[raw.lower()]

    low = raw.lower()
    if low in BUILTIN_UNIT_MAP:
        return BUILTIN_UNIT_MAP[low]

    # Already looks like a 2-3 char uppercase UN/ECE code (e.g. KGM, HUR, C62, H87)
    if re.fullmatch(r"[A-Z0-9]{2,3}", raw):
        return raw

    return default_code


def map_country_code(value: Any, default_country: str = "DE") -> str:
    if value is None:
        return default_country
    raw = str(value).strip()
    if not raw:
        return default_country
    low = raw.lower()
    if low in COUNTRY_NAME_MAP:
        return COUNTRY_NAME_MAP[low]
    if re.fullmatch(r"[A-Za-z]{2}", raw):
        return raw.upper()
    return default_country


def vat_category_from_rate(
    value: Any,
    custom_vat_map: dict[str, str] | None = None,
    zero_rate_category: str = "Z",
) -> str:
    if value is None:
        return "S"
    raw = str(value).strip()
    if custom_vat_map and raw in custom_vat_map:
        return custom_vat_map[raw]
    if raw.upper() in {"S", "Z", "E", "AE", "K", "G", "O"}:
        return raw.upper()
    rate = parse_decimal(raw)
    if rate is None or rate > Decimal("0"):
        return "S"
    return zero_rate_category


def parse_german_address_block(text: str, default_country: str = "DE") -> dict[str, str]:
    """Parse a multi-line postal address block into name, street, postal_code, city, country_code."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    # Drop small sender return-address header lines like 'Muster GmbH - Str. 1 - 80331 München'
    if len(lines) >= 3 and re.search(r"\b\d{5}\b", lines[0]) and (" - " in lines[0] or " · " in lines[0] or " | " in lines[0]):
        lines = lines[1:]

    result: dict[str, str] = {"country_code": default_country}
    if not lines:
        return result

    result["name"] = lines[0]
    plz_pattern = re.compile(r"^(?:([A-Z]{1,2})\s*-\s*)?(\d{4,5})\s+(.+)$")

    plz_idx = None
    for idx in range(1, len(lines)):
        m = plz_pattern.match(lines[idx])
        if m:
            country_prefix, plz, city = m.groups()
            result["postal_code"] = plz
            result["city"] = city.strip()
            if country_prefix:
                result["country_code"] = map_country_code(country_prefix, default_country)
            plz_idx = idx
            break

    if plz_idx is not None:
        street_lines = lines[1:plz_idx]
        if street_lines:
            result["street"] = street_lines[-1]
            if len(street_lines) > 1:
                result["street2"] = street_lines[0]
        if plz_idx + 1 < len(lines):
            result["country_code"] = map_country_code(lines[plz_idx + 1], result["country_code"])
    elif len(lines) >= 2:
        result["street"] = lines[1]

    return result


def normalize_iban(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"\s+", "", str(value)).upper()
    return cleaned or None


def normalize_vat_percent(value: Any) -> Decimal | None:
    """Normalize VAT rates whether exported as '19' / '19,00' or Excel fractional '0.19' / '0,07'."""
    dec = parse_decimal(value)
    if dec is None:
        return None
    if Decimal("0") < abs(dec) < Decimal("1"):
        return dec * Decimal("100")
    return dec


def _render_single_clause(clause: str, context: dict[str, Any]) -> str:
    tokens = re.findall(r"\{([^{}]+)\}", clause)
    if tokens:
        has_any_val = any(
            context.get(t.strip()) is not None and str(context.get(t.strip())).strip() != ""
            for t in tokens
        )
        if not has_any_val:
            return ""

    def repl(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        val = context.get(key)
        return "" if val is None else str(val).strip()

    rendered = re.sub(r"\{([^{}]+)\}", repl, clause)
    rendered = re.sub(r"\(\s*[A-Za-zÄÖÜäöüß\-\.]*\s*:\s*\)", "", rendered)
    rendered = re.sub(r"\(\s*\)", "", rendered)
    rendered = re.sub(r"\s{2,}", " ", rendered).strip(" -|;,").strip()
    return rendered


def render_template(template: str, context: dict[str, Any]) -> str | None:
    """Safely render '{FieldA} (LS: {FieldB})' or 'Probe: {A} | Auftrag: {B}' omitting empty clauses cleanly."""
    if not template:
        return None
    if " | " in template:
        parts = [_render_single_clause(c, context) for c in template.split(" | ")]
        joined = " | ".join(p for p in parts if p)
        return joined or None
    rendered = _render_single_clause(template, context)
    return rendered or None


def apply_transforms(
    value: Any,
    transforms: list[str],
    *,
    unit_map: dict[str, str] | None = None,
    default_unit_code: str = "C62",
    vat_map: dict[str, str] | None = None,
    default_country: str = "DE",
) -> Any:
    cur = value
    for t in transforms:
        if cur is None:
            return None
        t_clean = t.strip()
        if t_clean == "strip":
            cur = str(cur).strip()
        elif t_clean == "collapse_whitespace":
            cur = re.sub(r"\s+", " ", str(cur)).strip()
        elif t_clean == "upper":
            cur = str(cur).strip().upper()
        elif t_clean == "parse_decimal":
            cur = parse_decimal(cur)
        elif t_clean == "normalize_vat_percent":
            cur = normalize_vat_percent(cur)
        elif t_clean == "parse_date":
            cur = parse_date_value(cur)
        elif t_clean == "map_unit":
            cur = map_unit_code(cur, custom_map=unit_map, default_code=default_unit_code)
        elif t_clean == "map_country":
            cur = map_country_code(cur, default_country=default_country)
        elif t_clean == "vat_category_from_rate":
            cur = vat_category_from_rate(cur, custom_vat_map=vat_map)
        elif t_clean == "normalize_iban":
            cur = normalize_iban(cur)
        elif t_clean.startswith("regex:"):
            pattern = t_clean[len("regex:") :]
            m = re.search(pattern, str(cur), flags=re.MULTILINE | re.IGNORECASE)
            if not m:
                return None
            if "value" in m.groupdict():
                cur = m.group("value")
            elif m.groups():
                cur = m.group(1)
            else:
                cur = m.group(0)
        else:
            raise ValueError(f"Unknown transform: {t_clean!r}")
    return cur
