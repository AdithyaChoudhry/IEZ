"""
Populate an uploaded coversheet template.

    MDL            -> document number, description        (what to generate)
    user input     -> revision, date, prepared/checked/approved by
    template       -> everything else: layout, logos, merges, formulas, protection, print setup

Only cells named by a CONFIRMED mapping are written, and only their value: cell styles, merges,
images, print settings and protection stay exactly as the template has them. The uploaded bytes are
never modified (a new workbook is built from a copy).

A cell that holds a formula is written only when the engineer mapped it (`explicit_mapping=True`, the
mapping screens): the formula of that one cell is replaced by the value. Automatic use of a template
(no engineer looking at the mapping) still refuses formula cells.
"""
from __future__ import annotations

import datetime as _dt
import io
import re
from typing import Optional

import openpyxl
from openpyxl.utils import range_boundaries

from .coversheet_template_analyzer import (FIELDS, FIELD_LABELS, NUMBER_PARTS, PART_LABELS, Sheet, TemplateError,
                                           _find_table, _rc, detect_date_format)
from .cover_colours import black_borders
from .coversheet_custom import anchor, clean_mappings
from .workbook_assembly import restore_template_fidelity


class FillError(Exception):
    """User-facing problem while populating the template."""


# ── date handling ────────────────────────────────────────────────────────────
_DATE_INPUTS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%y", "%d/%m/%y")


def parse_date(text) -> _dt.date:
    if isinstance(text, _dt.datetime):
        return text.date()
    if isinstance(text, _dt.date):
        return text
    s = str(text or "").strip()
    for fmt in _DATE_INPUTS:
        try:
            return _dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise FillError(f"'{s}' is not a valid date. Use the date picker or DD.MM.YYYY.")


def format_date(d: _dt.date, pattern: str) -> str:
    """Excel-style pattern (dd.mm.yyyy, dd-mmm-yy, ...) -> text."""
    out = pattern
    for tok, rep in (("yyyy", "%Y"), ("mmmm", "%B"), ("mmm", "%b"), ("yy", "%y"), ("mm", "%m"), ("dd", "%d")):
        out = re.sub(tok, rep, out, flags=re.I)
    out = out.replace("m", "%m") if "%" not in out and "m" in out else out
    return d.strftime(out)


def _date_pattern_for(ws, cell, sh: Sheet, table) -> tuple[str, bool]:
    """(pattern, is_native_date_cell). Learns from the target cell, then from sibling entries in its column."""
    pat = detect_date_format(cell)
    if pat:
        return pat, isinstance(cell.value, (_dt.datetime, _dt.date))
    if table:
        c = cell.column
        for rr in table["entry_rows"]:
            sib = ws.cell(*sh.anchor_of(rr, c))
            pat = detect_date_format(sib)
            if pat:
                return pat, isinstance(sib.value, (_dt.datetime, _dt.date))
    return "dd.mm.yyyy", False


# ── writing ──────────────────────────────────────────────────────────────────
def formula_text(value) -> Optional[str]:
    """The formula a cell value stands for (ordinary, array or data-table formula), else None."""
    if isinstance(value, str):
        return value if value.startswith("=") else None
    kind = type(value).__name__
    if kind == "ArrayFormula":
        return str(value.text or "=")
    return "=TABLE()" if kind == "DataTableFormula" else None


def _writable(ws, sh: Sheet, coord: str, replace_formula: bool = False):
    r, c = _rc(coord)
    ar, ac = sh.anchor_of(r, c)
    cell = ws.cell(ar, ac)
    if not replace_formula and formula_text(cell.value):
        raise FillError(f"Cell {cell.coordinate} contains a formula and cannot receive a value. "
                        "Choose a different cell in the field mapping.")
    return cell


def _typed(existing, text: str):
    """Keep numeric cells numeric (so number formats keep working); everything else is text."""
    if isinstance(existing, (int, float)) and not isinstance(existing, bool) and re.fullmatch(r"-?[1-9]\d{0,14}|0", text or ""):
        return int(text)
    return text


_PROJECT_NO = re.compile(r"\d{2}P\d{3}")                      # a WABAG project number such as 10P195


def split_for_boxes(number: str) -> Optional[dict]:
    """
    The values of the Job No. | Project | Doc. Code | Serial No. boxes, or None when the number cannot be placed safely.
    JOB-PROJECT-CODE-SERIAL fills all four. PROJECT-CODE-SERIAL (10P900-B0012-001) has no job number: that box is emptied.
    Any other number that starts with the project number (10P900-A0001-W-0001) would land in the wrong boxes: None.
    """
    from .mdl_parser import split_document_number
    parts = [p.strip() for p in str(number).strip().split("-")]
    if len(parts) == 3 and _PROJECT_NO.fullmatch(parts[0]) and re.fullmatch(r"[A-Z]{1,3}\d{2,4}", parts[1]) \
            and re.fullmatch(r"\d{3,4}", parts[2]):
        return {"job_no": "", "project_no": parts[0], "doc_code": parts[1], "serial_no": parts[2]}
    split = split_document_number(number)
    return None if split and _PROJECT_NO.fullmatch(split["job_no"]) else split


def confirmed_targets(field_map: dict) -> list[dict]:
    return [t for t in (field_map.get("targets") or []) if t.get("confirmed") and t.get("cell")]


def confirmed_parts(field_map: dict) -> dict:
    return {k: v for k, v in (field_map.get("parts") or {}).items() if v.get("confirmed") and v.get("cell")}


def validate_mapping(mapping: dict, values: dict) -> list[str]:
    """Problems that must stop generation (empty list = fine)."""
    problems = []
    for f in FIELDS:
        fm = (mapping or {}).get(f) or {}
        has_target = bool(confirmed_targets(fm)) or bool(confirmed_parts(fm))
        wanted = bool(str(values.get(f, "") or "").strip())
        if f in ("document_number", "document_description") and not has_target:
            problems.append(f"{FIELD_LABELS[f]}: no confirmed template cell. Review the field mapping.")
        elif wanted and not has_target and not fm.get("skipped"):
            problems.append(f"{FIELD_LABELS[f]}: no confirmed template cell. Confirm or skip this field.")
        elif has_target and f in ("revision", "date", "prepared_by", "checked_by", "approved_by") \
                and not wanted and not fm.get("skipped"):
            problems.append(f"{FIELD_LABELS[f]} is empty. Enter a value or skip this field.")
    return problems


def _check_conflicts(wb, sheet_name: str, mapping: dict, values: dict, custom: list[dict]) -> None:
    """Two different mappings must not write one cell (or one merged range): nothing wins by processing order."""
    taken: dict[tuple, list[str]] = {}
    sheets: dict = {}

    def claim(sheet, cell, label):
        names = taken.setdefault((sheet, anchor(sheets, wb, sheet, cell)), [])
        if label not in names:
            names.append(label)

    for f in FIELDS:
        fm = mapping.get(f) or {}
        if fm.get("skipped") or not str(values.get(f, "") or "").strip():
            continue
        for t in confirmed_targets(fm):
            claim(sheet_name, t["cell"], FIELD_LABELS[f])
        for key, part in confirmed_parts(fm).items():
            claim(sheet_name, part["cell"], f"{FIELD_LABELS[f]} - {PART_LABELS.get(key, key)}")
    for i, m in enumerate(custom):
        claim(m["sheet"], m["cell"], m["name"] if m["name"] not in [x["name"] for x in custom[:i]] else f"{m['name']} ({i + 1})")
    for (sheet, cell), names in taken.items():
        if len(names) > 1:
            raise FillError(f"Mapping conflict: {' and '.join(names)} are mapped to the same cell {cell} on sheet '{sheet}'. "
                            "Change or remove one of them.")


def fill_template(template_bytes: bytes, sheet_name: str, mapping: dict, values: dict,
                  clear_history: bool = True, *, custom: Optional[list] = None,
                  explicit_mapping: bool = False) -> tuple[bytes, list[str]]:
    """
    -> (xlsx bytes containing the populated coversheet sheet, warnings).
    `custom`: user-defined {"name", "sheet", "cell", "value"} mappings (always explicit).
    `explicit_mapping`: the engineer has the mapping on screen - mapped formula cells are replaced and clashes are refused.
    """
    problems = validate_mapping(mapping, values)
    if problems:
        raise FillError(" ".join(problems))
    try:
        wb = openpyxl.load_workbook(io.BytesIO(template_bytes))
    except Exception as exc:
        raise FillError("The uploaded template could not be opened as an Excel workbook.") from exc
    if sheet_name not in wb.sheetnames:
        raise FillError(f"Sheet '{sheet_name}' was not found in the template.")
    ws = wb[sheet_name]
    sh = Sheet(ws)
    table = _find_table(sh)
    warnings: list[str] = []
    written: set[tuple[int, int]] = set()
    try:
        custom = clean_mappings(custom, wb, sheet_name)
    except ValueError as exc:
        raise FillError(str(exc))
    if explicit_mapping or custom:
        _check_conflicts(wb, sheet_name, mapping, values, custom)

    def put(cell, value, note: bool = True):
        old = formula_text(cell.value)
        if old and note:
            warnings.append(f"{cell.parent.title}!{cell.coordinate} held the formula {old[:60]}: it is replaced by the mapped value.")
        try:
            cell.value = value
        except Exception:
            raise FillError(f"The value for {cell.coordinate} has characters that Excel cannot store.")
        if isinstance(value, str) and value.startswith("="):
            cell.data_type = "s"                             # what was typed is text, never a formula
        if cell.parent is ws:
            written.add((cell.row, cell.column))

    def target(coord):
        return _writable(ws, sh, coord, explicit_mapping)

    # document number: single cell(s) and/or the Job | Project | Code | Serial boxes
    fm = mapping["document_number"]
    number = str(values.get("document_number", "")).strip()
    if not number:
        raise FillError("The document number is missing - select a document from the MDL.")
    for t in confirmed_targets(fm):
        put(target(t["cell"]), number)
    parts = confirmed_parts(fm)
    if parts:
        split = split_for_boxes(number)
        if not split:
            raise FillError(
                f"The document number '{number}' does not follow JOB-PROJECT-CODE-SERIAL, but the template "
                "splits the number over separate boxes. Map the document number to a single cell instead.")
        for key in NUMBER_PARTS:
            if key in parts:                     # an empty part also replaces whatever the template had in the box
                cell = target(parts[key]["cell"])
                put(cell, _typed(cell.value, split[key]) or None)
        if not split["job_no"] and "job_no" in parts:
            warnings.append(f"The document number '{number}' has no job number: the Job No. box is left empty.")
        missing = [PART_LABELS[k] for k in NUMBER_PARTS if k not in parts]
        if missing:
            warnings.append("Not written (no confirmed box): " + ", ".join(missing))

    # description
    title = str(values.get("document_description", "")).strip()
    if not title:
        raise FillError("The document description is missing - select a document from the MDL.")
    for t in confirmed_targets(mapping["document_description"]):
        cell = target(t["cell"])
        if t.get("mode") == "after_label" and isinstance(cell.value, str) and not formula_text(cell.value):
            lines = cell.value.split("\n")
            keep = [lines[0]]
            for ln in lines[1:]:
                if ln.strip():
                    break
                keep.append(ln)
            put(cell, "\n".join(keep) + title if len(keep) > 1 else lines[0] + "\n" + title)
        else:
            put(cell, title)

    # user-entered fields
    for f in ("revision", "prepared_by", "checked_by", "approved_by"):
        fmap = mapping.get(f) or {}
        val = str(values.get(f, "") or "").strip()
        if fmap.get("skipped") or not val:
            continue
        for t in confirmed_targets(fmap):
            cell = target(t["cell"])
            put(cell, _typed(cell.value, val) if f == "revision" else val)

    fmap = mapping.get("date") or {}
    if values.get("date") and not fmap.get("skipped"):
        d = parse_date(values["date"])
        for t in confirmed_targets(fmap):
            cell = target(t["cell"])
            pattern, native = _date_pattern_for(ws, cell, sh, table)
            if native or (formula_text(cell.value) and detect_date_format(cell)):      # a date-formatted formula cell gets a date
                put(cell, _dt.datetime(d.year, d.month, d.day))
                if cell.number_format in ("General", "@"):
                    cell.number_format = pattern
            else:
                put(cell, format_date(d, pattern))

    # the revision history of the template belongs to the template's own document: clear it
    if clear_history and table and table["entry_rows"]:
        target_rows = {r for (r, _c) in written}
        cols = list(table["columns"].values()) + ([table["desc_col"]] if table["desc_col"] else [])
        for rr in table["entry_rows"]:
            if rr in target_rows:
                continue
            for c in cols:
                ar, ac = sh.anchor_of(rr, c)
                cell = ws.cell(ar, ac)
                if cell.value not in (None, "") and not (isinstance(cell.value, str) and cell.value.startswith("=")):
                    cell.value = None
        # description of the new (written) row would still show the old document's text: leave it, it is
        # not one of the fields iEZ fills, but tell the engineer.
        if table["desc_col"]:
            r_new = table["entry_rows"][0]
            old = ws.cell(*sh.anchor_of(r_new, table["desc_col"])).value
            if old:
                warnings.append(f"The revision description '{old}' is a template value and was kept - edit it in the Excel file if needed.")

    # user-defined mappings last: a value the engineer entered is never cleared with the template's history
    sheets = {sheet_name: sh}
    for m in custom:
        other = wb[m["sheet"]]
        if m["sheet"] not in sheets:
            sheets[m["sheet"]] = Sheet(other)
        cell = _writable(other, sheets[m["sheet"]], m["cell"], True)
        put(cell, _typed(cell.value, m["value"]))
        area = other.print_area
        if area and not _inside(area, cell.row, cell.column):
            warnings.append(f"{m['name']}: {m['sheet']}!{cell.coordinate} is outside the print area, so it is not printed or previewed.")

    # formulas that read cells we changed can only be recalculated by Excel
    changed = {openpyxl.utils.get_column_letter(c) + str(r) for (r, c) in written}
    deps = _formulas_reading(ws, changed)
    if deps:
        warnings.append("Formulas in " + ", ".join(sorted(deps)[:6]) + " depend on filled cells; Excel recalculates them when the file is opened.")

    keep = [ws.title] + [s.title for s in wb.worksheets if s.title != ws.title and s.title in {m["sheet"] for m in custom}]
    keep_all = any(_references_other_sheets(wb[n]) for n in keep)
    if not keep_all:
        for other in list(wb.worksheets):
            if other.title not in keep:
                wb.remove(other)
        for name in list(wb.defined_names.keys()):
            dn = wb.defined_names[name]
            if dn.attr_text and "!" in dn.attr_text and not any(n in dn.attr_text for n in keep):
                del wb.defined_names[name]
    else:
        warnings.append("The coversheet formulas use other sheets, so the whole workbook was kept.")
    if len(keep) > 1:
        warnings.append(f"The file also holds {', '.join(keep[1:])}, because custom mappings write there.")
    wb.active = wb.worksheets.index(ws)
    for s in wb.worksheets:
        s.sheet_view.tabSelected = s.title == ws.title
    wb.calculation.fullCalcOnLoad = True

    black_borders(ws)                                        # every cover sheet line is black
    buf = io.BytesIO()
    wb.save(buf)
    out = restore_template_fidelity(buf.getvalue(), template_bytes, keep)
    return out, warnings


def _formulas_reading(ws, changed: set[str]) -> set[str]:
    hits = set()
    for row in ws.iter_rows():
        for cl in row:
            v = cl.value
            if isinstance(v, str) and v.startswith("="):
                refs = set(re.findall(r"\$?([A-Z]{1,3})\$?(\d+)", v))
                if any(f"{a}{b}" in changed for a, b in refs):
                    hits.add(cl.coordinate)
    return hits


def _inside(area: str, row: int, col: int) -> bool:
    for part in str(area).split(","):
        c1, r1, c2, r2 = range_boundaries(part.split("!")[-1].replace("$", ""))
        if (r1 or 1) <= row <= (r2 or row) and (c1 or 1) <= col <= (c2 or col):
            return True
    return False


def _references_other_sheets(ws) -> bool:
    for row in ws.iter_rows():
        for cl in row:
            v = cl.value
            if isinstance(v, str) and v.startswith("=") and "!" in v:
                return True
    return False
