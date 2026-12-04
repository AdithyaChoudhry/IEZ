"""
A Process DB workbook read back as a whole database (Master Process DB restore).

Headings are matched exactly (capitals and spacing aside) plus the one recorded earlier heading, the density column once headed
kg/cm3. Nothing is guessed: what cannot be placed is reported with its values, and conflicting rows of one tag block the import.
Only cell values are read; nothing in the workbook is executed.
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from collections import OrderedDict
from typing import Optional

import openpyxl
from openpyxl.utils import get_column_letter

from utils import datasheet_eligibility as DE

from . import consolidate as C
from .instruments import is_control_valve, match_profile
from .template import SHEET, Template, norm
from .units import NEW_DENSITY, OLD_DENSITY, density_from_kg_cm3
from .workbook import _MAX_FILE, _MAX_ROWS, _MAX_UNPACKED, WorkbookError, _meta_of, clean_value

MANDATORY = (4, 7, 8)          # TAG NUMBER, INSTRUMENT NAME, INSTRUMENT MEASURING TYPE (positions in the standard columns)
_LIST = 200


def _header_row(ws) -> tuple[int, Optional[tuple]]:
    ws.reset_dimensions()
    for number, row in enumerate(ws.iter_rows(values_only=True, max_row=10), 1):
        if any(norm(v) == "TAG NUMBER" for v in row if v is not None):
            return number, row
    return 0, None


def _text(value) -> str:
    """An identification cell as the IODB synchronisation writes it: text, a whole number without '.0'."""
    value = clean_value(value)
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def _uncalculated(data: bytes, sheet: str, header_row: int) -> list:
    """Addresses of formula cells below the heading that hold no saved result."""
    try:
        formulas = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        results = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception:
        return []
    try:
        for ws in (formulas[sheet], results[sheet]):
            ws.reset_dimensions()
        found = []
        pairs = zip(formulas[sheet].iter_rows(min_row=header_row + 1), results[sheet].iter_rows(min_row=header_row + 1))
        for r, (a, b) in enumerate(pairs, header_row + 1):
            found += [f"{get_column_letter(i)}{r}" for i, (x, y) in enumerate(zip(a, b), 1) if x.data_type == "f" and y.value is None]
        return found
    finally:
        formulas.close()
        results.close()


def inspect(data: bytes, filename: str, t: Template, project_id: str, sheet: str = "") -> dict:
    """
    -> the import review: {"file", "sha256", "sheet", "sheets", "needs_sheet", "columns", "counts", "instruments", "errors",
       "warnings", "acknowledge", "duplicates", "untagged", "coverage"}. WorkbookError when the file is not a usable workbook.
    `errors` block the import; `acknowledge` lists what will not be imported and must be confirmed.
    """
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise WorkbookError("Upload a Process DB as an Excel .xlsx or .xlsm file.")
    if not data:
        raise WorkbookError("The file is empty.")
    if len(data) > _MAX_FILE:
        raise WorkbookError("The file is larger than 20 MB.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in z.infolist()) > _MAX_UNPACKED:
            raise WorkbookError("The file unpacks to an unreasonable size.")
        meta = _meta_of(z)
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except WorkbookError:
        raise
    except Exception:
        raise WorkbookError("The file is damaged or is not an Excel workbook.")
    out = {"file": filename, "sha256": hashlib.sha256(data).hexdigest(), "sheet": "", "sheets": [], "needs_sheet": False,
           "columns": {}, "counts": {}, "instruments": [], "errors": [], "warnings": [], "acknowledge": [], "duplicates": [],
           "untagged": [], "coverage": {}}
    try:
        candidates = [n for n in wb.sheetnames if _header_row(wb[n])[1] is not None]
        out["sheets"] = candidates
        if not candidates:
            raise WorkbookError("No worksheet has a TAG NUMBER heading in its first 10 rows: this is not a Process DB.")
        if sheet:
            if sheet not in candidates:
                raise WorkbookError(f"The worksheet '{sheet}' does not hold Process DB headings.")
            chosen = sheet
        else:
            chosen = next((n for n in candidates if norm(n) == SHEET), None)
            if chosen is None and len(candidates) == 1:
                chosen = candidates[0]
                out["warnings"].append(f"The worksheet is named '{chosen}' instead of {SHEET}.")
            if chosen is None:
                out["needs_sheet"] = True
                return out
        out["sheet"] = chosen
        header_no, header = _header_row(wb[chosen])
        known: dict = {}                     # column index -> master heading
        seen: dict = {}
        unknown, historical, duplicate_headings, old_density = [], [], [], None
        for i, value in enumerate(header):
            if value is None or str(value).strip() == "":
                continue
            h = t.heading(value)
            if h is None:
                unknown.append({"column": get_column_letter(i + 1), "heading": str(value).strip(), "index": i, "filled_cells": 0,
                                "samples": []})
            elif h in seen:
                duplicate_headings.append(f"'{h}' in columns {get_column_letter(seen[h] + 1)} and {get_column_letter(i + 1)}")
            else:
                seen[h], known[i] = i, h
                if norm(value) == norm(OLD_DENSITY):
                    old_density = i
                    historical.append({"column": get_column_letter(i + 1), "heading": str(value).strip(), "read_as": NEW_DENSITY})
        standard = list(t.standard)
        missing_mandatory = [standard[i] for i in MANDATORY if standard[i] not in seen]
        missing_optional = [h for h in t.headings if h not in seen and h not in missing_mandatory]
        tag_head, name_head, measuring_head, status_head = standard[4], standard[7], standard[8], standard[2]
        if duplicate_headings:
            out["errors"].append("A heading appears twice, so the columns are ambiguous: " + "; ".join(duplicate_headings) + ".")
        if missing_mandatory:
            out["errors"].append("Mandatory identification column(s) missing: " + ", ".join(missing_mandatory) + ".")

        records, converted, refused = [], 0, []
        wb[chosen].reset_dimensions()
        for offset, row in enumerate(wb[chosen].iter_rows(min_row=header_no + 1, values_only=True), 1):
            r = header_no + offset
            if offset > _MAX_ROWS:
                raise WorkbookError(f"The sheet has more than {_MAX_ROWS} data rows.")
            cells = {h: clean_value(row[i]) for i, h in known.items() if i < len(row)}
            if old_density is not None and cells.get(NEW_DENSITY) is not None:
                typed = cells[NEW_DENSITY]
                cells[NEW_DENSITY], ok = density_from_kg_cm3(typed)
                if not ok:
                    refused.append(r)
                elif cells[NEW_DENSITY] != typed:
                    converted += 1
            ident = {h: _text(row[i]) for i, h in known.items() if h in standard and i < len(row)}
            values = {h: v for h, v in cells.items() if h not in standard and v is not None}
            extra = []
            for u in unknown:
                v = clean_value(row[u["index"]]) if u["index"] < len(row) else None
                if v is not None:
                    u["filled_cells"] += 1
                    extra.append((u, v))
            if not any(v for h, v in ident.items() if h != standard[0]) and not values and not extra:
                continue
            tag = ident.get(tag_head, "")
            for u, v in extra:
                if len(u["samples"]) < 3:
                    u["samples"].append({"tag": tag or f"row {r}", "value": v})
            if not DE.is_real_tag(tag):
                out["untagged"].append({"row": r, "tag": tag, "values": len(values)})
                continue
            records.append({"row": r, "tag": tag, "tag_key": C.tag_key(tag), "values": values,
                            "standard": {h: ident.get(h, "") for h in standard if h != standard[0]}})
    finally:
        wb.close()

    # one instrument per tag: identical rows merge, differing rows block the import
    groups: "OrderedDict[str, list]" = OrderedDict()
    for x in records:
        groups.setdefault(x["tag_key"], []).append(x)
    instruments, identical, conflicting = [], 0, 0
    for rows in groups.values():
        first = rows[0]
        differs = sorted({h for other in rows[1:] for part in ("standard", "values")
                          for h in set(first[part]) | set(other[part])
                          if h != tag_head and first[part].get(h) != other[part].get(h)}, key=t.headings.index)
        if differs:
            conflicting += 1
            out["duplicates"].append({"tag": first["tag"], "rows": [x["row"] for x in rows], "differs": [
                {"field": h, "values": [x["standard"].get(h, x["values"].get(h)) for x in rows]} for h in differs[:20]]})
        else:
            identical += len(rows) - 1
        instruments.append(first)
    if conflicting:
        out["errors"].append(f"{conflicting} tag(s) are on several rows that disagree. Correct the workbook so each tag has one "
                             "agreed row, then upload it again.")
    if not instruments:
        out["errors"].append("The worksheet holds no instrument with a valid TAG NUMBER.")

    review, populated, empty, mapped, filled = [], 0, 0, 0, 0
    coverage = {"complete": 0, "partial": 0, "pending": 0, "unmapped": 0}
    for x in instruments:
        name, measuring = x["standard"].get(name_head, ""), x["standard"].get(measuring_head, "")
        x["label"] = f"{name} - {measuring}" if name and measuring else name
        x["profile"] = match_profile(x["label"], t)[0] if name else None
        c = C.coverage(t, x["profile"], x["values"])
        coverage[c["status"]] += 1
        mapped, filled = mapped + c["mapped"], filled + c["filled"]
        populated += len(x["values"])
        empty += max(0, c["mapped"] - c["filled"])
        if not name:
            review.append(f"{x['tag']}: no INSTRUMENT NAME")
        elif not (DE.is_instrument_type(x["label"]) or is_control_valve(x["label"])):
            review.append(f"{x['tag']}: '{x['label']}' is not recognised as a physical instrument")
        if x["standard"].get(status_head, "").upper().startswith("DELETE"):
            review.append(f"{x['tag']}: STATUS is {x['standard'][status_head]}")
    if review:
        out["warnings"].append(f"{len(review)} record(s) to review against the eligibility rules (they are kept): "
                               + "; ".join(review[:8]) + ("; …" if len(review) > 8 else "") + ".")
    kind, owner = meta.get("kind"), meta.get("project")
    if owner and owner != project_id:
        out["errors"].append(f"This workbook was generated for project '{owner}', not for '{project_id}'.")
    if kind == "requisition":
        out["warnings"].append("This is a requisition sent to the process team, not a Master Process DB download: it may hold only "
                               "some instruments and columns.")
    if meta.get("template") and meta["template"] != t.version:
        out["warnings"].append("The file was made from another version of the Process DB template.")
    if converted:
        out["warnings"].append(f"The density column is headed kg/cm3: {converted} value(s) were converted to kg/m3 (x 1,000,000).")
    if refused:
        out["acknowledge"].append(f"{len(refused)} value(s) in the kg/cm3 density column are not possible kg/cm3 values and will not "
                                  f"be imported (row {', '.join(map(str, refused[:8]))}).")
    if identical:
        out["warnings"].append(f"{identical} row(s) repeat another row exactly and were merged.")
    lost = [u for u in unknown if u["filled_cells"]]
    for u in lost:
        out["acknowledge"].append(f"Column {u['column']} '{u['heading']}' is not a Process DB column: its {u['filled_cells']} filled "
                                  "cell(s) will not be imported.")
    with_data = [u for u in out["untagged"] if u["values"]]
    if with_data:
        out["acknowledge"].append(f"{len(with_data)} row(s) hold process values but no valid tag and will not be imported "
                                  f"(row {', '.join(str(u['row']) for u in with_data[:8])}).")
    uncalculated = _uncalculated(data, chosen, header_no)
    if uncalculated:
        out["acknowledge"].append(f"{len(uncalculated)} formula cell(s) have no saved result and will be blank "
                                  f"({', '.join(uncalculated[:10])}{'…' if len(uncalculated) > 10 else ''}). Open and save the file "
                                  "in Excel to keep them.")
    for u in unknown:
        u.pop("index")
    out["columns"] = {"recognised": len(known), "historical": historical, "missing_mandatory": missing_mandatory,
                      "missing_optional": missing_optional, "unknown": unknown, "duplicate": duplicate_headings}
    out["counts"] = {"records": len(records), "instruments": len(instruments), "identical_duplicates": identical,
                     "conflicting_duplicates": conflicting, "untagged": len(out["untagged"]), "populated_values": populated,
                     "empty_mapped_values": empty}
    out["coverage"] = {**coverage, "mapped": mapped, "filled": filled, "percent": round(100 * filled / mapped) if mapped else None}
    out["instruments"] = instruments
    out["duplicates"] = out["duplicates"][:_LIST]
    out["untagged"] = out["untagged"][:_LIST]
    return out


def review_of(found: dict, t: Template) -> dict:
    """The part of `inspect` the screen shows: instruments are summarised, not sent whole."""
    shown = [{"tag": x["tag"], "name": x["standard"].get(t.standard[7], ""), "measuring": x["standard"].get(t.standard[8], ""),
              "values": len(x["values"]), "row": x["row"]} for x in found["instruments"][:500]]
    return {**found, "instruments": shown, "instrument_total": len(found["instruments"])}
