"""
The internal Standard Process DB template. Its sheets are the only source of the master schema, the instrument profiles and the
instrument-to-column mapping: PROCESS_DB (headings), INSTRUMENT_PROFILES, INSTRUMENT_COLUMN_MAPPING (1 = include, 0 = omit).
Columns are identified by their exact heading, never by their letter, so a later template revision may move them.
The template file is only ever read.
"""
from __future__ import annotations

import hashlib
import io
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import openpyxl

from .units import NEW_DENSITY, OLD_DENSITY

LIBRARY = Path(__file__).resolve().parents[2] / "backend" / "app" / "templates" / "process_db"
DEFAULT_TEMPLATE = LIBRARY / "STANDARD_PROCESS_DB_TEMPLATE_Draft_R2.xlsx"
SHEET = "PROCESS_DB"
MAPPING_SHEET = "INSTRUMENT_COLUMN_MAPPING"
PROFILE_SHEET = "INSTRUMENT_PROFILES"
# the identification columns every Process DB starts with (columns A-N); iEZ fills them from the IODB
STANDARD_HEADINGS = ("S.NO", "REV NUMBER", "STATUS", "AREA CLASSIFICATION", "TAG NUMBER", "DESCRIPTION", "P&ID NUMBER", "INSTRUMENT NAME",
                     "INSTRUMENT MEASURING TYPE", "SERVICE", "EQUIPMENT NUMBER", "EQUIPMENT DESCRIPTION", "LINE NUMBER", "LINE SIZE")
# unit labels of the supplied template that need engineering confirmation: kept exactly, only flagged
_UNIT_DOUBTS = (("seimens", "the conductivity label states 'micro seimens': confirm the intended unit (µS/cm, mS/cm ...)"),)


class TemplateError(Exception):
    """The template cannot be used; the message lists why."""


def norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text if text is not None else "")).strip().upper()


@dataclass
class Profile:
    key: str
    name: str
    measuring: str
    status: str
    fields: list                      # process headings, master order
    source: str = ""
    notes: str = ""

    @property
    def provisional(self) -> bool:
        return not self.status.upper().startswith("ANNEXURE REVIEWED") and "APPROVED" != self.status.upper()

    @property
    def label(self) -> str:
        return f"{self.name} - {self.measuring}" if self.measuring else self.name

    def public(self) -> dict:
        return {"key": self.key, "name": self.name, "measuring": self.measuring, "label": self.label, "status": self.status,
                "provisional": self.provisional, "fields": self.fields, "field_count": len(self.fields), "notes": self.notes}


@dataclass
class Template:
    name: str
    version: str
    data: bytes
    header_row: int
    headings: list                            # all columns, template order, exact text
    group_of: dict                            # heading -> group title
    column_of: dict                           # heading -> 1-based template column
    profiles: "OrderedDict[str, Profile]"
    warnings: list = field(default_factory=list)

    @property
    def standard(self) -> list:
        return self.headings[:len(STANDARD_HEADINGS)]

    @property
    def process(self) -> list:
        return self.headings[len(STANDARD_HEADINGS):]

    def heading(self, text: Any) -> Optional[str]:
        """The master heading that is exactly `text` (capitals and spacing aside), else None."""
        if not hasattr(self, "_by_norm"):
            self._by_norm = {norm(h): h for h in self.headings}
            if NEW_DENSITY in self.headings:             # files made before the unit was corrected are still recognised
                self._by_norm.setdefault(norm(OLD_DENSITY), NEW_DENSITY)
        return self._by_norm.get(norm(text))

    def ordered(self, names) -> list:
        wanted = set(names)
        return [h for h in self.headings if h in wanted]

    def public(self) -> dict:
        return {"name": self.name, "version": self.version, "standard": self.standard, "process": self.process,
                "groups": {h: self.group_of.get(h, "") for h in self.headings}, "column_count": len(self.headings),
                "profiles": [p.public() for p in self.profiles.values()], "warnings": self.warnings}


def _find_row(ws, *needed: str) -> Optional[int]:
    wanted = {norm(n) for n in needed}
    for r, row in enumerate(ws.iter_rows(min_row=1, max_row=15, values_only=True), 1):
        if wanted <= {norm(v) for v in row if v is not None}:
            return r
    return None


def parse_template(data: bytes, name: str) -> Template:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception as exc:
        raise TemplateError(f"The Process DB template cannot be opened: {exc}")
    missing = [s for s in (SHEET, MAPPING_SHEET, PROFILE_SHEET) if s not in wb.sheetnames]
    if missing:
        raise TemplateError(f"The template has no sheet(s): {', '.join(missing)}.")
    errors, warnings = [], []
    ws = wb[SHEET]
    header_row = _find_row(ws, "S.NO", "TAG NUMBER")
    if not header_row:
        raise TemplateError("PROCESS_DB has no heading row with S.NO and TAG NUMBER.")
    last = max((c for c in range(1, ws.max_column + 1) if ws.cell(header_row, c).value not in (None, "")), default=0)
    headings = [ws.cell(header_row, c).value for c in range(1, last + 1)]
    if any(h in (None, "") for h in headings):
        errors.append("PROCESS_DB has a blank column heading.")
    headings = [str(h) for h in headings]
    seen: dict = {}
    for h in headings:
        seen[norm(h)] = seen.get(norm(h), 0) + 1
    dup = [h for h in headings if seen[norm(h)] > 1]
    if dup:
        errors.append(f"PROCESS_DB headings are not unique: {', '.join(sorted(set(dup)))}.")
    if [norm(h) for h in headings[:len(STANDARD_HEADINGS)]] != [norm(h) for h in STANDARD_HEADINGS]:
        errors.append(f"Columns A-N of PROCESS_DB are not the standard identification headings ({', '.join(STANDARD_HEADINGS)}).")
    by_norm = {norm(h): h for h in headings}
    standard = {norm(h) for h in headings[:len(STANDARD_HEADINGS)]}

    group_of, current = {}, ""
    for c, h in enumerate(headings, 1):
        title = ws.cell(header_row - 1, c).value if header_row > 1 else None
        current = str(title) if title not in (None, "") else current
        group_of[h] = current

    # profiles
    ps = wb[PROFILE_SHEET]
    prow = _find_row(ps, "Mapping key", "Instrument name")
    if not prow:
        raise TemplateError("INSTRUMENT_PROFILES has no heading row with 'Mapping key' and 'Instrument name'.")
    pcol = {norm(ps.cell(prow, c).value): c for c in range(1, ps.max_column + 1) if ps.cell(prow, c).value}
    cell = lambda r, key: str(ps.cell(r, pcol[key]).value or "").strip() if key in pcol else ""
    profile_rows: "OrderedDict[str, dict]" = OrderedDict()
    for r in range(prow + 1, ps.max_row + 1):
        key = cell(r, "MAPPING KEY")
        if not key:
            continue
        if key in profile_rows:
            errors.append(f"INSTRUMENT_PROFILES lists the profile '{key}' twice.")
        profile_rows[key] = {"name": cell(r, "INSTRUMENT NAME"), "measuring": cell(r, "MEASURING TYPE"), "status": cell(r, "REVIEW STATUS"),
                             "source": cell(r, "SOURCE FILE"), "notes": cell(r, "ENGINEERING REVIEW / SCOPE NOTES"),
                             "declared": cell(r, "INCLUDED PROCESS FIELDS")}

    # mapping
    ms = wb[MAPPING_SHEET]
    mrow = _find_row(ms, "Exact process field")
    if not mrow:
        raise TemplateError("INSTRUMENT_COLUMN_MAPPING has no heading row with 'Exact process field'.")
    mcols = {str(ms.cell(mrow, c).value).strip(): c for c in range(1, ms.max_column + 1) if ms.cell(mrow, c).value not in (None, "")}
    field_col = next(c for t, c in mcols.items() if norm(t) == "EXACT PROCESS FIELD")
    profile_cols = {key: mcols[key] for key in profile_rows if key in mcols}
    for key in profile_rows:
        if key not in mcols:
            errors.append(f"The profile '{key}' has no column in INSTRUMENT_COLUMN_MAPPING.")
    known = {"MASTER COLUMN", "MASTER ORDER", "EXACT PROCESS FIELD", "GROUP"}
    orphans = [t for t in mcols if norm(t) not in known and t not in profile_rows]
    if orphans:
        warnings.append(f"Mapping column(s) without a profile in INSTRUMENT_PROFILES are ignored: {', '.join(orphans)}.")
    included: dict = {key: [] for key in profile_cols}
    mapped: set = set()
    for r in range(mrow + 1, ms.max_row + 1):
        raw = ms.cell(r, field_col).value
        if raw in (None, ""):
            continue
        n = norm(raw)
        if n not in by_norm:
            errors.append(f"The mapping names a field that is not a PROCESS_DB column: '{raw}'.")
            continue
        if n in standard:
            errors.append(f"The mapping lists the standard column '{raw}': A-N are always included.")
            continue
        if n in mapped:
            errors.append(f"The mapping lists the field '{raw}' twice.")
            continue
        mapped.add(n)
        for key, col in profile_cols.items():
            value = ms.cell(r, col).value
            if value in (1, "1"):
                included[key].append(by_norm[n])
            elif value not in (0, "0"):
                errors.append(f"Mapping value of '{raw}' for {key} is {value!r}: only 1 (include) or 0 (omit) is supported.")
    unmapped = [h for h in headings[len(STANDARD_HEADINGS):] if norm(h) not in mapped]
    if unmapped:
        warnings.append(f"Process column(s) without a mapping row are never selected automatically: {', '.join(unmapped)}.")
    if errors:
        raise TemplateError("The Process DB template is not valid: " + " ".join(errors[:12]))

    order = {h: i for i, h in enumerate(headings)}
    profiles: "OrderedDict[str, Profile]" = OrderedDict()
    for key, p in profile_rows.items():
        fields = sorted(included[key], key=order.get)
        if p["declared"].isdigit() and int(p["declared"]) != len(fields):
            warnings.append(f"Profile {key}: INSTRUMENT_PROFILES states {p['declared']} fields, the mapping includes {len(fields)}.")
        if not fields:
            warnings.append(f"Profile {key} maps no process field.")
        profiles[key] = Profile(key, p["name"], p["measuring"], p["status"], fields, p["source"], p["notes"])
    for needle, why in _UNIT_DOUBTS:
        for h in headings:
            if needle in h.lower():
                warnings.append(f"Unit to confirm - '{h}': {why}.")
    return Template(name, hashlib.sha256(data).hexdigest()[:16], data, header_row, headings, group_of,
                    {h: i + 1 for i, h in enumerate(headings)}, profiles, warnings)


_cache: dict = {}
_lock = threading.Lock()


def load_template(path: Path = DEFAULT_TEMPLATE) -> Template:
    if not Path(path).exists():
        raise TemplateError("The internal Standard Process DB template is missing on the server.")
    key = (str(path), Path(path).stat().st_mtime_ns)
    with _lock:
        if key not in _cache:
            _cache.clear()
            _cache[key] = parse_template(Path(path).read_bytes(), Path(path).name)
        return _cache[key]
