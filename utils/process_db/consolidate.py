"""
Completed Process DB files against the Master Process DB: what would change, what needs the engineer's decision, and whether the
chosen changes may be applied. Pure functions - the server stores the result and applies it (services/process_db.py).

Matching: rows by the exact TAG NUMBER (capitals and spacing aside; prefixes, zeros, hyphens and suffixes are significant), values
by the exact master heading. A blank cell never erases anything; zero is a value. Columns A-N of an upload only verify identity.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from typing import Any, Iterable, Optional

from .template import Template, norm

PLACEHOLDERS = {"TBA", "TBC", "TBD", "TO BE CONFIRMED", "TO BE ANNOUNCED", "TO BE DECIDED", "TO BE ADVISED", "-", "--", "?"}
NOT_APPLICABLE = {"N/A", "NA", "NOT APPLICABLE"}
# a unit column and the value columns it gives a meaning to (only headings the template has are used)
UNIT_GROUPS = {
    "LINE SIZE UOM": (),
    "PRESSURE UOM": ("OPERATING PRESSURE MIN", "OPERATING PRESSURE NORMAL", "OPERATING PRESSURE MAX", "DESIGN PRESSURE"),
    "PRESSURE REFERENCE (GAUGE / ABSOLUTE)": ("OPERATING PRESSURE MIN", "OPERATING PRESSURE NORMAL", "OPERATING PRESSURE MAX", "DESIGN PRESSURE"),
    "DIFFERENTIAL PRESSURE UOM": ("DIFFERENTIAL PRESSURE MIN", "DIFFERENTIAL PRESSURE NORMAL", "DIFFERENTIAL PRESSURE MAX"),
    "PRESSURE DROP UOM": ("ALLOWABLE PRESSURE DROP",),
    "TEMPERATURE UOM": ("OPERATING TEMPERATURE MIN", "OPERATING TEMPERATURE NORMAL", "OPERATING TEMPERATURE MAX", "DESIGN TEMPERATURE MIN",
                        "DESIGN TEMPERATURE MAX"),
    "AMBIENT TEMPERATURE UOM": ("AMBIENT TEMPERATURE MIN", "AMBIENT TEMPERATURE MAX"),
    "FLOW UOM": ("FLOW MIN", "FLOW NORMAL", "FLOW MAX", "DESIGN FLOW"),
    "VELOCITY UOM": ("VELOCITY MIN", "VELOCITY NORMAL", "VELOCITY MAX"),
    "LEVEL UOM": ("LEVEL MIN", "LEVEL NORMAL", "LEVEL MAX"),
    "DENSITY UOM – INTERFACE": ("UPPER FLUID DENSITY", "LOWER FLUID DENSITY"),
    "TDS UOM": ("TDS MIN", "TDS NORMAL", "TDS MAX"),
    "TSS UOM": ("TSS",),
    "TURBIDITY UOM": ("TURBIDITY",),
    "DISSOLVED OXYGEN UOM": ("DISSOLVED OXYGEN",),
    "RESIDUAL CHLORINE UOM": ("RESIDUAL CHLORINE",),
    "CONCENTRATION UOM": ("CONCENTRATION MIN", "CONCENTRATION NORMAL", "CONCENTRATION MAX"),
    "SAMPLE PRESSURE UOM": ("SAMPLE PRESSURE",),
    "SAMPLE TEMPERATURE UOM": ("SAMPLE TEMPERATURE",),
    "DIMENSION UOM": ("CHANNEL WIDTH", "CHANNEL DEPTH", "THROAT WIDTH", "HEAD MIN", "HEAD NORMAL", "HEAD MAX"),
    "VALVE PRESSURE UOM": ("INLET PRESSURE MIN", "INLET PRESSURE NORMAL", "INLET PRESSURE MAX", "OUTLET PRESSURE MIN",
                           "OUTLET PRESSURE NORMAL", "OUTLET PRESSURE MAX"),
    "PROCESS RANGE UOM": ("PROCESS RANGE MIN", "PROCESS RANGE MAX"),
    "CALIBRATION RANGE UOM": ("CALIBRATION RANGE MIN", "CALIBRATION RANGE MAX"),
    "OPERATING RANGE UOM": ("OPERATING RANGE MIN", "OPERATING RANGE MAX"),
    "ALARM SETPOINT UOM": ("LOW LOW ALARM SETPOINT", "LOW ALARM SETPOINT", "HIGH ALARM SETPOINT", "HIGH HIGH ALARM SETPOINT"),
    "SWITCH SETPOINT UOM": ("SWITCH SETPOINT", "SWITCH RESET POINT", "SWITCH SETPOINT RANGE MIN", "SWITCH SETPOINT RANGE MAX"),
}


def tag_key(tag: Any) -> str:
    return re.sub(r"\s+", " ", str(tag if tag is not None else "")).strip().casefold()


def number(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", s):
        s = s.replace(",", "")
    return float(s) if re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", s) else None


def same(a: Any, b: Any) -> bool:
    """Equal engineering values: the same number, or the same text apart from capitals and spacing."""
    x, y = number(a), number(b)
    if x is not None and y is not None:
        return x == y
    return re.sub(r"\s+", " ", str(a)).strip().casefold() == re.sub(r"\s+", " ", str(b)).strip().casefold()


def state_of(value: Any) -> str:
    """"missing" / "placeholder" / "not applicable" / "value"."""
    if value is None or str(value).strip() == "":
        return "missing"
    text = norm(value)
    if text in PLACEHOLDERS:
        return "placeholder"
    return "not applicable" if text in NOT_APPLICABLE else "value"


def unit_groups(t: Template) -> dict:
    out = {}
    for uom, fields in UNIT_GROUPS.items():
        u = t.heading(uom)
        governed = [t.heading(f) for f in fields if t.heading(f)]
        if u and governed:
            out[u] = governed
    return out


def _extra_columns(meta: dict, t: Template) -> set:
    try:
        return {t.heading(h) for h in json.loads(meta.get("extra") or "[]")} - {None}
    except (ValueError, TypeError):
        return set()


def propose(t: Template, master: dict, excluded: dict, files: list) -> dict:
    """
    master   {tag key: {"tag", "standard": {heading: text}, "values": {heading: value}, "profile": key | None}}  current instruments
    excluded {tag key: why a tag of the project's IODB is not in the master}
    files    parsed uploads (workbook.read_completed)
    -> {"items", "summary", "unmatched", "discrepancies", "unknown_columns", "files"}
    """
    profiles = {k: set(p.fields) for k, p in t.profiles.items()}
    proposals: "OrderedDict[tuple, list]" = OrderedDict()
    unmatched, discrepancies = [], []
    held: dict = {}                                                      # (tag key, file) -> reason
    applicable_extra: dict = {}
    reports = []
    for f in files:
        extra = _extra_columns(f.get("meta") or {}, t)
        matched, filled = set(), 0
        seen_rows: dict = {}
        for row in f["rows"]:
            key = tag_key(row["tag"])
            where = {"file": f["file"], "sheet": f["sheet"], "row": row["row"]}
            entry = master.get(key)
            if entry is None:
                unmatched.append({"tag": row["tag"], **where, "values": len(row["values"]),
                                  "reason": excluded.get(key) or "the tag is not in the project's IODB"})
                continue
            matched.add(key)
            seen_rows[key] = seen_rows.get(key, 0) + 1
            applicable_extra.setdefault(key, set()).update(extra)
            for h, uploaded in row["standard"].items():
                if h in (t.standard[0], t.standard[4]):                  # serial number: managed by the master; tag: the match key
                    continue
                mine = entry["standard"].get(h, "")
                if not same(mine or "", uploaded):
                    discrepancies.append({"tag": entry["tag"], "field": h, "master": mine, "uploaded": uploaded, **where})
                    held[(key, f["file"])] = f"column '{h}' of the upload differs from the IODB"
            source_rev = row["standard"].get(t.standard[1], "")
            for h, v in row["values"].items():
                filled += 1
                proposals.setdefault((key, h), []).append({"value": v, **where, "revision": source_rev})
        duplicated = sorted(master[k]["tag"] for k, n in seen_rows.items() if n > 1)
        warnings = list(f.get("warnings") or [])
        if duplicated:
            warnings.append(f"Tag(s) on more than one row of this file: {', '.join(duplicated[:8])}.")
        meta_version = (f.get("meta") or {}).get("template")
        if meta_version and meta_version != t.version:
            warnings.append("The file was generated from another version of the Process DB template: check its columns.")
        reports.append({"file": f["file"], "rows": len(f["rows"]), "matched_tags": len(matched), "process_columns": len(f["columns"]),
                        "filled_values": filled, "unknown_columns": f["unknown_columns"], "warnings": warnings})

    groups = unit_groups(t)
    uom_of: dict = {}
    for uom, fields in groups.items():
        for h in fields:
            uom_of.setdefault(h, []).append(uom)
    items, identical = [], 0
    order = {h: i for i, h in enumerate(t.headings)}
    for (key, h), uploads in proposals.items():
        entry = master[key]
        existing = entry["values"].get(h)
        options: list = []
        for u in uploads:
            twin = next((o for o in options if same(o["value"], u["value"])), None)
            if twin:
                twin["also_in"].append(f"{u['file']} row {u['row']}")
            else:
                options.append({**u, "also_in": []})
        if len(options) == 1 and existing is not None and same(existing, options[0]["value"]):
            identical += 1
            continue
        if len(options) > 1:
            kind = "conflict"
        else:
            kind = "new" if existing is None else "changed"
        flags = []
        reasons = {held[(key, o["file"])] for o in options if (key, o["file"]) in held}
        flags += sorted(reasons)
        profile = entry.get("profile")
        if not profile:
            flags.append("the instrument has no mapping profile: check that the column applies")
        elif h not in profiles.get(profile, set()) and h not in applicable_extra.get(key, set()):
            flags.append("the column is not mapped to this instrument type: check that it applies")
        if existing is not None and any(state_of(o["value"]) == "not applicable" for o in options):
            flags.append("N/A would replace an existing value")
        if kind == "new" and any(state_of(o["value"]) == "placeholder" for o in options):
            kind_note = "placeholder: stored, but not counted as completed data"
        else:
            kind_note = ""
        # a unit and the numbers it explains are reviewed together
        for uom in ([h] if h in groups else uom_of.get(h, [])):
            mine = entry["values"].get(uom)
            theirs = [p["value"] for p in proposals.get((key, uom), [])]
            if mine is not None and any(not same(mine, v) for v in theirs):
                flags.append(f"the unit '{uom}' changes ({mine} in the master): review the unit and its values together")
        items.append({"id": f"{len(items) + 1}", "tag": entry["tag"], "tag_key": key, "field": h, "existing": existing,
                      "options": options, "kind": kind, "flags": flags, "note": kind_note,
                      "default": "accept" if kind == "new" and not flags else "retain"})
    items.sort(key=lambda x: (x["kind"] == "new" and not x["flags"], x["tag"], order.get(x["field"], 0)))
    summary = {"files": len(files), "matched_instruments": len({k for k, _ in proposals}),
               "new_values": sum(1 for x in items if x["kind"] == "new"), "changed_values": sum(1 for x in items if x["kind"] == "changed"),
               "conflicts": sum(1 for x in items if x["kind"] == "conflict"), "identical_values": identical,
               "needs_review": sum(1 for x in items if x["default"] == "retain"), "unmatched_tags": len({tag_key(u["tag"]) for u in unmatched}),
               "unknown_columns": sum(len(f["unknown_columns"]) for f in files),
               "standard_discrepancies": len(discrepancies)}
    return {"items": items, "summary": summary, "unmatched": unmatched, "discrepancies": discrepancies, "files": reports}


def resolve(preview: dict, decisions: dict) -> list:
    """decisions {item id: "retain" | option number}; an item not mentioned takes its default. -> [(item, option or None)]"""
    out = []
    known = {x["id"] for x in preview["items"]}
    unknown = set(decisions) - known
    if unknown:
        raise ValueError("The decisions do not belong to this preview. Validate the files again.")
    for item in preview["items"]:
        d = decisions.get(item["id"], 0 if item["default"] == "accept" else "retain")
        if d == "retain":
            out.append((item, None))
            continue
        if not isinstance(d, int) or isinstance(d, bool) or not 0 <= d < len(item["options"]):
            raise ValueError(f"Invalid choice for {item['tag']} - {item['field']}.")
        out.append((item, item["options"][d]))
    return out


def unit_problems(t: Template, master: dict, preview: dict, chosen: list) -> list:
    """Reasons why the chosen changes would change the engineering meaning of a value through its unit."""
    groups = unit_groups(t)
    accepted = {(i["tag_key"], i["field"]): o for i, o in chosen if o is not None}
    offered = {(i["tag_key"], i["field"]): i for i, _ in chosen}
    problems = []
    for (key, field_), option in accepted.items():
        if field_ not in groups:
            continue
        values = master[key]["values"]
        old = values.get(field_)
        if old is None or same(old, option["value"]):
            continue
        # every value the unit explains must be restated: accepted anew, or uploaded unchanged by the same file
        stale = [h for h in groups[field_] if values.get(h) is not None and (key, h) not in accepted
                 and ((key, h) in offered or not _restated(preview, key, h, option["file"]))]
        if stale:
            problems.append(f"{master[key]['tag']}: changing {field_} from '{old}' to '{option['value']}' would change the meaning of the "
                            f"existing {', '.join(stale)}. Accept their new values too, or keep the existing unit.")
    for (key, field_), option in accepted.items():
        for uom, fields in groups.items():
            if field_ not in fields:
                continue
            old = master[key]["values"].get(uom)
            item = offered.get((key, uom))
            if old is None or item is None or (key, uom) in accepted:
                continue
            if any(o["file"] == option["file"] and not same(o["value"], old) for o in item["options"]):
                problems.append(f"{master[key]['tag']}: the new {field_} is stated in another unit than the master's {uom} '{old}'. "
                                "Accept the unit change too, or keep the existing value.")
    return problems


def _restated(preview: dict, key: str, field_: str, filename: str) -> bool:
    return [key, field_, filename] in preview.get("restated", [])


def restated_values(master: dict, files: list) -> list:
    """[tag key, field, file] of uploaded values that equal the master's (needed to judge unit changes)."""
    out = []
    for f in files:
        for row in f["rows"]:
            entry = master.get(tag_key(row["tag"]))
            if entry:
                out += [[tag_key(row["tag"]), h, f["file"]] for h, v in row["values"].items()
                        if entry["values"].get(h) is not None and same(entry["values"][h], v)]
    return out


def coverage(t: Template, profile: Optional[str], values: dict) -> dict:
    """Mapped-field coverage of one instrument (REMARKS is free text and not counted). The mapping does not say which fields are
    mandatory, so this is coverage, not confirmed engineering completeness."""
    if not profile or profile not in t.profiles:
        return {"status": "unmapped", "mapped": 0, "filled": 0, "placeholders": 0, "missing": []}
    fields = [h for h in t.profiles[profile].fields if norm(h) != "REMARKS"]
    states = {h: state_of(values.get(h)) for h in fields}
    filled = sum(1 for s in states.values() if s in ("value", "not applicable"))
    holders = sum(1 for s in states.values() if s == "placeholder")
    status = "complete" if fields and filled == len(fields) else "pending" if not filled and not holders else "partial"
    return {"status": status, "mapped": len(fields), "filled": filled, "placeholders": holders,
            "missing": [h for h, s in states.items() if s == "missing"]}
