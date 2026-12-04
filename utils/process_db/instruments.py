"""
The physical instruments of an IODB for Process Data Management. The IODB is only read.

Eligibility is the rule of the Smart Datasheet Generator (utils.datasheet_eligibility, used unchanged): SOFT signals and DELETED records
never count, transmitters and switches need AI / DI / DO, gauges have no signal, one instrument per tag. In addition:
  * only field instruments and control valves are process instruments (motors, on/off valves, commands ... are not);
  * a control valve has several signal tags: it is listed only when its loop holds exactly one such tag - otherwise its identity cannot be
    established and it is listed for review (no tag is invented by removing suffixes).
Columns A-N come from the IODB columns named in ALIASES; a column the IODB does not have stays blank.
The profile (and with it the process columns) is chosen from the instrument type wording; an ambiguous or unknown one gets none.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Optional

from utils import datasheet_eligibility as DE
from utils.cable_scope import category as status_category
from utils.sop_datasheet import _load_iodb_df

from .template import Template, norm

ALIASES = {
    "REV NUMBER": ("REV NUMBER", "REV NO", "REV NO.", "IODB REV NUMBER", "REVISION"),
    "STATUS": ("STATUS", "CURRENT STATUS", "TAG STATUS"),
    "AREA CLASSIFICATION": ("AREA CLASSIFICATION",),
    "DESCRIPTION": ("DESCRIPTION", "INSTRUMENT DESCRIPTION"),
    "P&ID NUMBER": ("P&ID NUMBER", "P&ID NO.", "P&ID NO", "P&IDNO.", "P&IDNO", "P & ID NO."),
    "SERVICE": ("SERVICE",),
    "EQUIPMENT NUMBER": ("EQUIPMENT NUMBER", "EQUIPMENT NO", "EQUIPMENT NO."),
    "EQUIPMENT DESCRIPTION": ("EQUIPMENT DESCRIPTION",),
    "LINE NUMBER": ("LINE NUMBER", "LINE NO", "LINE NO.", "LINE", "LINE NO / EQUIPMENT NO", "LINE NUMBER / EQUIPMENT DESCRIPTION"),
    "LINE SIZE": ("LINE SIZE",),
}
_LOOP = ("LOOP NUMBER", "LOOP NO", "LOOP NO.")
_NAME = ("INSTRUMENT NAME", "INSTRUMENT TYPE NAME", "INSTRUMENT TYPE", "INSTRUMENT TYPE DESC", "INSTRUMENT_TYPE_DESC")


class IodbError(Exception):
    pass


@dataclass
class Instrument:
    tag: str
    tag_key: str
    label: str                                  # instrument type (+ measuring type) as the IODB words it
    standard: dict                              # master heading -> text (columns B-N)
    profile: Optional[str]
    profile_reason: str
    position: int
    flags: list = field(default_factory=list)


@dataclass
class Analysis:
    sha256: str
    instruments: list
    summary: dict
    excluded: dict                              # tag key -> why a tag of the IODB is not a current physical instrument
    review: list                                # [{"tag", "issue"}]
    notes: list
    columns: dict                               # master heading -> IODB heading used ("" = not in this IODB)


# ── profile matching ────────────────────────────────────────────────────────────────────────────────────────────
_SPELLINGS = (("diffrential", "differential"), ("cholrine", "chlorine"), ("analyser", "analyzer"), ("analytical", "analyzer"),
              ("electro magnetic", "electromagnetic"), ("guage", "gauge"), (" gage ", " gauge "), (" ncr ", " non contact radar "),
              (" gwr ", " guided wave radar "), (" xmtr ", " transmitter "), ("transmiter", "transmitter"), ("swtich", "switch"),
              ("clampon", "clamp on"), ("pressurised", "pressurized"), ("postioner", "positioner"))


def _words(label: str) -> tuple[str, set]:
    text = " " + re.sub(r"[^a-z0-9/]+", " ", label.lower()).strip() + " "
    for old, new in _SPELLINGS:
        text = text.replace(old, new)
    return text, set(text.replace("/", " ").split())


def is_control_valve(label: str) -> bool:
    text, w = _words(label)
    return " control valve " in text and not w & {"positioner", "command", "feedback", "status", "alarm"}


def classify(label: str) -> tuple[Optional[tuple], str]:
    """-> ((profile instrument name, measuring type), "") or (None, why no single profile fits). Nothing is guessed."""
    text, w = _words(label)
    has = lambda *words: all(x in w for x in words)
    phrase = lambda p: f" {p} " in text
    if "positioner" in w:
        return None, "a valve positioner has no process profile"
    if is_control_valve(label):
        return ("Control Valve", ""), ""
    if "analyzer" in w:
        found = [m for m, hit in (("pH", "ph" in w), ("Conductivity", "conductivity" in w), ("TDS", "tds" in w), ("TSS", "tss" in w),
                                  ("Turbidity", "turbidity" in w), ("Dissolved Oxygen", phrase("dissolved oxygen") or "do" in w),
                                  ("Residual Chlorine", "chlorine" in w), ("ORP", "orp" in w), ("Concentration", "concentration" in w)) if hit]
        if "temp" in w or "temperature" in w:
            return None, "the analyser measures more than one property"
        return (("Analytical Instrument", found[0]), "") if len(found) == 1 else \
            (None, "no analyser profile for this analyte" if not found else "several analytes are named")
    transmitter, switch, gauge = "transmitter" in w, "switch" in w, "gauge" in w
    if not (transmitter or switch):
        if "orifice" in w and "restriction" not in w and ("element" in w or phrase("orifice plate")):
            return ("Flow Element", "Orifice Plate"), ""
        if "element" in w:
            return (("Temperature Element", "RTD"), "") if has("temperature", "rtd") else (None, "no profile for this element")
    differential = "differential" in w or "dp" in w
    if switch:
        if "level" in w:
            return None, "there is no level switch profile"
        if "flow" in w:
            return ("Flow Switch", ""), ""
        if "pressure" in w:
            return ("Differential Pressure Switch" if differential else "Pressure Switch", ""), ""
        return None, "no profile for this switch"
    if transmitter:
        if "level" in w:
            if "guided" in w:
                return ("Level Transmitter", "Guided Wave Radar"), ""
            if phrase("non contact radar") or has("non", "contact"):
                return ("Level Transmitter", "Non-Contact Radar"), ""
            if "radar" in w:
                return None, "radar is stated without 'non-contact' or 'guided wave'"
            if "ultrasonic" in w:
                return ("Level Transmitter", "Ultrasonic"), ""
            if "submersible" in w:
                return ("Level Transmitter", "Submersible"), ""
            if differential:
                if "open" in w:
                    return ("Level Transmitter", "DP Open Tank"), ""
                if w & {"closed", "pressurized"}:
                    return ("Level Transmitter", "DP Closed Tank"), ""
                return None, "a DP level transmitter without 'open tank' or 'closed tank'"
            return None, "the level measuring technology is not one of the profiles"
        if "flow" in w:
            if w & {"parshall", "flume"}:
                return ("Flow Transmitter", "Ultrasonic Parshall Flume"), ""
            if "clamp" in w:
                return ("Flow Transmitter", "Ultrasonic Clamp On"), ""
            if "ultrasonic" in w:
                return None, "ultrasonic without 'clamp on' or 'Parshall flume'"
            if w & {"electromagnetic", "magnetic"}:
                return ("Flow Transmitter", "Electromagnetic"), ""
            if "thermal" in w:
                return ("Flow Transmitter", "Thermal Mass"), ""
            if differential or "orifice" in w:
                return ("Flow Transmitter", "Differential Pressure"), ""
            return None, "the flow measuring technology is not one of the profiles"
        if "temperature" in w:
            return ("Temperature Transmitter", ""), ""
        if "pressure" in w:
            return ("Differential Pressure Transmitter" if differential else "Pressure Transmitter", ""), ""
        return None, "no profile for this transmitter"
    if gauge or "indicator" in w:
        if "level" in w:
            if "reflex" in w:
                return ("Level Gauge", "Reflex"), ""
            if "magnetic" in w:
                return ("Level Gauge", "Magnetic"), ""
            return None, "the level gauge type (magnetic / reflex) is not stated"
        if "flow" in w:
            if "indicator" in w and "metal" in w:
                return ("Flow Indicator", "Metal"), ""
            if "indicator" in w and "glass" in w:
                return ("Flow Indicator", "Glass"), ""
            return None, "a flow indicator / gauge without 'glass' or 'metal' tube"
        if gauge and "temperature" in w:
            return ("Temperature Gauge", ""), ""
        if gauge and "pressure" in w:
            if differential:
                return None, "there is no differential pressure gauge profile"
            if has("bourdon", "diaphragm"):
                return None, "both Bourdon and diaphragm are stated"
            if "diaphragm" in w:
                return ("Pressure Gauge", "Diaphragm"), ""
            if "bourdon" in w:
                return ("Pressure Gauge", "Bourdon"), ""
            return None, "the pressure gauge type (Bourdon / diaphragm) is not stated"
    return None, "there is no profile for this instrument type"


def match_profile(label: str, template: Template) -> tuple[Optional[str], str]:
    wanted, why = classify(label)
    if wanted is None:
        return None, why
    name, measuring = (norm(x) for x in wanted)
    hit = next((p.key for p in template.profiles.values() if norm(p.name) == name and norm(p.measuring) == measuring), None)
    return (hit, "") if hit else (None, f"the template has no profile '{' - '.join(x for x in wanted if x)}'")


# ── the IODB ────────────────────────────────────────────────────────────────────────────────────────────────────
def _heading(df, names) -> Optional[str]:
    plain = {}
    for c in df.columns:
        plain.setdefault(norm(c), c)
    return next((plain[norm(n)] for n in names if norm(n) in plain), None)


def analyze_iodb(data: bytes, template: Template) -> Analysis:
    df, err = _load_iodb_df(data)
    if err or df is None:
        raise IodbError(f"The IODB could not be read: {err}")
    index = DE.build_index(df)
    cols = index.columns
    name_col = cols["type"] or cols["name"] or _heading(df, _NAME)
    if not cols["tag"]:
        raise IodbError("The IODB has no TAG NO column.")
    if not name_col:
        raise IodbError("The IODB has no instrument type / instrument name column.")
    used = {h: _heading(df, names) for h, names in ALIASES.items()}
    used["STATUS"] = used["STATUS"] or cols["status"]
    used["TAG NUMBER"] = cols["tag"]
    used["INSTRUMENT NAME"] = name_col
    used["INSTRUMENT MEASURING TYPE"] = cols["measuring"]
    loop_col = _heading(df, _LOOP)
    values = {c: df[c].tolist() for c in df.columns}
    def text(col, i) -> str:
        if col is None or DE._blank(values[col][i]):
            return ""
        v = values[col][i]
        if isinstance(v, float) and v.is_integer():           # a whole number Excel holds as 0.0 is written "0"
            v = int(v)
        return DE._clean(v)


    notes, review, excluded = [], [], {}
    if not cols["signal"]:
        notes.append("The IODB has no SIGNAL I/O TYPE column: transmitters and switches cannot be verified and are excluded.")
    # every record is counted in exactly one line of the summary
    counts: Counter = Counter()
    candidates: set = set()                                  # rows of a process instrument that are current, hardwired / local, tagged
    unknown_status: Counter = Counter()
    desc_col = cols["description"]
    for i in range(len(df)):
        status = text(used["STATUS"], i).upper()
        io = DE.normalize_io(values[cols["signal"]][i]) if cols["signal"] else ""
        if status and status_category(re.sub(r"\s+", " ", status)) == "unknown":
            unknown_status[status] += 1
        kind = text(name_col, i) or text(desc_col, i)
        if status.startswith("DELETE") or io.startswith("DELETE"):
            counts["deleted_records"] += 1
        elif io == "SOFT":
            counts["soft_records"] += 1
        elif not DE.is_real_tag(text(cols["tag"], i)) or not kind:
            counts["without_tag"] += 1
        elif not (DE.is_instrument_type(kind) or is_control_valve(kind)):
            counts["other_equipment_records"] += 1
        else:
            candidates.add(i)
    for s, n in unknown_status.most_common(10):
        review.append({"tag": "-", "issue": f"STATUS '{s}' ({n} record(s)) is not a known status: it is NOT treated as deleted - confirm it."})

    found: "OrderedDict[str, list]" = OrderedDict()          # tag key -> [(group, rows)]
    valves: dict = {}                                        # (type key, loop) -> {tag keys}
    for g in index.groups.values():
        valve = is_control_valve(g.label)
        if not (g.field_instrument or valve):
            continue
        for key, rows in g.eligible.items():
            if valve:
                loop = text(loop_col, rows[0].position)
                valves.setdefault((g.key, loop.upper()), OrderedDict())[key] = (g, rows)
            else:
                found.setdefault(key, []).append((g, rows))
    for (_type, loop), tags in valves.items():
        if loop not in ("", "-") and len(tags) == 1:
            key, entry = next(iter(tags.items()))
            found.setdefault(key, []).append(entry)
        else:
            names = [e[1][0].tag for e in tags.values()]
            why = f"control valve of loop {loop}" if loop not in ("", "-") else "control valve without a loop number"
            review.append({"tag": ", ".join(names[:6]) + (" ..." if len(names) > 6 else ""),
                           "issue": f"{why}: {len(names)} signal tag(s) and no single equipment tag - identity not established, not listed."})
            for key in tags:
                excluded[key] = "control valve identity not established"

    instruments = []
    for key, entries in found.items():
        rows = sorted((r for _g, rs in entries for r in rs), key=lambda r: r.position)
        first = entries[0][1][0]
        labels = list(OrderedDict.fromkeys(g.label for g, _ in entries))
        label = labels[0]
        flags = []
        profile, why = match_profile(label, template)
        if len(labels) > 1:
            others = {match_profile(x, template)[0] for x in labels}
            flags.append(f"listed in the IODB under several instrument types: {'; '.join(labels)}")
            if len(others) > 1:
                profile, why = None, "listed under several instrument types"
        i = first.position
        standard = {h: text(used.get(h), i) for h in template.standard if norm(h) != "S.NO"}
        standard[template.standard[4]] = first.tag
        for h in ("SERVICE", "P&ID NUMBER", "LINE NUMBER"):
            column = used.get(h)
            seen = {text(column, r.position).upper() for r in rows} - {""}
            if len(seen) > 1:
                flags.append(f"its IODB rows disagree on {h} - the first row is used")
        for f in flags:
            review.append({"tag": first.tag, "issue": f})
        instruments.append(Instrument(first.tag, key, label, standard, profile, why, min(r.position for r in rows), flags))
    instruments.sort(key=lambda x: x.position)

    current = {x.tag_key for x in instruments}
    for key, rows in index.tags.items():
        if key in current or key in excluded:
            continue
        if all(io == "SOFT" for _k, io, _d in rows):
            excluded[key] = "SOFT signal"
        elif any(d for _k, _io, d in rows):
            excluded[key] = "DELETED in the IODB"
        else:
            excluded[key] = "not an eligible physical instrument"
    used_rows = {r.position for v in found.values() for _g, rs in v for r in rs}
    valve_rows = {r.position for tags in valves.values() for _g, rs in tags.values() for r in rs} - used_rows
    summary = {"raw_records": int(len(df)),
               **{k: counts[k] for k in ("deleted_records", "soft_records", "without_tag", "other_equipment_records")},
               "not_applicable_records": len(candidates - used_rows - valve_rows), "valve_review_records": len(valve_rows),
               "duplicate_records": len(used_rows) - len(instruments), "eligible_instruments": len(instruments),
               "with_profile": sum(1 for x in instruments if x.profile), "without_profile": sum(1 for x in instruments if not x.profile)}
    return Analysis(hashlib.sha256(data).hexdigest(), instruments, summary, excluded, review, notes,
                    {h: str(used.get(h) or "").replace("\n", " ") for h in template.standard if norm(h) != "S.NO"})


def type_listing(analysis: Analysis, template: Template) -> dict:
    """The selectable instrument profiles with their tags, and the IODB types that no profile covers."""
    by_profile: dict = {}
    unsupported: "OrderedDict[str, dict]" = OrderedDict()
    for x in analysis.instruments:
        if x.profile:
            by_profile.setdefault(x.profile, []).append(x)
        else:
            u = unsupported.setdefault(x.label, {"type": x.label, "reason": x.profile_reason, "tags": []})
            u["tags"].append(x.tag)
    profiles = []
    for key, p in template.profiles.items():
        if key in by_profile:
            xs = by_profile[key]
            profiles.append({**p.public(), "count": len(xs), "tags": [x.tag for x in xs], "iodb_types": sorted({x.label for x in xs})})
    return {"profiles": profiles, "unsupported": [{**u, "count": len(u["tags"])} for u in unsupported.values()]}
