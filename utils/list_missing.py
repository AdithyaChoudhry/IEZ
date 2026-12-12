"""
list_missing.py - blank cells of the Instrument List / I/O List output table: the Missing Data Review and the optional TBA filling.

    read_list_iodb(file)                              the IODB twice: as every module reads it, and with NA / N/A kept as text
    missing_review(df, selected_columns, filters)     which cells of the output are blank, and whose they are
    fill_tba(table, tba_columns, selected_columns)    "TBA" into the blank cells of the chosen columns of the output table only

Both work on the table generators.prepare_list_rows() hands to the Excel writer and share one definition of blank, so the review and the
workbook cannot disagree. The IODB, its filtered rows (IO_BASIS, I/O Summary) and non-blank values are never changed.
"""
from __future__ import annotations

import pandas as pd

from utils.file_handler import NA_TEXT, read_iodb
from utils.iodb_headers import key

TBA = "TBA"

# the IODB columns that identify a record in the review (they need not be selected for output)
_IDENTITY = {"tag": ("TAGNO", "TAGNUMBER", "TAG"), "loop": ("LOOPNUMBER", "LOOPNO", "LOOP"),
             "signal": ("SIGNALDESCRIPTION", "SIGNALDESC"), "io": ("SIGNALIOTYPE", "IOTYPE", "SIGNALTYPE")}


def read_list_iodb(uploaded_file):
    """
    -> (df, written, error). `df` is the IODB as every module reads it (filters, IO_BASIS, I/O Summary). `written` is the same rows with
    the texts NA / N/A kept, which the list itself prints: they are engineering information, not missing data.
    """
    df, err = read_iodb(uploaded_file)
    if err:
        return None, None, err
    written, err = read_iodb(uploaded_file, keep_na_text=True)
    return (None, None, err) if err else (df, written, None)


def restore_na_text(table: pd.DataFrame, written: pd.DataFrame | None) -> pd.DataFrame:
    """The output table with NA / N/A put back into the cells the reader had emptied; no other cell is touched."""
    if written is None:
        return table
    out = table
    for col in table.columns:
        if col not in written.columns:
            continue
        source = written[col].reindex(table.index)
        mask = table[col].isna() & source.isin(NA_TEXT)
        if mask.any():
            if out is table:
                out = table.copy()
            values = out[col].astype(object)
            values[mask] = source[mask]
            out[col] = values
    return out


def blank_mask(values: pd.Series) -> pd.Series:
    """True for a missing value (None, NaN, NaT, NA) or text of nothing but spaces. 0, FALSE, "-", "N/A" and "TBA" are values."""
    return values.isna() | (values.astype(str).str.strip() == "")


def fill_tba(table: pd.DataFrame, tba_columns: list | None, selected_columns: list) -> tuple[pd.DataFrame, int, str | None]:
    """-> (table with TBA in the blank cells of `tba_columns`, number of cells filled, error)."""
    wanted = list(dict.fromkeys(tba_columns or []))
    unknown = [str(c) for c in wanted if c not in selected_columns]
    if unknown:
        return table, 0, f"TBA was requested for columns that are not in the output: {', '.join(unknown)}."
    filled, out = 0, table
    for col in wanted:
        if col not in table.columns:                      # selected, but this IODB has no such column: nothing to fill
            continue
        mask = blank_mask(table[col])
        n = int(mask.sum())
        if n:
            if out is table:
                out = table.copy()
            values = out[col].astype(object)
            values[mask] = TBA
            out[col] = values
            filled += n
    return out, filled, None


def _text(v) -> str:
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def missing_review(df: pd.DataFrame, selected_columns: list, filters: dict | None = None,
                   written: pd.DataFrame | None = None) -> tuple[dict | None, str | None]:
    """-> (review, error). `records` are the output records with a blank cell; each column lists the positions of its records there."""
    from utils.generators import prepare_list_rows

    filtered, table, err = prepare_list_rows(df, selected_columns, filters, written)
    if err:
        return None, err
    masks = {c: blank_mask(table[c]).to_numpy() for c in table.columns}
    positions: dict = {}                                  # output position -> position in `records`
    any_blank = pd.DataFrame(masks).to_numpy().any(axis=1)
    by_key: dict = {}
    for c in filtered.columns:
        by_key.setdefault(key(c), c)
    identity = {name: next((filtered[by_key[k]].tolist() for k in keys if k in by_key), None) for name, keys in _IDENTITY.items()}
    records = []
    for i in any_blank.nonzero()[0].tolist():
        positions[i] = len(records)
        records.append({"row": i + 2,                     # row of the list sheet (row 1 = headings)
                        **{name: _text(values[i]) if values is not None else "" for name, values in identity.items()}})
    columns = []
    for c, mask in masks.items():
        hits = [positions[i] for i in mask.nonzero()[0].tolist()]
        if hits:
            columns.append({"name": str(c), "count": len(hits), "records": hits})
    return {"total_records": len(table), "selected_columns": [str(c) for c in table.columns],
            "total_blank_cells": sum(c["count"] for c in columns), "records_with_blanks": len(records),
            "columns": columns, "records": records}, None
