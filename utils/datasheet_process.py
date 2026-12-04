"""
Process DB as the source of the process data of a datasheet.

A completed PROCESS_DB workbook (a Process Data requisition filled in by the process team, or a project's Master Process DB) is
matched to the selected instrument tags by TAG NUMBER. Each process column of a datasheet is tied to one PROCESS_DB heading by
the explicit rules below (nothing is guessed from similar names).

  * A value of the Process DB replaces the IODB value of the same datasheet cell; the difference is reported.
  * Where the Process DB has nothing for a tag, the cell keeps what the IODB (or the template) gives.
  * No unit is converted into another quantity's unit: a value whose unit differs from the datasheet column is not copied, it is
    reported. The only conversion is millimetres to metres for tank dimensions.
  * A value whose unit the Process DB does not state is copied and reported for confirmation.
"""
from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Optional

from . import datasheet_eligibility as DE
from .process_db.template import TemplateError, load_template
from .process_db.workbook import WorkbookError, read_completed


class ProcessDbError(Exception):
    """The uploaded Process DB cannot be used; the message says why."""


@dataclass
class ProcessData:
    filename: str
    digest: str                                                # sha-256 of the file: ties an approval to this exact file
    rows: dict                                                 # tag key -> {heading: value}
    conflicts: dict                                            # tag key -> [headings on which the rows of the tag disagree]
    warnings: list = field(default_factory=list)

    def values(self, tag: Any) -> Optional[dict]:
        return self.rows.get(DE.tag_key(tag))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load(data: bytes, filename: str) -> ProcessData:
    try:
        parsed = read_completed(data, filename or "process_db.xlsx", load_template())
    except (WorkbookError, TemplateError) as exc:
        raise ProcessDbError(f"Process DB: {exc}")
    rows: dict = {}
    conflicts: dict = {}
    for r in parsed["rows"]:
        key = DE.tag_key(r["tag"])
        if not key:
            continue
        have = rows.setdefault(key, {})
        for heading, value in r["values"].items():
            if heading in conflicts.get(key, ()):
                continue
            if heading in have and str(have[heading]).strip().casefold() != str(value).strip().casefold():
                del have[heading]                              # two rows of one tag disagree: neither value is chosen
                conflicts.setdefault(key, []).append(heading)
            else:
                have[heading] = value
    if not rows:
        raise ProcessDbError("Process DB: the file has no row with a TAG NUMBER.")
    return ProcessData(filename, digest(data), rows, conflicts, list(parsed["warnings"]))


# ── units ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
_UNIT_NAMES = {
    "kg/cm2": ("kg/cm2", None), "kgf/cm2": ("kg/cm2", None), "bar": ("bar", None), "mbar": ("mbar", None), "kpa": ("kpa", None),
    "mpa": ("mpa", None), "pa": ("pa", None), "psi": ("psi", None), "mmwc": ("mmwc", None), "mmwg": ("mmwc", "g"),
    "mmh2o": ("mmwc", None), "mwc": ("mwc", None),
    "degc": ("degc", None), "c": ("degc", None), "celsius": ("degc", None), "degreec": ("degc", None), "degreesc": ("degc", None),
    "degf": ("degf", None), "f": ("degf", None), "k": ("k", None),
    "m3/h": ("m3/h", None), "m3/hr": ("m3/h", None), "cum/hr": ("m3/h", None), "cum/h": ("m3/h", None), "cmh": ("m3/h", None),
    "nm3/h": ("nm3/h", None), "nm3/hr": ("nm3/h", None), "sm3/h": ("sm3/h", None), "sm3/hr": ("sm3/h", None),
    "m3/d": ("m3/d", None), "m3/day": ("m3/d", None), "mld": ("mld", None), "lpm": ("l/min", None), "l/min": ("l/min", None),
    "lph": ("l/h", None), "l/h": ("l/h", None), "l/hr": ("l/h", None), "kg/h": ("kg/h", None), "kg/hr": ("kg/h", None),
    "m/s": ("m/s", None), "m/sec": ("m/s", None),
    "kg/m3": ("kg/m3", None), "kg/cm3": ("kg/cm3", None), "g/cm3": ("g/cm3", None),
    "cp": ("cp", None), "cps": ("cp", None), "mpas": ("cp", None), "poise": ("poise", None), "cst": ("cst", None),
    "us/cm": ("us/cm", None), "microsiemens/cm": ("us/cm", None), "microseimens/cm": ("us/cm", None), "microsiemens": ("us/cm", None),
    "ms/cm": ("ms/cm", None), "ppm": ("ppm", None), "ppb": ("ppb", None), "mg/l": ("mg/l", None), "ntu": ("ntu", None),
    "mm": ("mm", None), "cm": ("cm", None), "m": ("m", None), "mtr": ("m", None), "mtrs": ("m", None), "meter": ("m", None),
    "meters": ("m", None), "metre": ("m", None), "metres": ("m", None), "inch": ("inch", None), "in": ("inch", None), "%": ("%", None),
}


def parse_unit(text: Any) -> Optional[tuple]:
    """-> (unit, "g" | "a" | None) for a unit written any usual way; None for no text; (normalised text, None) when unknown."""
    s = str(text if text is not None else "").strip().lower()
    if not s:
        return None
    for a, b in (("²", "2"), ("³", "3"), ("µ", "u"), ("μ", "u"), ("°", "deg"), ("º", "deg"), ("^", "")):
        s = s.replace(a, b)
    s = re.sub(r"[\s().\[\]]", "", s)
    if s in _UNIT_NAMES:
        return _UNIT_NAMES[s]
    if len(s) > 1 and s[-1] in "ga" and s[:-1] in _UNIT_NAMES:
        return (_UNIT_NAMES[s[:-1]][0], s[-1])
    return (s, None)


def _split_label(text: str) -> tuple[str, Optional[str]]:
    """'PRESSURE (Kg/cm2 g)' -> ('pressure', 'Kg/cm2 g'). The name keeps letters, '&' and '/' only."""
    units = [u for u in re.findall(r"\(([^()]*)\)", text) if parse_unit(u) and parse_unit(u)[0] in {v[0] for v in _UNIT_NAMES.values()}]
    name = re.sub(r"\([^()]*\)", " ", text)
    return re.sub(r"[^a-z&/]", "", name.lower()), (units[-1] if units else None)


# IODB range / set point columns and the IODB column that states their unit
_IODB_UNIT_COLUMNS = {
    "calibration range": ("calibration unit",), "inst range": ("inst range unit",), "instrument range": ("instrument range unit", "inst range unit"),
    "process range": ("process unit of measurement", "process range unit"), "set point for alarm low low": ("alarm uom",), "set point for alarm low": ("alarm uom",),
    "set point for alarm high": ("alarm uom",), "set point for alarm high high": ("alarm uom",),
}


def iodb_unit_clash(row: Any, iodb_column: str, header: str, sub: str = "") -> Optional[tuple[str, str]]:
    """
    -> (IODB unit, datasheet unit) when the IODB states a unit for `iodb_column` that is not the unit of the datasheet column:
    the number must not be written there. None when they agree, or either of them states no unit.
    """
    flat = lambda t: re.sub(r"\s+", " ", str(t)).strip().casefold()
    wanted = _IODB_UNIT_COLUMNS.get(flat(iodb_column))
    column_unit = _split_label(header)[1] or (_split_label(sub)[1] if sub else None)
    if not wanted or not column_unit or row is None:
        return None
    by_name = {flat(c): c for c in row.index}
    unit_column = next((by_name[n] for n in wanted if n in by_name), None)
    if unit_column is None:
        return None
    stated = str(row.get(unit_column)).strip()
    if stated.casefold() in ("", "-", "--", "na", "n/a", "nan", "none", "tba", "tbd"):
        return None
    have, want = parse_unit(stated), parse_unit(column_unit)
    if have[0] == want[0] and not (have[1] and want[1] and have[1] != want[1]):
        return None
    return stated, column_unit


# ── rules: datasheet column -> PROCESS_DB heading ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Rule:
    heading: str                                   # PROCESS_DB heading (the low end of a range)
    uom_heading: str = ""                          # column of the Process DB holding the unit
    unit: str = ""                                 # unit fixed by the PROCESS_DB heading itself
    high: str = ""                                 # second heading: the value is written "low - high"
    pressure_ref: bool = False
    note: str = ""

    @property
    def source(self) -> str:
        return f"{self.heading} / {self.high}" if self.high else self.heading


_STEPS = {"min": "MIN", "minimum": "MIN", "nor": "NORMAL", "norm": "NORMAL", "normal": "NORMAL", "max": "MAX", "maximum": "MAX"}
_TRIPLE = {                                        # quantity -> (heading stem, unit column, absolute / gauge applies)
    "pressure": ("OPERATING PRESSURE", "PRESSURE UOM", True), "pres": ("OPERATING PRESSURE", "PRESSURE UOM", True),
    "temp": ("OPERATING TEMPERATURE", "TEMPERATURE UOM", False), "temperature": ("OPERATING TEMPERATURE", "TEMPERATURE UOM", False),
    "flow": ("FLOW", "FLOW UOM", False), "velocity": ("VELOCITY", "VELOCITY UOM", False),
}
_SINGLE = {
    "fluid": Rule("PROCESS FLUID"), "fluid/service": Rule("PROCESS FLUID"), "processfluid": Rule("PROCESS FLUID"),
    "density": Rule("DENSITY (kg/m3)", unit="kg/m3"),
    "specificgravity": Rule("SPECIFIC GRAVITY NORMAL"), "operatingspecificgravity": Rule("SPECIFIC GRAVITY NORMAL"),
    "operspecgravity": Rule("SPECIFIC GRAVITY NORMAL"),
    "viscosity": Rule("VISCOSITY (cP)", unit="cp"), "operviscosity": Rule("VISCOSITY (cP)", unit="cp"),
    "operatingviscosity": Rule("VISCOSITY (cP)", unit="cp"),
    "conductivity": Rule("ELECTRICAL CONDUCTIVITY (micro seimens)", unit="us/cm"),
    "linemoc": Rule("LINE MOC"), "line/equipmentmoc": Rule("LINE MOC"),
    "pipeid": Rule("PIPE ID (mm)", unit="mm"), "pipeod": Rule("PIPE OD (mm)", unit="mm"),
    "gasket": Rule("GASKET SPECIFICATION"), "studs&nuts": Rule("STUDS AND NUTS SPECIFICATION"),
    "stud&nutjackscrew&nut": Rule("STUDS AND NUTS SPECIFICATION"),
    "tanktagno": Rule("TANK / VESSEL NUMBER"), "tanktype": Rule("TANK TYPE"), "tankmoc": Rule("TANK MOC"),
    "tankheight": Rule("TANK HEIGHT (mm)", unit="mm"), "tankdiameter": Rule("TANK DIAMETER (mm)", unit="mm"),
    "presenceofagitation": Rule("AGITATOR PRESENT"), "tankpresenceofagitation": Rule("AGITATOR PRESENT"),
    "presenceoffumes": Rule("PRESENCE OF FUMES"), "tankpresenceoffumes": Rule("PRESENCE OF FUMES"),
    "maxfluidlevel": Rule("LIQUID DEPTH MAX (mm)", unit="mm"), "tankmaxfluidlevel": Rule("LIQUID DEPTH MAX (mm)", unit="mm"),
    "nozzlesize": Rule("NOZZLE SIZE"), "nozzleheight": Rule("NOZZLE HEIGHT (mm)", unit="mm"),
    "processconnectionflangesize": Rule("PROCESS CONNECTION SIZE"), "processconnectionsize": Rule("PROCESS CONNECTION SIZE"),
    "ccdistance": Rule("CENTRE-TO-CENTRE CONNECTION DISTANCE", "DIMENSION UOM"),
    "channelmaterial": Rule("CHANNEL MOC"), "throatwidth": Rule("THROAT WIDTH", "DIMENSION UOM"),
    "liquiddepth": Rule("LIQUID DEPTH (mm)", unit="mm"),
    "heightatoperflow": Rule("HEIGHT AT OPERATING FLOW (mm)", unit="mm"),
    "heightatmaxflow": Rule("HEIGHT AT MAXIMUM FLOW (mm)", unit="mm"),
    "dpatmaxflow": Rule("DP AT MAXIMUM FLOW", "DIFFERENTIAL PRESSURE UOM"),
    "maxallowablepressureloss": Rule("ALLOWABLE PRESSURE DROP", "PRESSURE DROP UOM"),
    "calibrationrange": Rule("CALIBRATION RANGE MIN", "CALIBRATION RANGE UOM", high="CALIBRATION RANGE MAX"),
    "calibratedrange": Rule("CALIBRATION RANGE MIN", "CALIBRATION RANGE UOM", high="CALIBRATION RANGE MAX"),
    "operatingrange": Rule("OPERATING RANGE MIN", "OPERATING RANGE UOM", high="OPERATING RANGE MAX"),
    "setpoint": Rule("SWITCH SETPOINT", "SWITCH SETPOINT UOM"),
    "setpointrange": Rule("SWITCH SETPOINT RANGE MIN", "SWITCH SETPOINT UOM", high="SWITCH SETPOINT RANGE MAX"),
}
_LONE = {"minpresure": Rule("OPERATING PRESSURE MIN", "PRESSURE UOM", pressure_ref=True),
         "mintemp": Rule("OPERATING TEMPERATURE MIN", "TEMPERATURE UOM")}


def rule_for(header: str, sub: str = "", section: str = "") -> tuple[Optional[Rule], Optional[str]]:
    """-> (rule, unit the datasheet column states) for an annexure column or a datasheet field; (None, None): not process data."""
    name, unit = _split_label(header)
    sub_text = str(sub or "").strip()
    if sub_text:
        sub_name, sub_unit = _split_label(sub_text)
        if name == "pipe" and sub_name in ("id", "od"):                         # "PIPE" over "ID(mm)" / "OD(mm)"
            name, unit, sub_text = f"pipe{sub_name}", sub_unit or unit, ""
    if "tank" in section.lower() and not name.startswith("tank"):
        tank = {"tagno": "tanktagno", "type": "tanktype", "moc": "tankmoc", "height": "tankheight", "diameter": "tankdiameter"}
        name = tank.get(name, name)
    step = _STEPS.get(re.sub(r"[^a-z]", "", sub_text.lower()))
    if name in _TRIPLE:
        if not step:
            return None, None
        stem, uom, gauge = _TRIPLE[name]
        return Rule(f"{stem} {step}", uom, pressure_ref=gauge), unit
    if name == "dovalue":
        if step != "NORMAL":
            return None, None
        return Rule("DISSOLVED OXYGEN", "DISSOLVED OXYGEN UOM", note="the Process DB has one dissolved oxygen value: placed as Normal"), unit
    if sub_text:
        return None, None
    rule = _SINGLE.get(name) or _LONE.get(name)
    return (rule, unit) if rule else (None, None)


# ── one value ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _text(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def value_for(values: dict, rule: Rule, column_unit: Optional[str]) -> tuple[Any, list]:
    """-> (value to write or None, [(kind, detail)]) with kind: converted | unit_mismatch | unit_unknown | incomplete | note"""
    low = values.get(rule.heading)
    high = values.get(rule.high) if rule.high else None
    if low is None and high is None:
        return None, []
    if rule.high and (low is None or high is None):
        return None, [("incomplete", f"only one end of the range is given ({_text(low if low is not None else high)})")]
    notes: list = []
    want = parse_unit(column_unit)
    stated = rule.unit or (values.get(rule.uom_heading) if rule.uom_heading else None)
    have = parse_unit(stated)
    value: Any = low
    if want:
        if rule.pressure_ref:
            reference = str(values.get("PRESSURE REFERENCE (GAUGE / ABSOLUTE)") or "").strip().lower()
            ref = "a" if reference.startswith("a") else "g" if reference.startswith("g") else (have[1] if have else None)
            if want[1] and ref and ref != want[1]:
                names = {"g": "gauge", "a": "absolute"}
                return None, [("unit_mismatch", f"the Process DB value {_text(low)} is {names[ref]}, the column is {names[want[1]]}")]
        if not have:
            if rule.uom_heading:
                notes.append(("unit_unknown", f"{rule.uom_heading} is empty; the column is in {column_unit}"))
        elif have[0] != want[0]:
            if have[0] == "mm" and want[0] == "m" and rule.heading.startswith("TANK ") and isinstance(low, (int, float)):
                value = round(low / 1000, 6)
                value = int(value) if float(value).is_integer() else value
                notes.append(("converted", f"{_text(low)} mm written as {_text(value)} m"))
            else:
                shown = f"{_text(low)} - {_text(high)}" if rule.high else _text(low)
                return None, [("unit_mismatch", f"the Process DB gives {shown} {stated}, the column is in {column_unit}")]
    elif rule.uom_heading and not have:
        notes.append(("unit_unknown", f"{rule.uom_heading} is empty and the column states no unit"))
    if rule.high:
        value = f"{_text(low)} - {_text(high)}" + (f" {stated}" if stated and not want else "")
    elif not want and have and rule.uom_heading:
        value = f"{_text(low)} {stated}"
    elif not want and rule.unit:
        notes.append(("unit_unknown", f"the column states no unit; the value is in {rule.unit}"))
    if rule.note:
        notes.append(("note", rule.note))
    return value, notes


# ── what happened, for the engineer ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Report:
    tags: "OrderedDict[str, bool]" = field(default_factory=OrderedDict)      # selected tag -> found in the Process DB
    events: dict = field(default_factory=dict)                               # (kind, column, detail) -> [tags]
    sources: "OrderedDict[str, str]" = field(default_factory=OrderedDict)    # datasheet column -> PROCESS_DB heading(s)
    copied: int = 0

    def add(self, kind: str, column: str, detail: str, tag: str) -> None:
        tags = self.events.setdefault((kind, column, detail), [])
        if tag not in tags:
            tags.append(tag)

    def take(self, process: ProcessData, tag: str, column: str, rule: Rule, unit: Optional[str], current: Any) -> Any:
        """The value of one datasheet cell: the Process DB's when it can be used, else `current`."""
        self.sources.setdefault(column, rule.source)
        values = process.values(tag)
        self.tags[tag] = values is not None
        if values is None:
            return current
        clash = [h for h in process.conflicts.get(DE.tag_key(tag), []) if h in (rule.heading, rule.high)]
        if clash:
            self.add("conflict", column, f"its Process DB rows disagree on {', '.join(clash)}", tag)
            return current
        value, notes = value_for(values, rule, unit)
        for kind, detail in notes:
            self.add(kind, column, detail, tag)
        if value is None:
            return current
        before = "" if current is None else _text(current)
        if before and not re.search(r"(?i)refer\s*annexure", before) and before.casefold() != _text(value).casefold():
            self.add("replaced", column, "the Process DB value replaces a different one", tag)
        self.copied += 1
        return value

    @property
    def matched(self) -> list:
        return [t for t, found in self.tags.items() if found]

    @property
    def unmatched(self) -> list:
        return [t for t, found in self.tags.items() if not found]


def _some(tags: list, limit: int = 6) -> str:
    return ", ".join(tags[:limit]) + (" …" if len(tags) > limit else "")


_HEAD = {"unit_mismatch": ("REVIEW", "PROCESS_UNIT_MISMATCH", "not copied"), "unit_unknown": ("REVIEW", "PROCESS_UNIT_UNSTATED", "confirm the unit"),
         "conflict": ("REVIEW", "PROCESS_CONFLICT", "not copied"), "incomplete": ("REVIEW", "PROCESS_RANGE_INCOMPLETE", "not copied"),
         "replaced": ("REVIEW", "PROCESS_REPLACES_VALUE", "check"), "converted": ("INFO", "PROCESS_UNIT_CONVERTED", "converted"),
         "note": ("INFO", "PROCESS_NOTE", "note")}


def describe(process: ProcessData, report: Report, tags: list, add) -> dict:
    """Validation issues through `add(severity, code, message, **more)`; -> the summary shown on the screen."""
    selected = [str(t).strip() for t in tags]
    matched = [t for t in selected if process.values(t) is not None]
    unmatched = [t for t in selected if process.values(t) is None]
    if selected and not matched:
        add("ERROR", "PROCESS_NO_TAG_MATCH", f"None of the {len(selected)} selected tag(s) is in the Process DB '{process.filename}' "
                                             f"({_some(selected)}). Check that this is the right file.")
    elif unmatched:
        add("REVIEW", "PROCESS_TAG_MISSING", f"{len(unmatched)} selected tag(s) are not in the Process DB and get no process data from it: "
                                             f"{_some(unmatched, 10)}.")
    if matched and not report.sources:
        add("REVIEW", "PROCESS_NO_COLUMNS", "This datasheet has no tag-wise column that takes Process DB data.")
    elif matched:
        add("INFO", "PROCESS_DB_USED", f"Process DB '{process.filename}': {len(matched)} of {len(selected)} tag(s) matched, "
                                       f"{report.copied} value(s) copied into {len(report.sources)} process column(s).")
    order = list(_HEAD)
    for (kind, column, detail), ts in sorted(report.events.items(), key=lambda e: (order.index(e[0][0]), e[0][1])):
        severity, code, action = _HEAD[kind]
        add(severity, code, f"'{column}' - {action}: {detail} ({len(ts)} tag(s): {_some(ts)}).", field=column)
    for w in process.warnings:
        add("REVIEW", "PROCESS_FILE", f"Process DB: {w}")
    return {"filename": process.filename, "digest": process.digest, "matched": matched, "unmatched": unmatched,
            "copied": report.copied, "sources": dict(report.sources)}
