"""
Headings of IODB Format R4 (60 columns) that differ from the earlier formats.

Every module keeps its own heading lookup; these helpers hold what they share. Earlier IODBs behave as before.
"""
import re

R4_EQUIPMENT = "LINE NUMBER / EQUIPMENT DESCRIPTION"      # one column for the line number or the equipment description
_ISNIS_HEADINGS = ("ISNISTYPE", "ISNIS", "ISNISCLASS")
_R4_MARKERS = ("FOFC", "PREVJUNCTIONBOX", "LINENUMBEREQUIPMENTDESCRIPTION")


def key(name) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(name).upper())


def is_r4(columns) -> bool:
    """True when the IODB has the Format R4 headings."""
    have = {key(c) for c in columns}
    return any(m in have for m in _R4_MARKERS)


def isnis_column(df):
    """
    The column that states IS / NIS: IS/NIS TYPE where the IODB has one. Format R4 has none and holds IS / NIS in
    AREA CLASSIFICATION; that column counts only when it really contains IS or NIS (earlier formats write
    SAFE AREA / HAZARDOUS there). None when neither applies.
    """
    by_key = {}
    for c in df.columns:
        by_key.setdefault(key(c), c)
    explicit = next((by_key[k] for k in _ISNIS_HEADINGS if k in by_key), None)
    if explicit is not None:
        return explicit
    area = by_key.get("AREACLASSIFICATION")
    if area is None:
        return None
    values = df[area].dropna().astype(str).str.strip().str.upper()
    return area if values.isin(["IS", "NIS"]).any() else None


def area_class_column(df):
    """AREA CLASSIFICATION when it holds an area classification, i.e. it is not the IS / NIS column."""
    area = next((c for c in df.columns if key(c) == "AREACLASSIFICATION"), None)
    return None if area is None or area == isnis_column(df) else area
