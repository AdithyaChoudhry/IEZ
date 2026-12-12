"""
generators.py
Core generation functions for each of the 5 modules.
All functions return (output_bytes, filename, error_message).
  - output_bytes: bytes of the generated Excel file (or None on error)
  - filename:     suggested download filename  (or None on error)
  - error_message: None on success, string description on failure
"""

import io
import copy
import re
from datetime import datetime
import json
import zipfile
import pandas as pd
import openpyxl
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter, column_index_from_string
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side

from utils.file_handler import workbook_to_bytes, dataframe_to_bytes, revised_tag_column
from utils.fast_style import apply as fast_style
from utils.list_format import format_list_sheet
from utils.list_missing import fill_tba, restore_na_text
from utils.iodb_headers import is_r4, key as header_key

# Shared cell style applied to all output cells in list generators
_LIST_ALIGNMENT = Alignment(horizontal='center', vertical='center', wrap_text=True)
_LIST_FONT = Font(name='Calibri', size=14)
_HEADER_FONT = Font(name='Calibri', size=14, bold=True)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Instrument List Generator
# ─────────────────────────────────────────────────────────────────────────────

BLANK_FILTER_TOKEN = "(blank)"


def _apply_column_filters(df: pd.DataFrame, filters: dict | None) -> pd.DataFrame:
    """
    Keep rows whose value in each filtered column is one of the allowed values.
    "(blank)" among the allowed values also keeps empty cells. Applied to the whole IODB
    frame (not just the output columns); the IODB data itself is never changed.
    """
    if not filters:
        return df
    for col, allowed in filters.items():
        if col not in df.columns or not allowed:
            continue
        allowed_text = [str(v) for v in allowed]
        text = df[col].astype(str)
        mask = text.isin(allowed_text)
        if BLANK_FILTER_TOKEN in allowed_text:
            mask = mask | df[col].isna() | (text.str.strip() == "")
        df = df[mask]
    return df


def prepare_list_rows(df: pd.DataFrame, selected_columns: list, filters: dict | None, written: pd.DataFrame | None = None):
    """
    The rows and columns of an Instrument List / I/O List, used by the generators and by the Missing Data Review alike.
    -> (filtered IODB rows with all columns, the output table, error). Both keep the IODB's row index.
    """
    available = [c for c in dict.fromkeys(selected_columns) if c in df.columns]
    if not available:
        return None, None, "None of the selected columns were found in the IODB file."
    filtered = _apply_column_filters(df, filters)
    result = restore_na_text(filtered[available].copy(), written)
    if result.empty:
        return None, None, "No rows remain after applying filters."
    return filtered, result, None


def generate_instrument_list(
    df: pd.DataFrame,
    selected_columns: list[str],
    filters: dict | None = None,
    template_wb: openpyxl.Workbook | None = None,
    layout_report: dict | None = None,
    tba_columns: list[str] | None = None,
    written: pd.DataFrame | None = None,
) -> tuple[bytes | None, str | None, str | None]:
    """
    Extract selected columns from the IODB DataFrame and produce a formatted Excel file.
    The list sheet is formatted for A3 landscape printing (utils.list_format); `layout_report` receives that layout's figures.
    Optional `filters` dict: {column_name: [allowed_values]} applied before output.
    Optional `template_wb`: if provided, the filtered data is appended as a new sheet
    named 'Instrument List' at the end of the template workbook.
    """
    try:
        _, result, err = prepare_list_rows(df, selected_columns, filters, written)
        if err:
            return None, None, err
        result, filled, err = fill_tba(result, tba_columns, selected_columns)
        if err:
            return None, None, err
        if layout_report is not None:
            layout_report["tba_cells"] = filled

        def _format(ws):
            figures = format_list_sheet(ws, rows=len(result) + 1, cols=len(result.columns))
            if layout_report is not None:
                layout_report.update(figures)

        if template_wb is not None:
            out_bytes = _append_sheet_to_workbook(result, template_wb, "Instrument List",
                                                  before_save=lambda wb: _format(wb["Instrument List"]))
        else:
            out_bytes = _build_formatted_list(result, "Sheet1", finish=_format)
        return out_bytes, "Instrument List.xlsx", None
    except Exception as e:
        return None, None, f"Instrument List generation failed: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# 2. I/O List Generator
# ─────────────────────────────────────────────────────────────────────────────

def generate_io_list(
    df: pd.DataFrame,
    selected_columns: list[str],
    filters: dict | None = None,
    template_wb: openpyxl.Workbook | None = None,
    output_mode: str = "WITHOUT_SUMMARY",
    layout_report: dict | None = None,
    tba_columns: list[str] | None = None,
    written: pd.DataFrame | None = None,
) -> tuple[bytes | None, str | None, str | None]:
    """
    Same logic as Instrument List but outputs IO_List.xlsx. The appended 'IO List' sheet is set up to print on A3 landscape, all
    columns on one page width (utils.io_list_print); `layout_report` receives that layout's figures.
    Optional `filters` dict: {column_name: [allowed_values]} applied before output.
    Optional `template_wb`: if provided, the filtered data is appended as a new sheet
    named 'IO List' at the end of the template workbook; every template sheet is kept.

    `output_mode` (utils.workbook_assembly): "WITHOUT_SUMMARY" -> template sheets + IO List;
    "WITH_SUMMARY" -> template sheets + IO List + IO Summary (counts of the same filtered rows).
    A stale 'IO Summary' sheet inside the template is never carried into a WITHOUT_SUMMARY output.
    """
    from utils.workbook_assembly import WITH_SUMMARY, IO_SUMMARY_SHEET, normalize_mode, drop_sheet
    try:
        mode = normalize_mode(output_mode)
        filtered, result, err = prepare_list_rows(df, selected_columns, filters, written)
        if err:
            return None, None, err
        result, filled, err = fill_tba(result, tba_columns, selected_columns)      # output values only: `filtered` stays as read
        if err:
            return None, None, err
        if layout_report is not None:
            layout_report["tba_cells"] = filled

        def _format(ws):
            figures = format_list_sheet(ws, rows=len(result) + 1, cols=len(result.columns))
            if layout_report is not None:
                layout_report.update(figures)

        def _summary_step(wb):
            if template_wb is not None:
                _format(wb["IO List"])
            if mode == WITH_SUMMARY:
                from utils.io_summary import build_io_summary, append_io_summary_sheet
                append_io_summary_sheet(wb, build_io_summary(filtered), classified_only=True)
            else:
                drop_sheet(wb, IO_SUMMARY_SHEET)

        if template_wb is not None:
            out_bytes = _append_sheet_to_workbook(result, template_wb, "IO List", before_save=_summary_step)
        else:
            out_bytes = _build_formatted_list(result, "Sheet1", finish=_format)
            if mode == WITH_SUMMARY:
                wb = openpyxl.load_workbook(io.BytesIO(out_bytes))
                _summary_step(wb)
                buf = io.BytesIO()
                wb.save(buf)
                out_bytes = buf.getvalue()
        return out_bytes, "IO_List.xlsx", None
    except Exception as e:
        return None, None, f"I/O List generation failed: {e}"


def _append_sheet_to_workbook(
    df: pd.DataFrame,
    wb: openpyxl.Workbook,
    sheet_name: str,
    before_save=None,
) -> bytes:
    """
    Append `df` as a formatted sheet at the end of an existing openpyxl Workbook.
    If a sheet with `sheet_name` already exists it is removed first to avoid duplicates.
    Returns raw xlsx bytes of the modified workbook.
    """
    if sheet_name in wb.sheetnames:
        del wb[sheet_name]
    ws = wb.create_sheet(title=sheet_name)

    headers = list(df.columns)
    col_widths: dict[int, int] = {}

    # Write header row
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = _HEADER_FONT
        cell.alignment = _LIST_ALIGNMENT
        line_len = max((len(line) for line in str(header).split('\n')), default=0)
        col_widths[col_idx] = max(col_widths.get(col_idx, 0), line_len)

    # Write data rows
    for row_idx, (_, row_data) in enumerate(df.iterrows(), start=2):
        for col_idx, col_name in enumerate(headers, start=1):
            val = row_data[col_name]
            if pd.isna(val) if not isinstance(val, str) else False:
                val = None
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = _LIST_FONT
            cell.alignment = _LIST_ALIGNMENT
            if val is not None:
                line_len = max((len(line) for line in str(val).split('\n')), default=0)
                col_widths[col_idx] = max(col_widths.get(col_idx, 0), line_len)

    # Auto-fit column widths
    for col_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(width + 4, 10), 60)

    if before_save is not None:
        before_save(wb)          # optional last step (e.g. the I/O Summary sheet) before serialising

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.read()


def _build_formatted_list(df: pd.DataFrame, sheet_name: str, finish=None) -> bytes:
    """
    Write a DataFrame to an Excel workbook with:
      - Calibri 14 font on every cell (bold for header row)
    `finish(worksheet)` then applies the column widths, row heights, alignment, borders and print setup.
    Returns raw bytes of the xlsx file.
    """
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        wb = writer.book
        ws = wb[sheet_name]

        # Track max width per column for auto-fit
        col_widths: dict[int, int] = {}

        for row_idx, row in enumerate(ws.iter_rows(), start=1):
            is_header = row_idx == 1
            for cell in row:
                cell.alignment = _LIST_ALIGNMENT
                cell.font = _HEADER_FONT if is_header else _LIST_FONT

                # Measure display length (handle multi-line cell values)
                if cell.value is not None:
                    val_str = str(cell.value)
                    # For wrapped text, use longest line
                    line_len = max((len(line) for line in val_str.split('\n')), default=0)
                else:
                    line_len = 0
                col_widths[cell.column] = max(col_widths.get(cell.column, 0), line_len)

        # Apply column widths (cap between 10 and 60 chars)
        for col_idx, width in col_widths.items():
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(width + 4, 10), 60)

        if finish is not None:
            finish(ws)

    buf.seek(0)
    return buf.read()


# ─────────────────────────────────────────────────────────────────────────────
# 3. Data Sheet Generator
# ─────────────────────────────────────────────────────────────────────────────

# Values in datasheet value cells that are considered "empty placeholders".
# ONLY these are replaced; anything else ("NA", "VTS", numbers, etc.) is preserved.
_PLACEHOLDER_VALUES = {"refer annexure 1", "refer annexure1", "annexure 1", "", None}


def generate_datasheets(
    df: pd.DataFrame,
    template_wb: openpyxl.Workbook,
    tag_column: str,
    selected_tags: list[str],
    progress_callback=None,
) -> tuple[list[tuple[bytes, str]] | None, str | None]:
    """
    For each selected tag, copy the entire template workbook, then perform
    layout-aware field mapping on the 'Annexure' sheet:

      1. Scan EVERY cell in the sheet.
      2. If the cell text matches an IODB column name (case-insensitive, with
         fuzzy fallback), look rightward in the same row (up to 5 cells).
      3. Write the IODB value into the first rightward cell whose current value
         is a placeholder (None, empty, or "Refer Annexure 1").
      4. Never overwrite formulas, "NA", "VTS", or any other meaningful text.
      5. Write "TBA" when the IODB value is empty/NaN.

    Preserves all formatting, merged cells, and structure — only placeholder
    cells are touched.
    """
    try:
        # ───────────────────────────────────────────────────────────────────────
        # Locate Annexure sheet (case-insensitive, then partial match)
        # ───────────────────────────────────────────────────────────────────────
        ANNEXURE_SHEET = next(
            (s for s in template_wb.sheetnames if s.strip().lower() == "annexure"),
            None,
        )
        # Also accept "Annexure 1- NEW WWTP", "Annexure 1", etc.
        if ANNEXURE_SHEET is None:
            ANNEXURE_SHEET = next(
                (s for s in template_wb.sheetnames if "annexure" in s.strip().lower()),
                None,
            )
        if ANNEXURE_SHEET is None:
            return None, (
                f"Template does not contain a sheet named 'Annexure'. "
                f"Found sheets: {template_wb.sheetnames}"
            )

        if tag_column not in df.columns:
            return None, f"Tag column '{tag_column}' not found in IODB."

        # ───────────────────────────────────────────────────────────────────────
        # Build normalised IODB column index for fast lookup
        # ───────────────────────────────────────────────────────────────────────
        # Map: normalised_col_name -> original column name (preserves case for df access)
        iodb_col_norm: dict[str, str] = {
            str(c).strip().lower(): str(c) for c in df.columns
        }
        iodb_col_names_norm = list(iodb_col_norm.keys())

        # ───────────────────────────────────────────────────────────────────────
        # Pre-scan template sheet ONCE to build a label-position map.
        # For each cell that contains text matching an IODB column:
        #   label_map[norm_label] = (row, col_of_label_cell)
        # We defer finding the target write-cell to fill-time so we can
        # respect per-tag placeholder state.
        # ───────────────────────────────────────────────────────────────────────
        tmpl_ws = template_wb[ANNEXURE_SHEET]
        # label_map: norm_label -> (row, label_col)
        label_map: dict[str, tuple[int, int]] = {}
        for t_row in tmpl_ws.iter_rows():
            for t_cell in t_row:
                if t_cell.value is None:
                    continue
                norm = str(t_cell.value).strip().lower()
                if not norm:
                    continue
                # Exact match
                if norm in iodb_col_norm:
                    label_map[norm] = (t_cell.row, t_cell.column)
                else:
                    # Fuzzy: check if template label contains or is contained
                    # by an IODB column name (handles "Line Size (NB)" vs "Line size")
                    for iodb_norm in iodb_col_names_norm:
                        if (iodb_norm in norm or norm in iodb_norm) and len(norm) >= 3:
                            if norm not in label_map:
                                label_map[norm] = (t_cell.row, t_cell.column)
                            break

        results: list[tuple[bytes, str]] = []
        total = len(selected_tags)

        for idx, tag in enumerate(selected_tags):
            if progress_callback:
                progress_callback(idx, total)

            # Find IODB row for this tag
            mask = df[tag_column].astype(str).str.strip() == str(tag).strip()
            if not mask.any():
                continue
            row_data = df[mask].iloc[0].to_dict()

            # Build normalised lookup {norm_col -> value}
            iodb_values: dict[str, object] = {}
            for col, val in row_data.items():
                norm_key = str(col).strip().lower()
                if val is None or (isinstance(val, float) and pd.isna(val)):
                    iodb_values[norm_key] = "TBA"
                else:
                    iodb_values[norm_key] = val

            # Deep-copy workbook so every tag gets pristine formatting
            new_wb = _copy_workbook(template_wb)
            ws = new_wb[ANNEXURE_SHEET]

            # ────────────────────────────────────────────────
            # Spatial fill: for each matched label cell,
            # scan rightward for a placeholder and write the IODB value.
            # ────────────────────────────────────────────────
            _spatial_fill(ws, label_map, iodb_values, iodb_col_norm)

            out_bytes = workbook_to_bytes(new_wb)
            safe_tag = re.sub(r'[\\/*?:\[\]]', '_', str(tag))
            filename = f"Datasheet_{safe_tag}.xlsx"
            results.append((out_bytes, filename))

        if progress_callback:
            progress_callback(total, total)

        return results, None

    except Exception as e:
        return None, f"Datasheet generation failed: {e}"


def _is_placeholder(value) -> bool:
    """
    Return True if a cell value is a placeholder that may be overwritten.
    Placeholders: None, empty string, or any string that contains
    'refer annexure' (case-insensitive).
    Any other value — 'NA', 'VTS', a number, a formula — is preserved.
    """
    if value is None:
        return True
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "":
            return True
        if "refer annexure" in stripped.lower() or stripped.lower() == "annexure 1":
            return True
    return False


def _spatial_fill(
    ws,
    label_map: dict[str, tuple[int, int]],
    iodb_values: dict[str, object],
    iodb_col_norm: dict[str, str],
    max_right_search: int = 5,
):
    """
    Fill worksheet by spatial label-to-value mapping.

    For each (norm_label -> (row, label_col)) in label_map:
      1. Resolve which IODB column this label corresponds to.
      2. Get the IODB value for this tag.
      3. Scan cells to the RIGHT (same row) for the first placeholder.
      4. Write the value there.  Never overwrite formulas or meaningful content.
    """
    for norm_label, (r, label_col) in label_map.items():
        # Resolve IODB value for this label
        iodb_value = None
        if norm_label in iodb_values:
            iodb_value = iodb_values[norm_label]
        else:
            # Try fuzzy resolution: find the best-matching IODB column
            for iodb_norm, orig_col in iodb_col_norm.items():
                if (iodb_norm in norm_label or norm_label in iodb_norm) and len(norm_label) >= 3:
                    raw = iodb_values.get(iodb_norm)
                    if raw is not None:
                        iodb_value = raw
                    break

        if iodb_value is None:
            # No IODB column matched this label at all — do nothing
            continue

        # Search rightward for a placeholder cell to write into
        for offset in range(1, max_right_search + 1):
            target = ws.cell(row=r, column=label_col + offset)
            # Skip read-only merged-cell slaves (non-top-left cells in a merge)
            if target.__class__.__name__ == "MergedCell":
                continue
            # Never touch formula cells
            if isinstance(target.value, str) and target.value.startswith("="):
                break  # formula encountered — stop scanning right
            if _is_placeholder(target.value):
                target.value = iodb_value
                break  # wrote successfully — move on to next label


# ─────────────────────────────────────────────────────────────────────────────
# 4. Cable Schedule Generator
# ─────────────────────────────────────────────────────────────────────────────

# The target sheet inside the cable schedule template
CABLE_SCHEDULE_SHEET = "Cable Schedule -INST"

# Header row index (1-based) inside the cable schedule template
CABLE_SCHEDULE_HEADER_ROW = 7
# First data row (1-based)
CABLE_SCHEDULE_FIRST_DATA_ROW = 9
# Rows per tag in the template (the reference shows 3 rows per tag entry)
ROWS_PER_TAG = 3
# Max tags per JB section (kept for reference; no longer enforced)
MAX_TAGS_PER_JB = 12

# Cable Schedule cell formatting (Arial 12, centered, wrap)
_CS_FONT      = Font(name='Arial', size=12)
_CS_FONT_BOLD = Font(name='Arial', size=12, bold=True)
_CS_ALIGN     = Alignment(horizontal='center', vertical='center', wrap_text=True)

# Explicit IODB-column-name → template-header-name aliases.
# These are checked BEFORE fuzzy matching so that partial-string ambiguity
# (e.g. template "TAG" being a substring of IODB "TAG NO") cannot cause
# wrong column assignments.  Keys and values are lower-cased for comparison.
_CS_IODB_TO_TEMPLATE_ALIASES: dict[str, str] = {
    "tag no":                "tag number",
    "tag number":            "tag number",
    "junction box":          "junction box no.",
    "jb":                    "junction box no.",
    "signal i/o type":       "signal type",
    "signal type":           "signal type",
    "inst range":            "instrument range",
    "instrument range":      "instrument range",
    "calibration range":     "calibration range",
    "cable tag no":          "cable tag no.",
    "cable tag number":      "cable tag no.",
}


def _adjust_formula_row(formula: str, src_row: int, dst_row: int) -> str:
    """
    When copying a formula from src_row to dst_row, adjust every *relative*
    row reference by the offset (dst_row - src_row).

    Rules (standard Excel copy-paste semantics):
      A9   / $A9   → row is relative  → shift by offset
      A$9  / $A$9  → row is absolute  → leave unchanged
    """
    if not isinstance(formula, str) or not formula.startswith('=') or dst_row == src_row:
        return formula
    offset = dst_row - src_row

    def _sub(m):
        col_tok  = m.group(1)   # e.g. "A" or "$A"
        abs_mark = m.group(2)   # "$" → absolute row, "" → relative row
        row_n    = int(m.group(3))
        if abs_mark:            # absolute row – leave as-is
            return m.group(0)
        return f'{col_tok}{row_n + offset}'

    return re.sub(r'(\$?[A-Za-z]+)(\$?)(\d+)', _sub, formula)


def _find_cs_sheet(template_wb) -> str | None:
    """Return the Cable Schedule sheet name; fuzzy-matches if exact name is missing."""
    if CABLE_SCHEDULE_SHEET in template_wb.sheetnames:
        return CABLE_SCHEDULE_SHEET
    for s in template_wb.sheetnames:
        if 'cable schedule' in s.lower() and 'inst' in s.lower():
            return s
    for s in template_wb.sheetnames:
        if 'cable' in s.lower():
            return s
    return None


_CS_CONSTANT_FORMULA = re.compile(r"=\s*[-+]?[\d.\s+\-*/()]+")   # no cell reference: a sample value, not a formula


def _cs_main_key(value) -> str:
    """Identity of a physical main cable: its MAIN CABLE TAG (case / spacing insensitive); '' when there is none."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return ""
    t = re.sub(r"\s+", " ", str(value)).strip().upper()
    return "" if t in ("", "NAN", "-", "--", "NA", "N/A", "TBA", "NONE") else t


def _cs_remark(value):
    """Remarks exactly as in the IODB: text kept (line breaks included), numbers kept as numbers, empty -> None."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _cs_special_columns(header_map: dict, col_match: dict, df, rows) -> dict:
    """Template columns that are not filled 'as is': Remarks and MAIN CABLE LENGTH, their IODB sources, the IODB column
    that identifies a main cable, and the main cables of `rows` whose type / length differ between rows (conflicts)."""
    from utils.cable_summary import normalize_cable_description, parse_length
    k = lambda t: re.sub(r"[^a-z0-9]", "", str(t).lower())
    inv = {}
    for src, col in col_match.items():
        inv.setdefault(col, src)
    remarks_col = next((c for c, t in header_map.items() if k(t) == "remarks"), None)
    main_len_col = next((c for c, t in header_map.items() if k(t).startswith("maincablelength")), None)
    main_tag_col = next((c for c, t in header_map.items() if k(t).startswith("maincabletag")), None)
    main_type_col = next((c for c, t in header_map.items() if k(t).startswith("maincabletype")), None)
    iodb_key = {k(c): c for c in df.columns}
    find = lambda pre: next((c for kk, c in iodb_key.items() if kk.startswith(pre)), None)
    main_tag_src = inv.get(main_tag_col) or find("maincabletag")
    main_type_src = inv.get(main_type_col) or find("maincabletype")
    main_len_src = inv.get(main_len_col) or find("maincablelength")
    out = {"remarks_col": remarks_col, "remarks_src": inv.get(remarks_col), "main_len_col": main_len_col,
           "main_tag_src": main_tag_src, "conflicts": set(), "warnings": []}
    if remarks_col and not out["remarks_src"]:
        out["warnings"].append("The IODB has no Remarks column: the Remarks column of the Cable Schedule is left blank.")
    if main_tag_src and main_len_src:
        seen: dict[str, set] = {}
        for tag, typ, length in zip(rows[main_tag_src], rows[main_type_src] if main_type_src else [None] * len(rows), rows[main_len_src]):
            key_ = _cs_main_key(tag)
            if not key_:
                continue
            val, status = parse_length(length)
            if status == "ok":
                seen.setdefault(key_, set()).add((normalize_cable_description(typ), val))
        out["conflicts"] = {t for t, v in seen.items() if len(v) > 1}
        for t in sorted(out["conflicts"])[:20]:
            vals = "; ".join(f"{ty or 'no type'} {ln} m" for ty, ln in sorted(seen[t], key=str))
            out["warnings"].append(f"Conflicting lengths were found for the same main cable {t} ({vals}). Please review the "
                                   "source engineering data - every row keeps its own value and the cable is not counted in the Cable Summary.")
    return out


HEADER_ROWS_V3 = 6              # rows of the approved V3 document header (the engineering tables start below them)


def generate_cable_schedule(
    df: pd.DataFrame,
    template_wb: openpyxl.Workbook,
    jb_column: str = "JUNCTION BOX",
    tag_column: str = "TAG NO",
    progress_callback=None,
    template_bytes: bytes = None,
    iodb_bytes: bytes = None,
    output_mode: str = "WITH_SUMMARY",
    extra_sheets: list | None = None,
    extra_report: dict | None = None,
    terminals=None,                       # utils.io_terminals.Matcher: terminal details for the extra sheets
    scope=None,                           # utils.cable_scope.Scope: `df` is already filtered; the cable source is filtered here
    include_schedule: bool = True,
    selected_jbs: list | None = None,
    header_meta: dict | None = None,
) -> tuple[bytes | None, str | None, str | None]:
    """
    Generate a Cable Schedule from IODB data using the uploaded template.

    `header_meta` (optional): the RESOLVED document metadata {project, client, doc_no, pmc, date, location, revision}. With it every generated
    worksheet (INST, MCC DI, MCC DO, VFD, MOV, LCP, CABLE SUMMARY) gets the approved V3 header (utils.cable_header_v3) in rows 1-6; the
    engineering tables below are not touched. Without it the earlier COVERSHEET-driven header is applied (callers that have no resolved metadata).

    `selected_jbs` (optional): only these junction boxes; every tag of each selected JB is written, consecutively
    and in IODB order. The finished sheets get the reference layout of utils.cable_schedule_layout.

    `extra_sheets` (optional, default None = exactly the behaviour before it existed): keys of the additional
    MCC DI / MCC DO / VFD / MOV / LCP sheets (utils.cable_schedule_extra) added after the schedule sheet.
    `extra_report` is filled with their statistics and warnings.
    `include_schedule=False` (only with extra sheets): the Instrument Cable Schedule itself is not generated and
    its sheet is left out of the output.

    `output_mode` (utils.workbook_assembly): "WITHOUT_SUMMARY" -> every template sheet + the populated
    Cable Schedule; "WITH_SUMMARY" -> the same + CABLE SUMMARY as the last sheet. (Default WITH_SUMMARY keeps
    the behaviour before this option existed.) A CABLE SUMMARY sheet inside the template is the designated
    optional sheet: it is removed in WITHOUT_SUMMARY mode so no stale summary reaches the output.

    Logic:
    - Filters IODB rows where JUNCTION BOX has a non-blank value other than "-".
    - Sorts junction boxes AJB first, then DJB (other categories after), each ascending by JB number; instruments stay with their JB.
    - Groups by JB value; all tags for a JB are written consecutively.
    - For each tag, writes one 3-row block matching the template structure:
        * Copies the template prototype block (rows 9-11) cell by cell.
        * Formula cells are carried forward with row references adjusted for the
          new row position (e.g. row-9 formula with ref to "row 9" → adjusts to
          destination row so sequential counters like "06" → "07" work correctly).
        * Non-formula cells are filled from the matching IODB column via
          case-insensitive / fuzzy header matching.
        * Missing IODB values → "TBA".
    - All generated cells: Arial 12, center/center alignment, wrap-text.

    Args:
        df: IODB DataFrame
        template_wb: openpyxl Workbook (may be read-only) — used to read structure.
        jb_column: IODB column containing Junction Box numbers.
        tag_column: IODB column containing tag numbers.
        progress_callback: optional callable(current, total).
        template_bytes: raw bytes of template file; when supplied a fresh
            writable copy is built from it (preserving all template formatting).

    Returns:
        (bytes, "Cable_Schedule.xlsx", None) on success
        (None, None, error_string) on failure
    """
    try:
        if extra_sheets and not include_schedule:
            # extra sheets only: the schedule is not built, so its JB / tag columns are not needed. The page sends none
            # until "Load Columns" is used: the IODB's own columns are taken, as the extra sheets themselves do.
            from utils.cable_schedule_extra import resolve_columns
            _found = resolve_columns(list(df.columns))
            jb_column = jb_column or _found.get("jb_tag") or "JUNCTION BOX TAG NO."
            tag_column = tag_column or _found.get("tag_no") or "TAG NO"
            df = df.assign(**{c: None for c in (jb_column, tag_column) if c and c not in df.columns})
        # ── Locate cable schedule sheet ──────────────────────────────────────
        target_sheet = _find_cs_sheet(template_wb)
        if target_sheet is None:
            return None, None, (
                f"Could not find Cable Schedule sheet. "
                f"Available: {template_wb.sheetnames}"
            )
        tmpl_ws = template_wb[target_sheet]

        # ── Build header map: col_idx → normalised lower-case header text ────
        # Combines main header row (7) and sub-header row (8).
        header_map: dict[int, str] = {}
        for hr_off in range(2):
            for row in tmpl_ws.iter_rows(
                min_row=CABLE_SCHEDULE_HEADER_ROW + hr_off,
                max_row=CABLE_SCHEDULE_HEADER_ROW + hr_off,
            ):
                for col_idx, cell in enumerate(row, 1):
                    val = getattr(cell, 'value', None)
                    if val is not None and col_idx not in header_map:
                        txt = str(val).strip()
                        if txt:
                            header_map[col_idx] = txt.lower()

        # Reverse: normalised text → col_idx
        rev_hdr: dict[str, int] = {v: k for k, v in header_map.items()}

        # ── Match IODB columns → template column indices ──────────────────────
        # Priority order:
        #   1. Explicit alias table (_CS_IODB_TO_TEMPLATE_ALIASES)
        #   2. Exact normalised name match
        #   3. Fuzzy substring match (both directions)
        iodb_norm: dict[str, str] = {str(c).strip().lower(): str(c) for c in df.columns}
        r4 = is_r4(df.columns)
        col_match: dict[str, int] = {}  # iodb_col_original → template_col_idx
        for iodb_n, iodb_orig in iodb_norm.items():
            # 1) Explicit alias
            alias_target = _CS_IODB_TO_TEMPLATE_ALIASES.get(iodb_n)
            if alias_target and alias_target in rev_hdr:
                col_match[iodb_orig] = rev_hdr[alias_target]
                continue
            # 2) Exact match
            if iodb_n in rev_hdr:
                col_match[iodb_orig] = rev_hdr[iodb_n]
                continue
            if re.match(r"prev(ious)?\b", iodb_n):      # PREV TAG / PREV JUNCTION BOX never fill a current column
                continue
            # Format R4 differs from the template only in spacing / punctuation ("MAIN CABLE LENGTH (MTRS)")
            if r4:
                same = next((c for t, c in rev_hdr.items() if header_key(t) == header_key(iodb_n)), None)
                if same is not None:
                    col_match[iodb_orig] = same
                    continue
            # 3) Fuzzy: require the match string to be at least 4 chars and use
            #    word-boundary logic — the shorter token must be a complete word
            #    fragment to prevent "tag" matching "tag number" when "tag no" is
            #    the true target.
            for h_txt, h_col in rev_hdr.items():
                if len(iodb_n) < 4:
                    continue
                # Only match if the shorter string ends at a word boundary in
                # the longer string (avoids "tag" matching inside "tag number").
                shorter, longer = (iodb_n, h_txt) if len(iodb_n) <= len(h_txt) else (h_txt, iodb_n)
                # Accept only if shorter == longer (already handled above) OR
                # if shorter appears as a prefix of longer followed by space/end
                match_pos = longer.find(shorter)
                if match_pos == -1:
                    continue
                end_pos = match_pos + len(shorter)
                boundary_ok = (end_pos == len(longer)) or (longer[end_pos] in ' /_-.()')
                if boundary_ok:
                    if iodb_orig not in col_match:
                        col_match[iodb_orig] = h_col
                    break

        # ── Hard-override: ensure tag_column always maps to the "TAG NUMBER"
        #    column in the template.  Find it by scanning for any header cell
        #    whose text (normalised) contains both "tag" and "number" or matches
        #    the alias table for "tag number".
        tag_number_col_idx: int | None = None
        for h_txt, h_col in rev_hdr.items():
            if h_txt in ("tag number", "tag no.", "tag no"):
                tag_number_col_idx = h_col
                break
        if tag_number_col_idx is None:
            # Fallback: first header column whose text contains "tag" and
            # ("number" or "no")
            for h_txt, h_col in rev_hdr.items():
                if "tag" in h_txt and ("number" in h_txt or h_txt.endswith("no") or h_txt.endswith("no.")):
                    tag_number_col_idx = h_col
                    break
        if tag_number_col_idx is not None:
            col_match[tag_column] = tag_number_col_idx
        # ── the selected Junction Box column always fills the template's JB column (e.g. "JB TAG No.")
        for h_txt, h_col in rev_hdr.items():
            h_key = re.sub(r"[^a-z0-9]", "", h_txt)
            if h_key in ("jbtagno", "jbtagnumber", "jbno", "junctionboxno", "junctionbox", "junctionboxtagno"):
                if jb_column and jb_column in df.columns:
                    col_match[jb_column] = h_col
                break

        # ── Snapshot prototype block (template rows 9-11, ALL columns) ───────
        # proto[row_offset][col_idx] = cell_value_or_formula_string
        proto: dict[int, dict[int, object]] = {i: {} for i in range(ROWS_PER_TAG)}
        for row_off in range(ROWS_PER_TAG):
            src_r = CABLE_SCHEDULE_FIRST_DATA_ROW + row_off
            for row in tmpl_ws.iter_rows(min_row=src_r, max_row=src_r):
                for col_idx, cell in enumerate(row, 1):
                    val = getattr(cell, 'value', None)
                    if val is not None:
                        proto[row_off][col_idx] = val

        # ── Filter IODB: keep rows where JB has a real value (not "" or "-") ─
        jb_str  = df[jb_column].astype(str).str.strip()
        valid   = df[jb_column].notna() & (jb_str != "") & (jb_str != "-")
        if not valid.any() and not (extra_sheets and not include_schedule):
            return None, None, (
                f"No rows found in IODB where '{jb_column}' has a "
                f"value other than blank or '-'."
            )
        work_df = df[valid].copy()
        work_df[jb_column] = work_df[jb_column].astype(str).str.strip()
        if selected_jbs:
            wanted = {str(j).strip() for j in selected_jbs if str(j).strip()}
            missing = sorted(wanted - set(work_df[jb_column]))
            if missing:
                return None, None, f"Junction box(es) not found in the IODB: {', '.join(missing[:10])}."
            work_df = work_df[work_df[jb_column].isin(wanted)]

        # Order of the junction boxes: all AJB, then all DJB (other categories after), each in ascending JB number;
        # prefix-aware (20-AJB-01 / 30-DJB-01). Every instrument of a JB stays together in its IODB order (stable sort).
        from utils.cable_schedule_layout import jb_sort_key, jb_unparsed
        jb_names = list(dict.fromkeys(work_df[jb_column]))
        jb_rank = {name: i for i, name in enumerate(sorted(jb_names, key=jb_sort_key))}
        work_df = work_df.assign(_jb_rank=work_df[jb_column].map(jb_rank)).sort_values("_jb_rank", kind="mergesort").drop(columns=["_jb_rank"])
        jb_order_warnings = ([f"Junction box tag(s) {', '.join(jb_unparsed(jb_names)[:8])} could not be read as category + number; "
                              "they are listed after the AJB / DJB boxes in their given spelling."] if jb_unparsed(jb_names) else [])

        # ── Build output workbook ─────────────────────────────────────────────
        # Prefer: reload template_bytes in writable mode so the full template
        # layout (merged cells, column widths, header styles) is preserved.
        out_wb = None
        if template_bytes:
            for _opts in (
                dict(keep_vba=False, read_only=False, keep_links=False),
                dict(keep_vba=True,  read_only=False, keep_links=False),
            ):
                try:
                    out_wb = openpyxl.load_workbook(io.BytesIO(template_bytes), **_opts)
                    break
                except Exception:
                    continue

        if out_wb is None and not getattr(template_wb, 'read_only', True):
            # Template already loaded writable — deep-copy it
            try:
                out_wb = _copy_workbook(template_wb)
            except Exception:
                pass

        if out_wb is None:
            # Last resort: fresh workbook + reconstruct headers from prototype data
            out_wb = openpyxl.Workbook()
            out_ws_new = out_wb.active
            out_ws_new.title = target_sheet
            for h_off in range(CABLE_SCHEDULE_FIRST_DATA_ROW - 1):
                h_row = h_off + 1
                for row in tmpl_ws.iter_rows(min_row=h_row, max_row=h_row):
                    for cell in row:
                        if cell.value is not None:
                            oc = out_ws_new.cell(row=h_row, column=cell.column,
                                                 value=cell.value)
                            fast_style(oc, font=_CS_FONT_BOLD, alignment=_CS_ALIGN)

        out_ws = out_wb[target_sheet]

        # Clear all pre-existing data rows (≥ FIRST_DATA_ROW)
        for r_idx in range(CABLE_SCHEDULE_FIRST_DATA_ROW, out_ws.max_row + 1):
            for row in out_ws.iter_rows(min_row=r_idx, max_row=r_idx):
                for cell in row:
                    try:
                        cell.value = None
                    except Exception:
                        pass

        # ── Write data rows ───────────────────────────────────────────────────
        current_row  = CABLE_SCHEDULE_FIRST_DATA_ROW
        sl_no        = 1
        jb_order     = list(dict.fromkeys(work_df[jb_column]))  # preserves sort order, deduped
        total        = len(jb_order)
        seen_tags: dict[str, int] = {}   # tag_value → first output row (dedup log)
        block_jbs: list[str] = []        # junction box of every written entry, in output order (TB numbering)
        tag_warnings: list[str]   = []   # empty-TAG-NO warnings
        _cs = _cs_special_columns(header_map, col_match, df, work_df)
        cs_warnings: list[str] = list(_cs["warnings"]) + jb_order_warnings
        seen_main: set[str] = set()      # main cables whose length is already shown (one physical cable = one length)

        for jb_idx, jb_name in enumerate(jb_order):
            if progress_callback:
                progress_callback(jb_idx, total)

            tag_entries = work_df[work_df[jb_column] == jb_name].to_dict('records')

            for entry in tag_entries:
                main_key = _cs_main_key(entry.get(_cs["main_tag_src"])) if _cs["main_tag_src"] else ""
                # ── Validate TAG NO for this row ───────────────────────────
                raw_tag = entry.get(tag_column)
                if raw_tag is None or (not isinstance(raw_tag, str) and pd.isna(raw_tag)):
                    tag_warnings.append(
                        f"Row {current_row}: '{tag_column}' is empty in IODB — writing TBA."
                    )
                    raw_tag = "TBA"
                else:
                    raw_tag = str(raw_tag).strip()
                    if raw_tag in ("", "nan"):
                        tag_warnings.append(
                            f"Row {current_row}: '{tag_column}' is blank in IODB — writing TBA."
                        )
                        raw_tag = "TBA"
                    elif raw_tag in seen_tags:
                        tag_warnings.append(
                            f"Row {current_row}: duplicate TAG NO '{raw_tag}' "
                            f"(first seen at output row {seen_tags[raw_tag]})."
                        )
                if raw_tag != "TBA":
                    seen_tags.setdefault(raw_tag, current_row)

                # 1. Copy the prototype block (all 3 rows) with formula adjustment
                for row_off in range(ROWS_PER_TAG):
                    dst_r = current_row + row_off
                    src_r = CABLE_SCHEDULE_FIRST_DATA_ROW + row_off

                    for col_idx, proto_val in proto[row_off].items():
                        try:
                            c = out_ws.cell(row=dst_r, column=col_idx)
                            if isinstance(proto_val, str) and proto_val.startswith('='):
                                c.value = _adjust_formula_row(proto_val, src_r, dst_r)
                            else:
                                c.value = proto_val
                            fast_style(c, font=_CS_FONT, alignment=_CS_ALIGN)
                        except Exception:
                            continue

                # 2. Fill IODB values in main row (row_off=0); preserve formulas.
                #    TAG NO is written DIRECTLY from raw_tag (validated above) to
                #    guarantee 1:1 row-wise mapping — no carry-forward, no reuse.
                dst_main = current_row

                # Serial number in column A (if not a formula)
                try:
                    sn = out_ws.cell(row=dst_main, column=1)
                    if not (isinstance(sn.value, str) and sn.value.startswith('=')):
                        sn.value     = sl_no
                        fast_style(sn, font=_CS_FONT, alignment=_CS_ALIGN)
                except Exception:
                    pass

                for iodb_col, tmpl_col_idx in col_match.items():
                    try:
                        c = out_ws.cell(row=dst_main, column=tmpl_col_idx)
                        if isinstance(c.value, str) and c.value.startswith('=') and not _CS_CONSTANT_FORMULA.fullmatch(c.value):
                            continue  # keep formula (a constant one such as '=98+210' is template sample data: the IODB value replaces it)

                        # For TAG NO: always use raw_tag (already validated above)
                        if iodb_col == tag_column:
                            c.value = raw_tag
                        elif tmpl_col_idx == _cs["remarks_col"]:
                            # Remarks = the IODB value as it is; an empty source stays empty (never a placeholder)
                            c.value = _cs_remark(entry.get(iodb_col))
                        elif tmpl_col_idx == _cs["main_len_col"] and main_key and main_key not in _cs["conflicts"]:
                            # one physical main cable = one length: shown on its first row only
                            raw = entry.get(iodb_col)
                            if main_key in seen_main:
                                c.value = None
                            elif raw is None or (not isinstance(raw, str) and pd.isna(raw)) or str(raw).strip() in ("", "nan"):
                                c.value = "TBA"
                            else:
                                c.value = str(raw).strip() if isinstance(raw, str) else raw
                                seen_main.add(main_key)
                        else:
                            raw = entry.get(iodb_col)
                            if raw is None or (not isinstance(raw, str) and pd.isna(raw)):
                                c.value = "TBA"
                            elif str(raw).strip() in ("", "nan"):
                                c.value = "TBA"
                            else:
                                c.value = str(raw).strip() if isinstance(raw, str) else raw
                        fast_style(c, font=_CS_FONT, alignment=_CS_ALIGN)
                    except Exception:
                        continue

                if _cs["remarks_col"] and not _cs["remarks_src"]:
                    # no Remarks column in the IODB: the template's sample text is not carried into the output
                    for row_off in range(ROWS_PER_TAG):
                        _rc = out_ws.cell(row=current_row + row_off, column=_cs["remarks_col"])
                        if not isinstance(_rc, openpyxl.cell.cell.MergedCell):
                            _rc.value = None

                block_jbs.append(str(jb_name))
                sl_no      += 1
                current_row += ROWS_PER_TAG

        if progress_callback:
            progress_callback(total, total)
        # Compact tag blocks: detect blocks (main row contains TAG) and
        # move them upward so blocks are contiguous with no interleaving
        # empty rows. This preserves the 3-row-per-tag structure while
        # removing stray blank spacer rows introduced by some templates.
        try:
            # Find tag column index from header rows
            tag_col_idx = None
            for row in tmpl_ws.iter_rows(min_row=CABLE_SCHEDULE_HEADER_ROW, max_row=CABLE_SCHEDULE_HEADER_ROW + 1):
                for col_idx, cell in enumerate(row, 1):
                    val = getattr(cell, 'value', None)
                    if val and isinstance(val, str):
                        v = val.strip().lower()
                        if 'tag' in v and ('no' in v or 'number' in v):
                            tag_col_idx = col_idx
                            break
                if tag_col_idx:
                    break
            if tag_col_idx is None:
                tag_col_idx = 2

            # Detect block starts by scanning for non-empty tag cell
            block_starts: list[int] = []
            r = CABLE_SCHEDULE_FIRST_DATA_ROW
            last_row = out_ws.max_row
            while r <= last_row:
                tag_val = out_ws.cell(row=r, column=tag_col_idx).value
                if tag_val is not None and str(tag_val).strip() != '':
                    block_starts.append(r)
                    r += ROWS_PER_TAG
                else:
                    r += 1

            # Move blocks upward to eliminate gaps
            dest = CABLE_SCHEDULE_FIRST_DATA_ROW
            max_col = out_ws.max_column
            for src in block_starts:
                if src != dest:
                    for off in range(ROWS_PER_TAG):
                        for cidx in range(1, max_col + 1):
                            src_cell = out_ws.cell(row=src + off, column=cidx)
                            dst_cell = out_ws.cell(row=dest + off, column=cidx)
                            try:
                                dst_cell.value = src_cell.value
                                fast_style(dst_cell, font=_CS_FONT, alignment=_CS_ALIGN)
                            except Exception:
                                pass
                            try:
                                src_cell.value = None
                            except Exception:
                                pass
                dest += ROWS_PER_TAG
        except Exception:
            # non-fatal
            pass

        # ── Reference layout: red columns removed, 3-row entries, TB 1-2-3 per tag, combined ferrule ──
        if include_schedule:
            from utils.cable_schedule_layout import instrument_layout
            _layout = instrument_layout(out_ws, CABLE_SCHEDULE_HEADER_ROW, CABLE_SCHEDULE_FIRST_DATA_ROW, ROWS_PER_TAG,
                                        block_jbs=block_jbs)
            if extra_report is not None:
                extra_report["layout"] = _layout

        # ── Apply full-cell borders to the generated schedule sheet ONLY ───
        # (the template's other sheets - cover, document control, ... - stay exactly as supplied)
        thin = Side(border_style="thin", color="000000")
        full_border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for sheet in (out_ws,):
            max_r = sheet.max_row or 1
            max_c = sheet.max_column or 1
            for r in range(1, max_r + 1):
                for c in range(1, max_c + 1):
                    try:
                        cell = sheet.cell(row=r, column=c)
                        # preserve existing border where possible by overriding
                        fast_style(cell, border=full_border)
                    except Exception:
                        continue

        # ── optional MCC DI / MCC DO / VFD / MOV / LCP sheets (additive; nothing above is changed) ──
        redundant_rows: set = set()
        if extra_sheets:
            from utils.cable_schedule_extra import add_extra_sheets, redundant_main_cable_rows
            _report = add_extra_sheets(out_wb, df, list(extra_sheets), target_sheet, list(template_wb.sheetnames),
                                       terminals=terminals)
            redundant_rows = redundant_main_cable_rows(df, list(extra_sheets))
            if extra_report is not None:
                extra_report.update(_report)
        # ── document header (rows 1-6) on every schedule sheet ──
        _logo_sheets: set = set()
        _v3_results: dict = {}
        _v3_targets: dict = {}
        from openpyxl.utils import column_index_from_string as _ci
        import re as _re

        def _last_col(_ws, _fallback):
            _m = _re.search(r"\$([A-Z]+)\$\d+$", str(_ws.print_area or ""))
            return _ci(_m.group(1)) if _m else _fallback
        if header_meta is not None:
            # the approved V3 header, filled from the resolved metadata (nothing is read from the template's own cover)
            if include_schedule and target_sheet in out_wb.sheetnames:
                _ws = out_wb[target_sheet]
                _v3_targets[target_sheet] = ("INST", max((c.column for c in _ws[CABLE_SCHEDULE_HEADER_ROW] if c.value not in (None, "")),
                                                         default=_ws.max_column))
            for _st in (extra_report or {}).get("stats", []) if extra_sheets else []:
                if _st.get("sheet") in out_wb.sheetnames:
                    _w = out_wb[_st["sheet"]]
                    _v3_targets[_st["sheet"]] = (_st["label"], _last_col(_w, _w.max_column))
            if _v3_targets:
                from utils.cable_header_v3 import apply_headers
                _v3_results.update(apply_headers(out_wb, _v3_targets, header_meta))
                _logo_sheets = set(_v3_results) & ({target_sheet} if include_schedule else set())
                # one look for the table headings of every sheet (earlier standard-header work): the schedule's heading fill on the extra sheets
                if include_schedule and extra_sheets and target_sheet in out_wb.sheetnames:
                    from copy import copy as _copy
                    from utils.cable_schedule_extra import SHEETS as _XS
                    _f = out_wb[target_sheet][f"A{CABLE_SCHEDULE_HEADER_ROW}"].fill
                    if _f is not None and _f.fill_type:
                        for _st in (extra_report or {}).get("stats", []):
                            if _st.get("sheet") in _v3_results and _st["key"] in _XS:
                                for _r in _XS[_st["key"]]["hdr"]:
                                    for _c in range(1, _v3_targets[_st["sheet"]][1] + 1):
                                        out_wb[_st["sheet"]].cell(_r, _c).fill = _copy(_f)
        else:
            try:
                from utils.cable_schedule_header import apply_standard_headers
                from utils.cable_schedule_extra import SHEETS as _XS
                _hsheets = {}
                if include_schedule and target_sheet in out_wb.sheetnames:
                    _ws = out_wb[target_sheet]
                    _hl = max((c.column for c in _ws[CABLE_SCHEDULE_HEADER_ROW] if c.value not in (None, "")), default=_ws.max_column)
                    _hsheets[target_sheet] = ("INSTRUMENT CABLE SCHEDULE", _hl, None)
                for _st in (extra_report or {}).get("stats", []) if extra_sheets else []:
                    if _st.get("sheet") in out_wb.sheetnames:
                        _w = out_wb[_st["sheet"]]
                        _hsheets[_st["sheet"]] = (f"{_st['label']} CABLE SCHEDULE", _last_col(_w, _w.max_column), _XS[_st["key"]]["hdr"])
                if _hsheets:
                    _hres = apply_standard_headers(out_wb, _hsheets, fill_from=(target_sheet, f"A{CABLE_SCHEDULE_HEADER_ROW}") if include_schedule else None)
                    _logo_sheets = set(_hres["logo_sheets"]) & ({target_sheet} if include_schedule else set())
                    if extra_report is not None and _hres["warnings"]:
                        extra_report["warnings"] = list(extra_report.get("warnings") or []) + _hres["warnings"]
            except Exception as _exc:
                import sys
                print(f"[Cable Schedule header] standard header not applied: {_exc}", file=sys.stderr)
        if include_schedule and extra_report is not None and cs_warnings:
            extra_report["warnings"] = list(extra_report.get("warnings") or []) + cs_warnings
        if extra_sheets and not include_schedule:
            del out_wb[target_sheet]

        # ── CABLE SUMMARY: optional last sheet (only in WITH_SUMMARY mode) ──
        # Separate from the schedule logic above; a failure here never blocks the schedule.
        from utils.workbook_assembly import WITH_SUMMARY, normalize_mode, drop_sheet
        from utils.cable_summary import CABLE_SUMMARY_SHEET
        if normalize_mode(output_mode) == WITH_SUMMARY:
            try:
                from utils.cable_summary import (build_cable_summary, append_cable_summary_sheet,
                                                 locate_cable_source, formula_hint_for)
                _src_df, _info = locate_cable_source(df, iodb_bytes, tag_column,
                                                     extra_columns=tuple(scope.needed_columns) if scope is not None else ())
                if scope is not None and scope.active and _src_df is not df:
                    _src_df = scope.apply(_src_df)           # the same rows are left out here as of every worksheet
                if redundant_rows:      # a main cable shared by several signal rows is one physical cable
                    from utils.cable_summary import resolve_cable_fields
                    _mt = resolve_cable_fields(_src_df.columns)["MAIN_CABLE_TYPE"]
                    if _mt:
                        _src_df = _src_df.copy()
                        _src_df.loc[[int(i) + 2 in redundant_rows for i in _src_df.index], _mt] = None
                _summary = build_cable_summary(_src_df, tag_column)
                if _info:
                    _summary.source = {"sheet": _info["sheet"], "header_row": _info["header_row"],
                                       "columns": _info["columns"]}
                    if not _summary.rows and iodb_bytes:
                        _summary.formula_hint = formula_hint_for(iodb_bytes, _info)
                append_cable_summary_sheet(out_wb, _summary, header_rows=HEADER_ROWS_V3 if header_meta is not None else 0)
                if extra_report is not None:
                    _shown = [w.replace("[Cable Summary] ", "Cable Summary: ") for w in _summary.warnings
                              if "Conflicting lengths" in w or "counted once" in w]
                    if _shown:
                        extra_report["warnings"] = list(extra_report.get("warnings") or []) + _shown
                import sys
                for _line in _summary.log_lines():
                    print(_line, file=sys.stderr)
            except Exception as _exc:
                import sys
                if scope is not None and scope.active:       # a summary of the wrong records must not be delivered silently
                    raise
                print(f"[Cable Summary] not added: {_exc}", file=sys.stderr)
        else:
            drop_sheet(out_wb, CABLE_SUMMARY_SHEET)        # no stale / template summary in the output

        if header_meta is not None:
            from utils.cable_header_v3 import apply_headers, verify_header
            if CABLE_SUMMARY_SHEET in out_wb.sheetnames:
                _v3_results.update(apply_headers(out_wb, {CABLE_SUMMARY_SHEET: ("SUMMARY", 4)}, header_meta))
                _logo_sheets = _logo_sheets | {CABLE_SUMMARY_SHEET}
            _bad = [p for n in _v3_results for p in verify_header(out_wb[n], header_meta, _v3_results[n])]
            if _bad:
                return None, None, "The Cable Schedule header could not be verified: " + " ".join(_bad)
            if extra_report is not None:
                extra_report["header"] = {n: {"mode": r.mode, "template_sheet": r.template_sheet, "last_col": r.last_col}
                                          for n, r in _v3_results.items()}
                _hw = [w for r in _v3_results.values() for w in r.warnings]
                if _hw:
                    extra_report["warnings"] = list(extra_report.get("warnings") or []) + _hw

        out_bytes = workbook_to_bytes(out_wb)
        if template_bytes:      # put back drawings (logos, grouped pictures) that openpyxl cannot round-trip
            from utils.workbook_assembly import restore_template_fidelity
            _added = set((extra_report or {}).get("sheets", []))
            out_bytes = restore_template_fidelity(out_bytes, template_bytes,
                                                  [n for n in out_wb.sheetnames if n not in _added], skip_drawings=_logo_sheets)
        if tag_warnings:
            import sys
            for w in tag_warnings:
                print(f"[Cable Schedule TAG warning] {w}", file=sys.stderr)
        return out_bytes, "Cable_Schedule.xlsx", None

    except Exception as e:
        from utils.cable_schedule_extra import ExtraSheetError
        from utils.cable_header_v3 import HeaderError, TemplateError
        if isinstance(e, (ExtraSheetError, HeaderError, TemplateError)):
            return None, None, str(e)
        return None, None, f"Cable Schedule generation failed: {e}"


def _read_formula_block(
    ws,
    start_row: int,
    num_rows: int,
    cols: tuple[str, ...] = ("AK", "AL", "AM", "AN"),
) -> dict[tuple[str, int], object]:
    """
    Read a rectangular block of cells from the template worksheet.
    Returns {(col_letter, row_offset): cell_value} for the given columns
    across `num_rows` rows starting at `start_row`.
    """
    result: dict[tuple[str, int], object] = {}
    for row_offset in range(num_rows):
        row_idx = start_row + row_offset
        for col_letter in cols:
            col_idx = column_index_from_string(col_letter)
            # iter_rows works in read-only mode; use direct cell access
            val = None
            for row in ws.iter_rows(
                min_row=row_idx, max_row=row_idx,
                min_col=col_idx, max_col=col_idx,
                values_only=True,
            ):
                val = row[0]
            result[(col_letter, row_offset)] = val
    return result


def _build_header_map(ws, header_row: int) -> dict[str, int]:
    """
    Read a header row and return {normalised_header_text: column_index (1-based)}.
    """
    result = {}
    for cell in ws[header_row]:
        if cell.value is not None:
            key = str(cell.value).strip().upper()
            result[key] = cell.column
    return result


def _write_cable_row(
    ws,
    row_idx: int,
    tag_entry: dict,
    header_map: dict,
    tag_col: str,
    jb_col: str,
    sl_no: int = 0,
):
    """
    Write one tag's data into the cable schedule worksheet at row_idx.
    Maps IODB column names → template header names using CABLE_SCHEDULE_COL_MAP.
    For SPARE entries, writes SPARE in the TAG NUMBER column and the JB in JB TAG No.
    """
    tag_value = tag_entry.get(tag_col, "")
    is_spare = str(tag_value).strip().upper() == "SPARE"

    if is_spare:
        for template_hdr, col_idx in header_map.items():
            if "TAG" in template_hdr and "NUMBER" in template_hdr:
                ws.cell(row=row_idx, column=col_idx).value = "SPARE"
            elif "JB TAG" in template_hdr or ("JB" in template_hdr and "NO" in template_hdr):
                ws.cell(row=row_idx, column=col_idx).value = tag_entry.get(jb_col, "")
        # Write serial number
        sl_col = header_map.get("SL. NO.  ") or header_map.get("SL. NO.") or 1
        if sl_no:
            ws.cell(row=row_idx, column=sl_col if isinstance(sl_col, int) else 1).value = ""
        return

    # Write serial number in column A
    ws.cell(row=row_idx, column=1).value = sl_no

    for iodb_col, template_col in CABLE_SCHEDULE_COL_MAP.items():
        value = tag_entry.get(iodb_col)
        template_key = template_col.strip().upper()
        col_idx = header_map.get(template_key)
        if col_idx is None:
            col_idx = next(
                (v for k, v in header_map.items() if template_key in k or k in template_key),
                None,
            )
        if col_idx is not None:
            cell = ws.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, str) and cell.value.startswith("="):
                continue
            if value is None or (isinstance(value, float) and pd.isna(value)):
                cell.value = "TBA"
            else:
                cell.value = value


# ─────────────────────────────────────────────────────────────────────────────
# 5. Loop Wiring Generator
# ─────────────────────────────────────────────────────────────────────────────

# The template sheet to use in the Loop Wiring template
LOOP_WIRING_TEMPLATE_SHEET = "AI Instr"
LOOP_WIRING_HEADER_ROW = 18        # Row containing column headers (W→AR)
LOOP_WIRING_DATA_ROW   = 19        # Row where tag values are written
LOOP_WIRING_COL_START  = 23        # Column W
LOOP_WIRING_COL_END    = 44        # Column AR


def generate_loop_wiring(
    lw_df: pd.DataFrame,
    template_wb: openpyxl.Workbook,
    progress_callback=None,
    template_bytes: bytes = None,
) -> tuple[bytes | None, str | None, str | None]:
    """
    For each tag in lw_df, copy the 'AI Instr' template sheet and fill
    row 19 (columns W→AR) with matched IODB values.

    Sheet preservation: copy_worksheet() keeps shapes, formulas, and
    formatting intact. Drawing XML is also re-injected at ZIP level for
    connectors / text-boxes that openpyxl cannot round-trip.

    Returns (bytes, "Loop_Wiring.xlsx", None) on success,
            (None, None, error_string) on failure.
    """
    try:
        # ── 1. Find template sheet with tolerant matching ───────────────────
        def _normalize_name(x: str) -> str:
            if x is None:
                return ""
            # lower, strip, remove non-alphanumeric characters for tolerant compare
            return re.sub(r'[^0-9a-z]', '', str(x).strip().lower())

        target_norm = _normalize_name(LOOP_WIRING_TEMPLATE_SHEET)
        template_sheet_name = None
        # exact tolerant match first
        for s in template_wb.sheetnames:
            if _normalize_name(s) == target_norm:
                template_sheet_name = s
                break
        # then try substring (tolerant) match
        if template_sheet_name is None:
            for s in template_wb.sheetnames:
                if target_norm in _normalize_name(s) or _normalize_name(s) in target_norm:
                    template_sheet_name = s
                    break

        if not template_sheet_name:
            return None, None, (
                f"Loop Wiring template does not contain sheet '{LOOP_WIRING_TEMPLATE_SHEET}'. "
                f"Found: {template_wb.sheetnames}"
            )

        # ── 2. Locate tag column in input DataFrame ──────────────────────────
        tag_col = next(
            (c for c in lw_df.columns
             if c.strip().lower() in ("tag no", "tag number", "tag no.", "tag_nummber")),
            None,
        )
        if tag_col is None:
            tag_col = next(
                (c for c in lw_df.columns if "tag" in c.strip().lower()),
                None,
            )
        if not tag_col:
            return None, None, "No 'Tag Number' column found in Loop Wiring input."

        tmpl_ws = template_wb[template_sheet_name]

        # ── 3. Read headers from row 18, cols W(23)→AR(44) ──────────────────
        header_col_map: dict[str, int] = {}
        for col in range(LOOP_WIRING_COL_START, LOOP_WIRING_COL_END + 1):
            hdr = tmpl_ws.cell(row=LOOP_WIRING_HEADER_ROW, column=col).value
            if hdr is not None:
                header_col_map[str(hdr).strip().lower()] = col

        tags = lw_df[tag_col].dropna().astype(str).str.strip().unique().tolist()
        total = len(tags)

        # ── 4. One copied sheet per tag ──────────────────────────────────────
        for idx, tag in enumerate(tags):
            if progress_callback:
                progress_callback(idx, total)

            new_ws = template_wb.copy_worksheet(tmpl_ws)
            safe_tag = re.sub(r'[\\/*?:\[\]]', '_', tag)
            new_ws.title = f"Loop_{safe_tag}"[:31]

            tag_rows = lw_df[lw_df[tag_col].astype(str).str.strip() == tag]
            if tag_rows.empty:
                continue
            norm_row = {str(k).strip().lower(): v for k, v in tag_rows.iloc[0].items()}

            for hdr_key, col in header_col_map.items():
                value = norm_row.get(hdr_key)
                if value is None:
                    for rk, rv in norm_row.items():
                        if hdr_key in rk or rk in hdr_key:
                            value = rv
                            break
                cell = new_ws.cell(row=LOOP_WIRING_DATA_ROW, column=col)
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    continue  # preserve formulas
                if value is None or (isinstance(value, float) and pd.isna(value)):
                    cell.value = "TBA"
                else:
                    cell.value = value

        # ── 5. Remove the original template sheet ────────────────────────────
        del template_wb[template_sheet_name]

        if not template_wb.sheetnames:
            return None, None, "No tag sheets were generated. Check that the input has tags."

        if progress_callback:
            progress_callback(total, total)

        out_bytes = workbook_to_bytes(template_wb)

        # ── 6. Re-inject drawing XML for shapes/connectors at ZIP level ──────
        if template_bytes is not None:
            out_bytes = _inject_drawings_from_template(
                out_bytes, template_bytes, template_sheet_name
            )

        return out_bytes, "Loop_Wiring.xlsx", None

    except Exception as e:
        return None, None, f"Loop Wiring generation failed: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# Utility: deep-copy a workbook
# ─────────────────────────────────────────────────────────────────────────────

def _inject_drawings_from_template(
    out_bytes: bytes,
    tmpl_bytes: bytes,
    template_sheet_name: str,
) -> bytes:
    """
    Post-process the output xlsx (bytes) to inject the drawing XML from the
    matching template sheet into EVERY sheet of the output workbook.

    Works entirely at the ZIP/XML level, bypassing openpyxl's incomplete
    drawing support.  If anything goes wrong the original bytes are returned
    unchanged so the caller always gets a valid file.
    """
    NS_R_TYPE_DRAWING = (
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing"
    )
    try:
        from xml.etree import ElementTree as ET

        # ── 1. Locate and extract drawing XML from the template zip ──────────
        drawing_xml_bytes = None
        with zipfile.ZipFile(io.BytesIO(tmpl_bytes)) as tz:
            tz_names = tz.namelist()
            NS_SS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
            NS_R  = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

            # Find the rId for the target sheet in workbook.xml
            wb_root = ET.fromstring(tz.read('xl/workbook.xml'))
            sheet_rid = None
            for el in wb_root.iter(f'{{{NS_SS}}}sheet'):
                if el.get('name', '').strip().lower() == template_sheet_name.strip().lower():
                    sheet_rid = el.get(f'{{{NS_R}}}id')
                    break
            if sheet_rid is None:
                return out_bytes

            # Resolve rId → worksheet filename through workbook.xml.rels
            wb_rels = ET.fromstring(tz.read('xl/_rels/workbook.xml.rels'))
            sheet_file = None
            for rel in wb_rels:
                if rel.get('Id') == sheet_rid:
                    sheet_file = rel.get('Target')  # e.g. "worksheets/sheet1.xml"
                    break
            if sheet_file is None:
                return out_bytes

            # Find drawing reference in the sheet's rels file
            sheet_basename = sheet_file.split('/')[-1]     # "sheet1.xml"
            rels_path = f'xl/worksheets/_rels/{sheet_basename}.rels'
            if rels_path not in tz_names:
                return out_bytes
            sheet_rels = ET.fromstring(tz.read(rels_path))
            drawing_filename = None
            for rel in sheet_rels:
                if rel.get('Type') == NS_R_TYPE_DRAWING:
                    drawing_filename = rel.get('Target').split('/')[-1]  # "drawing1.xml"
                    break
            if drawing_filename is None:
                return out_bytes

            drawing_zip_path = f'xl/drawings/{drawing_filename}'
            if drawing_zip_path not in tz_names:
                return out_bytes
            drawing_xml_bytes = tz.read(drawing_zip_path)

        if drawing_xml_bytes is None:
            return out_bytes

        # ── 2. Read output zip into memory ───────────────────────────────────
        with zipfile.ZipFile(io.BytesIO(out_bytes)) as oz:
            entries: dict[str, bytes] = {n: oz.read(n) for n in oz.namelist()}

        # Collect sheet files sorted numerically
        sheet_paths = sorted(
            (n for n in entries
             if n.startswith('xl/worksheets/sheet') and n.endswith('.xml')),
            key=lambda x: int(re.search(r'(\d+)', x.split('/')[-1]).group(1))
            if re.search(r'(\d+)', x.split('/')[-1]) else 0,
        )
        if not sheet_paths:
            return out_bytes

        # ── 3. Inject drawing into each sheet ────────────────────────────────
        ct_text = entries.get('[Content_Types].xml', b'').decode('utf-8')
        DRAWING_CT = 'application/vnd.openxmlformats-officedocument.drawing+xml'

        for i, sheet_path in enumerate(sheet_paths, start=1):
            drw_name  = f'drawing_lw{i}.xml'
            drw_zip   = f'xl/drawings/{drw_name}'
            drw_rel   = f'../drawings/{drw_name}'
            ct_part   = f'/xl/drawings/{drw_name}'
            rel_id    = 'rIdLwDrw'

            # Store the drawing XML bytes
            entries[drw_zip] = drawing_xml_bytes

            # Update or create the sheet's rels file
            sht_base  = sheet_path.split('/')[-1]           # "sheet1.xml"
            rels_path = f'xl/worksheets/_rels/{sht_base}.rels'
            if rels_path in entries:
                rels_text = entries[rels_path].decode('utf-8')
                if NS_R_TYPE_DRAWING not in rels_text:
                    new_rel = (
                        f'<Relationship Id="{rel_id}" '
                        f'Type="{NS_R_TYPE_DRAWING}" '
                        f'Target="{drw_rel}"/>'
                    )
                    rels_text = rels_text.replace(
                        '</Relationships>', new_rel + '</Relationships>'
                    )
                    entries[rels_path] = rels_text.encode('utf-8')
                else:
                    rel_id = None  # drawing rel already present; extract its id
            else:
                rels_content = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    f'<Relationship Id="{rel_id}" '
                    f'Type="{NS_R_TYPE_DRAWING}" '
                    f'Target="{drw_rel}"/>'
                    '</Relationships>'
                )
                entries[rels_path] = rels_content.encode('utf-8')

            # Add <drawing r:id="..."/> to the sheet XML if not already there
            sht_xml = entries[sheet_path].decode('utf-8')
            if '<drawing' not in sht_xml and rel_id is not None:
                ns_r = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
                if 'xmlns:r=' not in sht_xml:
                    sht_xml = sht_xml.replace(
                        '<worksheet ', f'<worksheet xmlns:r="{ns_r}" ', 1
                    )
                sht_xml = sht_xml.replace(
                    '</worksheet>',
                    f'<drawing r:id="{rel_id}"/></worksheet>',
                )
                entries[sheet_path] = sht_xml.encode('utf-8')

            # Register in [Content_Types].xml
            if ct_part not in ct_text:
                ct_text = ct_text.replace(
                    '</Types>',
                    f'<Override PartName="{ct_part}" ContentType="{DRAWING_CT}"/></Types>',
                )

        entries['[Content_Types].xml'] = ct_text.encode('utf-8')

        # ── 4. Rebuild the zip ────────────────────────────────────────────────
        out_buf = io.BytesIO()
        with zipfile.ZipFile(out_buf, 'w', zipfile.ZIP_DEFLATED) as zout:
            for name, data in entries.items():
                zout.writestr(name, data)
        out_buf.seek(0)
        return out_buf.read()

    except Exception:
        return out_bytes  # always return a valid file even if injection fails


def _copy_workbook(wb: openpyxl.Workbook) -> openpyxl.Workbook:
    """
    Serialize a workbook to bytes and reload it, achieving a deep copy.

    Image-ref fix: openpyxl's Image._data() closes img.ref (a BytesIO) after
    reading image bytes during wb.save().  That means a second call to
    _copy_workbook on the same wb would fail with "I/O operation on closed file".
    After each save we therefore restore wb's image refs from the freshly-loaded
    copy's independent BytesIO objects so every subsequent call works correctly.
    """
    buf = io.BytesIO()
    wb.save(buf)           # NOTE: closes every img.ref on wb
    raw = buf.getvalue()   # full bytes before seeking
    buf.seek(0)
    new_wb = load_workbook(buf)
    new_wb._copybuf = buf  # keep buf alive for new_wb's own save()

    # Restore img.refs on original wb (and give new_wb fresh independent refs)
    # so that (a) the next _copy_workbook call on wb works and (b) new_wb.save()
    # can write its images without a closed-file error.
    for ws_orig, ws_new in zip(wb.worksheets, new_wb.worksheets):
        orig_imgs = getattr(ws_orig, '_images', [])
        new_imgs  = getattr(ws_new,  '_images', [])
        for o_img, n_img in zip(orig_imgs, new_imgs):
            try:
                # getvalue() returns all bytes regardless of current stream pos
                img_bytes = (n_img.ref.getvalue()
                             if hasattr(n_img.ref, 'getvalue')
                             else (n_img.ref.seek(0) or n_img.ref.read()))
                o_img.ref = io.BytesIO(img_bytes)   # fresh ref for next copy
                n_img.ref = io.BytesIO(img_bytes)   # fresh ref for this copy's save
            except Exception:
                pass

    return new_wb


# ─────────────────────────────────────────────────────────────────────────────
# 6. IODB Validation Engine
# ─────────────────────────────────────────────────────────────────────────────

# Optional spell-check support — degrades gracefully if library not installed
try:
    from spellchecker import SpellChecker as _SpellChecker
    _SPELL_AVAILABLE = True
except ImportError:
    _SPELL_AVAILABLE = False

# TAG NO substring → expected Instrument Type (longer keys first to prevent
# shorter keys matching before longer ones, e.g. "FIT" before "DFIT")
_TAG_TYPE_MAP: dict[str, str] = {
    "DFIT":  "DIFFERENTIAL FLOW INDICATING TRANSMITTER",
    "DPIT":  "DIFFERENTIAL PRESSURE INDICATING TRANSMITTER",
    "DLIT":  "DIFFERENTIAL LEVEL INDICATING TRANSMITTER",
    "FIT":   "FLOW INDICATING TRANSMITTER",
    "LIT":   "LEVEL INDICATING TRANSMITTER",
    "TIT":   "TEMPERATURE INDICATING TRANSMITTER",
    "PIT":   "PRESSURE INDICATING TRANSMITTER",
    "AIT":   "ANALYZER INDICATING TRANSMITTER",
    "DPG":   "DIFFERENTIAL PRESSURE GAUGE",
    "LG":    "LEVEL GAUGE",
    "FG":    "FLOW GAUGE",
    "PG":    "PRESSURE GAUGE",
    "TG":    "TEMPERATURE GAUGE",
}
_TAG_KEYS_SORTED = sorted(_TAG_TYPE_MAP, key=len, reverse=True)

# Cell fill colours for highlighted output
_VAL_FILL_EMPTY  = PatternFill(start_color="FFB3B3", end_color="FFB3B3", fill_type="solid")  # light red   → empty/mandatory
_VAL_FILL_LOGIC  = PatternFill(start_color="FFD966", end_color="FFD966", fill_type="solid")  # amber       → logic rules
_VAL_FILL_SPELL  = PatternFill(start_color="BDD7EE", end_color="BDD7EE", fill_type="solid")  # light blue  → spelling
_VAL_FILL_FIXED  = PatternFill(start_color="D5E8D4", end_color="D5E8D4", fill_type="solid")  # light green → auto-corrected

_VAL_HDR_FILL  = PatternFill(start_color="1B5EA7", end_color="1B5EA7", fill_type="solid")
_VAL_ROW_FILL_A = PatternFill(start_color="EEF3FB", end_color="EEF3FB", fill_type="solid")
_VAL_ROW_FILL_B = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")


# ── Low-level helpers ────────────────────────────────────────────────────────

def _val_addr(col_idx: int, row_idx: int) -> str:
    """Return Excel cell address for 1-based col/row indices (e.g. 'B5')."""
    return f"{get_column_letter(col_idx)}{row_idx}"


def _val_norm(val) -> str:
    """Strip + uppercase a value; NaN/None returns empty string."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return str(val).strip().upper()


def _val_empty(val) -> bool:
    """True when value is None, NaN, or blank string."""
    if val is None:
        return True
    if isinstance(val, float) and pd.isna(val):
        return True
    return str(val).strip() == ""


def _val_find_col(df: pd.DataFrame, *keywords: str) -> str | None:
    """
    Find the first matching column in df.
    Strategy: exact match (case-insensitive) → substring match.
    """
    kws = [k.upper() for k in keywords]
    cols_map = {str(c).strip().upper(): c for c in df.columns}
    for kw in kws:                            # exact first
        if kw in cols_map:
            return cols_map[kw]
    for kw in kws:                            # substring fallback
        for cu, co in cols_map.items():
            if kw in cu and not re.match(r"PREV(IOUS)?\b", cu):   # PREV TAG / PREV JUNCTION BOX are history
                return co
    return None


def _val_find_col_exact(df: pd.DataFrame, *keywords: str) -> str | None:
    """Find a column by EXACT match only (case-insensitive). No substring."""
    kws = {k.upper() for k in keywords}
    for col in df.columns:
        if str(col).strip().upper() in kws:
            return col
    return None


def _val_col_idx(col_names: list[str], col_name: str) -> int:
    """Return 1-based column index; falls back to 1 if not found."""
    try:
        return col_names.index(col_name) + 1
    except ValueError:
        return 1


def _val_parse_range(val) -> tuple[float, float] | None:
    """
    Parse 'min-max' or 'min to max' strings (handles negative numbers).
    Returns (min_val, max_val) or None when parsing fails.
    """
    if _val_empty(val):
        return None
    s = str(val).strip()
    if s in ("-", "N/A", "NA", "TBA", ""):
        return None
    m = re.search(r'(-?\d+(?:\.\d+)?)\s*(?:[-\u2013~]|to)\s*(-?\d+(?:\.\d+)?)', s)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


# ── Main validation function ─────────────────────────────────────────────────

def generate_iodb_validation(
    df: pd.DataFrame,
    wb: openpyxl.Workbook,
    auto_correct_spelling: bool = False,
    dynamic_rules=None,          # list[DynamicRule] | None
    validate_empty_cells: bool = True,
    profile=None,                # utils.validation_profiles.Profile | None (= the iEZ default rules)
) -> tuple[bytes | None, bytes | None, bytes | None, list[dict], str | None]:
    """
    Run all 12 predefined IODB validation rules *and* any active user-defined
    dynamic rules on *df* and return:

    `validate_empty_cells` switches Rule 1 ("Cell cannot be empty") on or off.
    The other rules are cross-field checks and always run.

      error_log_bytes   — Formatted Excel validation report
      highlighted_bytes — Original workbook with error cells highlighted
      tba_bytes         — Excel listing every cell whose value is "TBA"
      errors            — List of error dicts for Streamlit display
      error_message     — None on success; string description on failure

    Each error dict contains a `source` key: "predefined" or "dynamic".
    Dynamic rule errors have `rule` = "D:<id>" and `rule_name` = rule.name.

    Assumes:  df row i  →  workbook row (i + 2)
              (row 1 = header, row 2 = first data row)

    getCellAddress(col_idx, row_idx) implemented as _val_addr().
    """
    try:
        from utils.validation_profiles import Profile, ProfileError, matches_pattern
        profile = profile or Profile()
        errors: list[dict] = []
        col_names = list(df.columns)
        profile.check_fields(col_names)

        # Precompute column arrays for O(1) cell access — _cell(i, col) in a
        # tight loop over a wide dataframe (e.g. 3000+ rows x 160 cols) is
        # extremely slow due to per-call row-Series construction overhead.
        _col_arrays = {c: df[c].to_numpy() for c in col_names}

        def _cell(i: int, col, default=""):
            if col is None:
                return default
            return _col_arrays[col][i]

        profile_default_fail = ["FO", "FC", "LAST POS", "-", "NA", "N/A", "FAIL OPEN", "FAIL CLOSE"]

        # ── Locate key columns ────────────────────────────────────────────────
        sno_col    = _val_find_col(df, "S.NO", "S NO", "SNO", "S.NO.", "SERIAL NO", "SR NO", "SL NO")
        tag_col    = (revised_tag_column(df.columns)
                      or _val_find_col(df, "TAG NO", "TAG NUMBER", "TAG_NO", "TAG_NUMBER", "TAG"))
        area_col   = _val_find_col(df, "AREA CLASSIFICATION")
        r4         = is_r4(col_names)
        isnis_col  = _val_find_col(df, "IS/NIS TYPE", "IS/NIS", "IS NIS", "IS_NIS", "ISNIS")
        scope_col  = _val_find_col(df, "SCOPE OF SUPPLY", "SUPPLY SCOPE", "SCOPE")
        vendor_col = _val_find_col(df, "VENDOR PACKAGE", "VENDOR PKG", "VENDOR PACKAGE NAME")
        itype_col  = _val_find_col(df, "INSTRUMENT TYPE", "INST TYPE")
        iname_col  = _val_find_col(df, "INSTRUMENT NAME", "INSTRUMENT TYPE NAME", "INSTR NAME", "INST NAME")
        power_col  = _val_find_col(df, "POWER SUPPLY")
        wire_col   = (next((c for c in col_names if header_key(c) == "2WIRE4WIRE"), None)
                      or _val_find_col(df, "WIRE TYPE"))
        signal_col = _val_find_col(df, "SIGNAL I/O TYPE", "SIGNAL TYPE", "I/O TYPE", "IO TYPE", "SIGNAL IO TYPE")
        subsys_col = _val_find_col(df, "SUB SYSTEM", "SUBSYSTEM", "SUB-SYSTEM")
        jb_col     = _val_find_col(df, "JUNCTION BOX TAG NO.", "JUNCTION BOX TAG NO", "JUNCTION BOX", "JB", "J/B")
        calr_col   = _val_find_col(df, "CALIBRATION RANGE", "CAL RANGE", "CALIB RANGE")
        instr_col  = _val_find_col(df, "INST RANGE", "INSTRUMENT RANGE", "INSTR RANGE")
        calu_col   = _val_find_col(df, "CALIBRATION UNIT", "CAL UNIT", "CALIB UNIT")
        instu_col  = _val_find_col(df, "INST RANGE UNIT", "INST UNIT", "INSTRUMENT UNIT", "INST RANGE UNITS")
        fail_col   = _val_find_col(df, "FAIL ACTION", "FAIL SAFE", "FAILURE ACTION", "FO/FC")
        # Alarm / setpoint columns for Rule 10 — exact match only to avoid
        # substring collisions.  User's IODB names are the first candidates;
        # generic short-names are kept as fallbacks.
        ll_col = _val_find_col_exact(df,
            "SET POINT ALARM LOW LOW", "SET POINT FOR ALARM LOW LOW",
            "SETPOINT ALARM LOW LOW", "LOW LOW ALARM", "LOW LOW", "LOLO", "LL")
        l_col  = _val_find_col_exact(df,
            "SET POINT FOR ALARM LOW", "SET POINT ALARM LOW",
            "SET POINT ALARM", "SET POINT FOR ALARM",
            "SETPOINT ALARM", "LOW ALARM", "LOW", "LO")
        h_col  = _val_find_col_exact(df,
            "SET POINT FOR ALARM HIGH", "SET POINT ALARM HIGH",
            "SETPOINT FOR ALARM HIGH", "HIGH ALARM", "HIGH", "HI")
        hh_col = _val_find_col_exact(df,
            "SET POINT FOR ALARM HIGH HIGH", "SET POINT ALARM HIGH HIGH",
            "SETPOINT FOR ALARM HIGH HIGH", "HIGH HIGH ALARM", "HIGH HIGH", "HIHI", "HH")
        # Prevent l_col / h_col from aliasing the LL/HH column
        if l_col and l_col == ll_col:
            l_col = None
        if h_col and h_col == hh_col:
            h_col = None

        SKIP_EMPTY = {"STATUS", "REMARKS", "PREV TAG", "PREV JUNCTION BOX"}

        # ── Error builder ─────────────────────────────────────────────────────
        def _err(i: int, col: str, msg: str, rule: int, rule_id: str | None = None) -> dict:
            """Build a standardised error dict for row i (0-based df index)."""
            # Use the original DataFrame index (preserved from read_excel) so
            # that rows dropped by dropna don't shift the Excel row number.
            row_idx = int(df.index[i]) + 2                     # Excel row
            ci      = _val_col_idx(col_names, col)
            sno_v   = "UNKNOWN"
            tag_v   = "UNKNOWN"
            if sno_col:
                sv = _cell(i, sno_col, "")
                if not _val_empty(sv):
                    # Format S.NO without trailing .0 when numeric
                    try:
                        fsv = float(sv)
                        if float(fsv).is_integer():
                            sno_v = str(int(fsv))
                        else:
                            sno_v = str(fsv)
                    except Exception:
                        sno_v = str(sv).strip()
            if tag_col:
                tv = _cell(i, tag_col, "")
                if not _val_empty(tv):
                    tag_v = str(tv).strip()
            return {
                "row":     row_idx,
                "sno":     sno_v,
                "tag":     tag_v,
                "column":  col,
                "cell":    _val_addr(ci, row_idx),
                "message": msg,
                "rule":    rule,
                "source":  "predefined",
                "rule_id": rule_id or str(rule),
                "df_pos":  i,
            }

        # ══════════════════════════════════════════════════════════════════════
        # RULE 1 — Empty cell validation (except STATUS and REMARKS)
        # ══════════════════════════════════════════════════════════════════════
        for col in (col_names if validate_empty_cells else []):
            if col.strip().upper() in SKIP_EMPTY:
                continue
            # Columns left blank for every row are treated as unused by this
            # project (the IODB schema has many type-specific/optional
            # columns) and are excluded from Rule 1 entirely.
            if all(_val_empty(v) for v in _col_arrays[col]):
                continue
            for i in range(len(df)):
                if _val_empty(_cell(i, col)):
                    errors.append(_err(i, col, "Cell cannot be empty", 1))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 2 — AREA CLASSIFICATION vs IS/NIS TYPE
        # ══════════════════════════════════════════════════════════════════════
        if area_col and isnis_col:
            for i in range(len(df)):
                area  = _val_norm(_cell(i, area_col))
                isnis = _val_norm(_cell(i, isnis_col))
                if area == profile.param(2, "hazardous_area").upper() and isnis != profile.param(2, "hazardous_type").upper():
                    errors.append(_err(i, isnis_col,
                        f"Instrument under Hazardous area should be {profile.param(2, 'hazardous_type')} type only", 2))
                elif area == profile.param(2, "safe_area").upper() and isnis != profile.param(2, "safe_type").upper():
                    errors.append(_err(i, isnis_col,
                        f"Instrument under Safe area should be {profile.param(2, 'safe_type')} type only", 2))

        elif area_col and r4 and not isnis_col:
            # Format R4: AREA CLASSIFICATION itself states IS / NIS
            types = [profile.param(2, "hazardous_type"), profile.param(2, "safe_type")]
            valid = {t.upper() for t in types} | {"", "-", "NA", "N/A", "TBA"}
            for i in range(len(df)):
                if _val_norm(_cell(i, area_col)) not in valid:
                    errors.append(_err(i, area_col, f"Area classification should be {' or '.join(types)}", 2))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 3 — SCOPE OF SUPPLY vs VENDOR PACKAGE
        # ══════════════════════════════════════════════════════════════════════
        if scope_col and vendor_col:
            for i in range(len(df)):
                scope  = _val_norm(_cell(i, scope_col))
                vendor = _cell(i, vendor_col)
                if scope not in {x.upper() for x in profile.param(3, "own_scope")} and (_val_empty(vendor) or _val_norm(vendor) == "-"):
                    errors.append(_err(i, vendor_col,
                        "Instrument is under Vendor package scope so Vendor package name should be mentioned", 3))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 4 — TAG NO keyword vs INSTRUMENT NAME (substring mapping)
        # ══════════════════════════════════════════════════════════════════════
        if tag_col and iname_col:
            for i in range(len(df)):
                tag_v  = _val_norm(_cell(i, tag_col))
                iname  = _val_norm(_cell(i, iname_col))
                if not tag_v or not iname:
                    continue
                tag_names = profile.param(4, "tag_names")
                for key in sorted(tag_names, key=len, reverse=True):
                    if key in tag_v:
                        expected = tag_names[key].upper()
                        if iname != expected:
                            errors.append(_err(i, iname_col,
                                f"Instrument Name mismatch with TAG NO "
                                f"(TAG contains '{key}', expected: {tag_names[key]})", 4))
                        break

        # ══════════════════════════════════════════════════════════════════════
        # RULE 4B — TAG NO must be fully uppercase
        # ══════════════════════════════════════════════════════════════════════
        if tag_col:
            for i in range(len(df)):
                tv = _cell(i, tag_col)
                if not _val_empty(tv):
                    ts = str(tv).strip()
                    if ts != ts.upper():
                        errors.append(_err(i, tag_col,
                            "Tag name shall be in capital letters", 4, "4B"))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 5 — POWER SUPPLY vs 2 WIRE / 4 WIRE
        # ══════════════════════════════════════════════════════════════════════
        if power_col and wire_col:
            squash = lambda v: re.sub(r"\s+", "", v).upper()          # "24 V DC" is "24V DC"
            loop_power = {squash(x) for x in profile.param(5, "loop_power")} | {"TBA", "NA", "N/A"}
            external = {squash(x) for x in profile.param(5, "external_wire")}
            if external == {"4WIRE-EXTPOWER"}:                       # the default also accepts the plain "4 WIRE" / "4W"
                external |= {"4WIRE", "4W"}
            for i in range(len(df)):
                power = squash(_val_norm(_cell(i, power_col)))
                wire  = squash(_val_norm(_cell(i, wire_col)))
                if power and power not in loop_power and wire != "TBA" and wire not in external:
                    errors.append(_err(i, wire_col,
                        "2 wire instrument is Loop powered and 24 V DC and "
                        "4 wire is External powered", 5))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 6 — SIGNAL I/O TYPE vs JUNCTION BOX
        # ══════════════════════════════════════════════════════════════════════
        if signal_col and jb_col:
            jb_msg = ("All AI signals should be connected to AJB and "
                      "All DI or DO signals should be connected to DJB")
            exempt = {x.upper() for x in profile.param(6, "exempt_io")}
            routes = {io: profile.param(6, f"{io.lower()}_jb") for io in ("AI", "AO", "DI", "DO")}
            direct = {x.upper() for x in profile.param(6, "direct_subsystems")} | {""}
            for i in range(len(df)):
                signal = _val_norm(_cell(i, signal_col))
                # IO TYPE '-' = no electrical I/O signal (gauges, local indicators): routing does not apply to the record
                if signal in exempt:
                    continue
                jb     = _val_norm(_cell(i, jb_col))
                subsys = _val_norm(_cell(i, subsys_col)) if subsys_col else ""
                # Only apply when instrument is NOT routed via a sub-system
                if subsys not in direct:
                    continue
                allowed = routes.get(signal)
                if r4 and jb in ("NA", "N/A"):      # Format R4: wired directly to the panel
                    continue
                if allowed and not matches_pattern(jb, allowed):
                    errors.append(_err(i, jb_col, jb_msg, 6))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 7 — CALIBRATION RANGE must not exceed INSTRUMENT RANGE
        # ══════════════════════════════════════════════════════════════════════
        if calr_col and instr_col:
            for i in range(len(df)):
                cal_r  = _val_parse_range(_cell(i, calr_col))
                inst_r = _val_parse_range(_cell(i, instr_col))
                if cal_r and inst_r and cal_r[1] > inst_r[1]:
                    errors.append(_err(i, calr_col,
                        f"Calibration range ({cal_r[0]}-{cal_r[1]}) exceeds "
                        f"Instrument range ({inst_r[0]}-{inst_r[1]})", 7))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 8 — CALIBRATION UNIT must match INST RANGE UNIT
        # ══════════════════════════════════════════════════════════════════════
        if calu_col and instu_col:
            for i in range(len(df)):
                cu = _val_norm(_cell(i, calu_col))
                iu = _val_norm(_cell(i, instu_col))
                if cu and iu and cu != iu:
                    errors.append(_err(i, calu_col,
                        f"Calibration Range unit '{cu}' should be same as "
                        f"Instrument Range unit '{iu}'", 8))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 9 — FAIL ACTION must be FO, FC, or LAST POS
        # ══════════════════════════════════════════════════════════════════════
        if fail_col:
            _allowed_fa = list(profile.param(9, "allowed"))
            if header_key(fail_col) == "FOFC" and _allowed_fa == profile_default_fail:
                _allowed_fa = ["FO", "FC", "N/A", "NA", "-", "TBA", "FAIL OPEN", "FAIL CLOSE"]    # FO/FC has no LAST POS
            _valid_fa = {x.upper() for x in _allowed_fa}
            for i in range(len(df)):
                fa = _val_norm(_cell(i, fail_col))
                if fa and fa not in _valid_fa:
                    errors.append(_err(i, fail_col,
                        f"Fail action '{fa}' is invalid — allowed: "
                        + ("FO (Fail Open), FC (Fail Close), N/A" if header_key(fail_col) == "FOFC" and
                           list(profile.param(9, "allowed")) == profile_default_fail else
                           "FO (Fail Open), FC (Fail Close), LAST POS" if profile.param(9, "allowed") ==
                           profile_default_fail else ", ".join(profile.param(9, "allowed"))), 9))

        # ══════════════════════════════════════════════════════════════════════
        # RULE 10 — SETPOINT ALARM ORDER: LL < L < H < HH
        # Checks each adjacent pair and reports a specific message per violation.
        # ══════════════════════════════════════════════════════════════════════
        if all(c is not None for c in (ll_col, l_col, h_col, hh_col)):
            _sp_pairs = [
                (ll_col, l_col),   # LL must be < L
                (l_col,  h_col),   # L  must be < H
                (h_col,  hh_col),  # H  must be < HH
            ]
            _SP_SKIP = {"-", "N/A", "NA", "N.A.", "TBA", ""}
            for i in range(len(df)):
                for lower_col, upper_col in _sp_pairs:
                    try:
                        lv = _cell(i, lower_col)
                        uv = _cell(i, upper_col)
                        if (_val_empty(lv) or _val_empty(uv)
                                or _val_norm(lv) in _SP_SKIP
                                or _val_norm(uv) in _SP_SKIP):
                            continue
                        lower_val = float(str(lv).strip())
                        upper_val = float(str(uv).strip())
                        if not lower_val < upper_val:
                            # upper_val is numerically less (but should be greater)
                            errors.append(_err(i, upper_col,
                                f"The following value {upper_val:g} ({upper_col}) "
                                f"in Set point can not be lesser than the Following "
                                f"set point value {lower_val:g} ({lower_col})", 10))
                    except (ValueError, TypeError):
                        pass

        # ══════════════════════════════════════════════════════════════════════
        # RULE 11 — S.NO must be strictly ascending
        # ══════════════════════════════════════════════════════════════════════
        if sno_col:
            prev_sno: float | None = None
            for i in range(len(df)):
                sv = _cell(i, sno_col)
                if _val_empty(sv):
                    continue
                try:
                    curr = float(str(sv).strip())
                    if prev_sno is not None and curr <= prev_sno:
                        errors.append(_err(i, sno_col,
                            f"S.NO is not in ascending order "
                            f"(current={curr}, previous={prev_sno})", 11))
                    prev_sno = curr
                except ValueError:
                    pass

        # ══════════════════════════════════════════════════════════════════════
        # RULE 12 — SPELL CHECK (requires pyspellchecker)
        # ══════════════════════════════════════════════════════════════════════
        # spell_corrections maps (row_idx, col_name) → [(wrong, correct), ...]
        # used for the auto-correct feature in the highlighted output.
        spell_corrections: dict[tuple[int, str], list[tuple[str, str]]] = {}

        if _SPELL_AVAILABLE and auto_correct_spelling:
            spell = _SpellChecker()
            # Load domain-specific terms to prevent false positives
            spell.word_frequency.load_words([
                "wabag", "iodb", "transmitter", "instrumentation", "calibration",
                "commissioning", "setpoint", "flowmeter", "thermowell",
                "manometer", "orifice", "actuator", "positioner", "solenoid",
                "junction", "datasheet", "annexure", "nozzle", "reducer",
                "flanged", "threaded", "diaphragm", "capillary", "impulse",
                "pulsation", "dampener", "manifold", "multipoint", "thermocouple",
                "rtd", "pvdf", "ptfe", "hastelloy", "inconel",
                # common engineering abbreviations & units that should not be flagged
                "sqmm", "sq.mm", "mm2", "mm²", "sqm", "m2", "cm2",
            ])
            # Skip columns that are code/numeric fields
            _SKIP_SPELL = {
                "S.NO", "S NO", "SNO", "TAG NO", "TAG NUMBER", "TAG",
                "JUNCTION BOX", "JB", "J/B", "POWER SUPPLY",
                "SIGNAL I/O TYPE", "SIGNAL TYPE", "I/O TYPE", "IO TYPE",
                "CALIBRATION RANGE", "INST RANGE", "CALIBRATION UNIT",
                "INST RANGE UNIT", "INST UNIT", "INSTRUMENT UNIT",
                "IS/NIS TYPE", "IS/NIS", "IS NIS", "FAIL ACTION",
                "LOW LOW", "LOW", "HIGH", "HIGH HIGH", "LL", "L", "H", "HH",
                "2 WIRE/4 WIRE", "SCOPE OF SUPPLY", "VENDOR PACKAGE",
                "AREA CLASSIFICATION", "P&ID NO", "LOOP NO", "LOOP NUMBER",
                "STATUS", "REMARKS", "SUB SYSTEM", "SUBSYSTEM",
                "FO/FC", "PREV TAG", "PREV JUNCTION BOX", "JUNCTION BOX TAG NO.",
            }
            for col in col_names:
                if col.strip().upper() in _SKIP_SPELL:
                    continue
                for i in range(len(df)):
                    v = _cell(i, col)
                    if _val_empty(v):
                        continue
                    # Only check plain alphabetic words (4+ chars, not all-caps,
                    # no digits) to avoid flagging codes/abbreviations/numbers.
                    words = re.findall(r'\b[a-zA-Z]{4,}\b', str(v))
                    words = [
                        w for w in words
                        if not w.isupper()
                        and not any(ch.isdigit() for ch in w)
                    ]
                    if not words:
                        continue
                    misspelled = spell.unknown(words)
                    for wrong in sorted(misspelled):
                        correct = spell.correction(wrong)
                        if correct and correct.lower() != wrong.lower():
                            errors.append(_err(i, col,
                                f"Possible spelling: '{wrong}' → "
                                f"suggested: '{correct}'", 12))
                            exc_row = int(df.index[i]) + 2
                            spell_corrections.setdefault((exc_row, col), []).append(
                                (wrong, correct)
                            )

        # ══════════════════════════════════════════════════════════════════════
        # VALIDATION PROFILE — disabled rules, the profile's own conditions and
        # exceptions, severity and message
        # ══════════════════════════════════════════════════════════════════════
        records: dict[int, dict] = {}

        def _record(i: int) -> dict:
            if i not in records:
                records[i] = {str(c).strip().upper(): _cell(i, c) for c in col_names}
            return records[i]

        kept = []
        for e in errors:
            rid, i = e["rule_id"], e.pop("df_pos")
            if not profile.enabled(rid) or not profile.applies(rid, _record(i)):
                continue
            e["severity"] = profile.severity(rid)
            e["message"] = profile.message(rid, e["message"])
            kept.append(e)
        errors = kept
        remaining = {(e["row"], e["column"]) for e in errors if e["rule"] == 12}
        spell_corrections = {k: v for k, v in spell_corrections.items() if k in remaining}

        # ══════════════════════════════════════════════════════════════════════
        # BUILD HIGHLIGHTED WORKBOOK
        # Apply fills to every error cell; optionally auto-correct spelling.
        # ══════════════════════════════════════════════════════════════════════
        ws_hl = wb.worksheets[0]
        for e in errors:
            ci   = _val_col_idx(col_names, e["column"])
            cell = ws_hl.cell(row=e["row"], column=ci)
            if e["rule"] == 1:
                cell.fill = _VAL_FILL_EMPTY
            elif e["rule"] == 12:
                cell.fill = _VAL_FILL_SPELL
            else:
                cell.fill = _VAL_FILL_LOGIC

        if auto_correct_spelling and spell_corrections:
            for (row_idx, col), pairs in spell_corrections.items():
                ci   = _val_col_idx(col_names, col)
                cell = ws_hl.cell(row=row_idx, column=ci)
                if cell.value and not str(cell.value).startswith("="):
                    new_val = str(cell.value)
                    for wrong, correct in pairs:
                        new_val = re.sub(
                            r'\b' + re.escape(wrong) + r'\b',
                            correct,
                            new_val,
                            flags=re.IGNORECASE,
                        )
                    cell.value = new_val
                    cell.fill = _VAL_FILL_FIXED   # green = corrected

        highlighted_bytes = workbook_to_bytes(wb)

        # ══════════════════════════════════════════════════════════════════════
        # BUILD TBA DETAILS EXCEL
        # Scan every cell for the literal value "TBA" and list them.
        # ══════════════════════════════════════════════════════════════════════
        tba_rows: list[dict] = []
        for col in col_names:
            ci_tba = _val_col_idx(col_names, col)
            for i in range(len(df)):
                v = _cell(i, col)
                if not _val_empty(v) and str(v).strip().upper() == "TBA":
                    orig_row = int(df.index[i]) + 2
                    sno_v_t = "UNKNOWN"
                    tag_v_t = "UNKNOWN"
                    if sno_col:
                        sv = _cell(i, sno_col, "")
                        if not _val_empty(sv):
                            try:
                                fsv = float(sv)
                                sno_v_t = str(int(fsv)) if float(fsv).is_integer() else str(fsv)
                            except Exception:
                                sno_v_t = str(sv).strip()
                    if tag_col:
                        tv = _cell(i, tag_col, "")
                        if not _val_empty(tv):
                            tag_v_t = str(tv).strip()
                    tba_rows.append({
                        "sno":    sno_v_t,
                        "tag":    tag_v_t,
                        "column": col,
                        "cell":   _val_addr(ci_tba, orig_row),
                    })

        tba_wb = openpyxl.Workbook()
        tba_ws = tba_wb.active
        tba_ws.title = "TBA Details"
        tba_hdrs   = ["S.NO", "TAG NO", "Column Name", "Cell"]
        tba_widths = [12, 28, 32, 12]
        for ci, (hdr_txt, w) in enumerate(zip(tba_hdrs, tba_widths), start=1):
            c = tba_ws.cell(row=1, column=ci, value=hdr_txt)
            c.fill = _VAL_HDR_FILL
            c.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            tba_ws.column_dimensions[get_column_letter(ci)].width = w
        tba_ws.row_dimensions[1].height = 22
        for ri, row in enumerate(tba_rows, start=2):
            rfill = _VAL_ROW_FILL_A if ri % 2 == 0 else _VAL_ROW_FILL_B
            for ci2, val in enumerate([row["sno"], row["tag"], row["column"], row["cell"]], start=1):
                c = tba_ws.cell(row=ri, column=ci2, value=val)
                c.font = Font(name="Calibri", size=11)
                c.fill = rfill
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            tba_ws.row_dimensions[ri].height = 20
        tba_ws.freeze_panes = "A2"
        tba_bytes = workbook_to_bytes(tba_wb)

        # ══════════════════════════════════════════════════════════════════════
        # DYNAMIC RULES — run active user-defined rules and merge results
        # ══════════════════════════════════════════════════════════════════════
        if dynamic_rules:
            from utils.dynamic_rules import run_dynamic_rules
            dyn_errors = run_dynamic_rules(
                df, dynamic_rules,
                sno_col=sno_col,
                tag_col=tag_col,
            )
            for e in dyn_errors:
                e["severity"] = "error"
            errors.extend(dyn_errors)

            # Highlight dynamic-rule error cells with the logic fill colour
            for e in dyn_errors:
                ci_d   = _val_col_idx(col_names, e["column"])
                cell_d = ws_hl.cell(row=e["row"], column=ci_d)
                cell_d.fill = _VAL_FILL_LOGIC
            # Rebuild highlighted bytes with dynamic fills applied
            highlighted_bytes = workbook_to_bytes(wb)

        # ══════════════════════════════════════════════════════════════════════
        # BUILD ERROR LOG EXCEL  (includes both predefined + dynamic errors)
        # Sheet 1: full error table  |  Sheet 2: summary
        # ══════════════════════════════════════════════════════════════════════
        _rule_labels = {
            1:  "Empty Cell Validation",
            2:  "Area Classification vs IS/NIS",
            3:  "Scope of Supply vs Vendor Package",
            4:  "TAG NO vs Instrument Type / Capitalisation",
            5:  "Power Supply Logic",
            6:  "Signal Type vs Junction Box",
            7:  "Range Validation",
            8:  "Unit Match",
            9:  "Fail Action",
            10: "Alarm Setpoint Order",
            11: "S.NO Order",
            12: "Spelling Check",
        }

        log_wb = openpyxl.Workbook()
        rpt_ws = log_wb.active
        rpt_ws.title = "Validation Report"

        _hfont = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        _dfont = Font(name="Calibri", size=11)
        _c_aln = Alignment(horizontal="center", vertical="center", wrap_text=True)

        log_cols   = ["S.NO", "TAG NO", "Column", "Cell", "Source", "Error Message", "Severity"]
        log_widths = [12, 24, 28, 12, 14, 80, 14]

        for ci, (hdr_txt, w) in enumerate(zip(log_cols, log_widths), start=1):
            c = rpt_ws.cell(row=1, column=ci, value=hdr_txt)
            c.fill = _VAL_HDR_FILL
            c.font = _hfont
            c.alignment = _c_aln
            rpt_ws.column_dimensions[get_column_letter(ci)].width = w
        rpt_ws.row_dimensions[1].height = 22

        for ri, e in enumerate(errors, start=2):
            rfill = _VAL_ROW_FILL_A if ri % 2 == 0 else _VAL_ROW_FILL_B
            src_label = "Dynamic" if e.get("source") == "dynamic" else "Predefined"
            vals = [
                e["sno"], e["tag"], e["column"], e["cell"],
                src_label, e["message"], e.get("severity", "error").title(),
            ]
            for ci2, val in enumerate(vals, start=1):
                c = rpt_ws.cell(row=ri, column=ci2, value=val)
                c.font      = _dfont
                c.fill      = rfill
                c.alignment = _c_aln
            rpt_ws.row_dimensions[ri].height = 20
        rpt_ws.freeze_panes = "A2"

        # Summary sheet
        sum_ws = log_wb.create_sheet("Summary")
        sum_ws.column_dimensions["A"].width = 48
        sum_ws.column_dimensions["B"].width = 10

        title_font = Font(name="Calibri", size=14, bold=True, color="1B5EA7")
        h2_font    = Font(name="Calibri", size=11, bold=True)
        d_font     = Font(name="Calibri", size=11)

        pred_ct = len([e for e in errors if e.get("source") != "dynamic"])
        dyn_ct  = len([e for e in errors if e.get("source") == "dynamic"])
        rows_with_err = len({e["row"] for e in errors})

        sum_ws.cell(row=1, column=1, value="IODB Validation Summary").font = title_font
        sum_ws.cell(row=2, column=1, value=f"Total Errors:           {len(errors)}").font = h2_font
        sum_ws.cell(row=3, column=1, value=f"  Predefined:           {pred_ct}").font = d_font
        sum_ws.cell(row=4, column=1, value=f"  Dynamic (user rules): {dyn_ct}").font  = d_font
        sum_ws.cell(row=5, column=1, value=f"Rows with Errors:       {rows_with_err}").font = d_font

        from collections import Counter
        rule_ct: dict = {}
        for e in errors:
            if e.get("source") == "dynamic":
                key = f"[Dynamic] {e.get('rule_name', e['rule'])}"
            else:
                key = f"Rule {e['rule']}: {_rule_labels.get(e['rule'], '')}"
            rule_ct[key] = rule_ct.get(key, 0) + 1

        sum_ws.cell(row=7, column=1, value="Errors by Rule").font = h2_font
        sum_ws.cell(row=7, column=2, value="Count").font = h2_font
        for sri, (rn, cnt) in enumerate(sorted(rule_ct.items(), key=lambda x: str(x[0])), start=8):
            sum_ws.cell(row=sri, column=1, value=str(rn)).font = d_font
            sum_ws.cell(row=sri, column=2, value=cnt).font = d_font

        # which rule configuration produced this report
        info = profile.info()
        sev = Counter(e.get("severity", "error") for e in errors)
        lines = [("Validation Profile", info["name"] + ("  (CUSTOM - not the iEZ default rules)" if info["custom"] else "")),
                 ("Profile Version", info["version"]), ("Validation Date", datetime.now().strftime("%d.%m.%Y %H:%M")),
                 ("Total Records", len(df)), ("Enabled Rules", info["enabled_rules"]), ("Disabled Rules", info["disabled_rules"]),
                 ("Modified Rules", info["modified_rules"]), ("Errors", sev["error"]), ("Warnings", sev["warning"]),
                 ("Information", sev["information"]), ("Disabled", ", ".join(info["disabled"]) or "None"),
                 ("Modified", ", ".join(info["modified"]) or "None")]
        info_ws = log_wb.create_sheet("Rule Profile")
        info_ws.column_dimensions["A"].width = 24
        info_ws.column_dimensions["B"].width = 90
        for ri, (label, value) in enumerate(lines, start=1):
            info_ws.cell(row=ri, column=1, value=label).font = h2_font
            c = info_ws.cell(row=ri, column=2, value=value)
            c.font = d_font
            c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        if info["custom"]:
            for ri, (rid, o) in enumerate(profile.config["rules"].items(), start=len(lines) + 2):
                info_ws.cell(row=ri, column=1, value=f"Rule {rid} settings").font = d_font
                info_ws.cell(row=ri, column=2, value=json.dumps(o, ensure_ascii=False)[:32000]).alignment = Alignment(wrap_text=True, vertical="top")

        log_bytes = workbook_to_bytes(log_wb)

        return log_bytes, highlighted_bytes, tba_bytes, errors, None

    except ValueError as exc:
        if type(exc).__name__ == "ProfileError":
            return None, None, None, [], str(exc)
        import traceback
        return None, None, None, [], f"Validation failed: {exc}\n{traceback.format_exc()}"
    except Exception as exc:
        import traceback
        return None, None, None, [], f"Validation failed: {exc}\n{traceback.format_exc()}"
