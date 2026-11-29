"""
coversheet_mdl_extract.py - read a Master Document List (Excel or PDF) for the Coversheet Builder.

Used only by routers/coversheet_builder.py. The project MDL register (utils/mdl_parser.py,
services/mdl_service.py) is not touched.

    Excel (.xlsx / .xlsm / .xls)  header row found by NAME (synonyms + fuzzy matching), never by position; among several
                                  possible header rows the one with real document numbers under it is used
    Two number columns            the WABAG / contractor number is the document number, the client's number is kept
                                  beside it; a row that only has the client number uses it and says so
    Struck-through / hidden rows  read, and flagged
    PDF with a text layer         tables page by page; continued tables and repeated headers handled;
                                  falls back to text lines when no table header is found
    Scanned PDF                   OCR (tesseract) of the page images, then the text-line rules

Every record carries flags:
    error    the record cannot be used yet (document number or name missing)
    warning  check it (duplicate number, value read from text lines / OCR, joined multi-line text ...)
    info     a preferred value is missing (description)
Nothing is invented: a value that is not in the MDL stays empty and is flagged.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from typing import Any, Optional
from xml.etree import ElementTree

FIELDS = ("document_number", "client_document_number", "document_name", "document_description", "revision", "document_type",
          "discipline")

SYNONYMS: dict[str, tuple[str, ...]] = {
    "document_number": ("doc no", "document no", "document number", "doc number", "drawing no", "drawing number", "dwg no",
                        "dwg number", "document ref", "doc ref", "document reference", "document code", "doc code no",
                        "document id", "doc id", "deliverable no", "deliverable number", "client doc no",
                        "client document no", "client document number", "contractor doc no", "vendor doc no",
                        "doc nos", "document nos"),
    "document_name": ("document name", "doc name", "document title", "doc title", "title", "drawing title",
                      "deliverable", "deliverable name", "deliverable title", "name of document", "title of document",
                      "drawing name", "document"),
    "document_description": ("description", "document description", "doc description", "brief description",
                             "details", "scope", "description of document"),
    "revision": ("rev", "revision", "rev no", "revision no", "revision number", "current rev", "current revision",
                 "latest rev", "latest revision", "rev status"),
    "document_type": ("doc type", "document type", "type", "category", "doc category", "document category",
                      "doc class", "document class", "class", "catg", "doc catg", "approval catg"),
    "discipline": ("discipline", "dept", "department"),
}
_PRIORITY = ("document_number", "document_name", "document_description", "revision", "document_type", "discipline")
_NUMBERISH = {"no", "number", "nos", "ref", "id", "code"}

DOC_NO_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]{2,}(?:[-/_.][A-Za-z0-9]{1,}){2,})(?![A-Za-z0-9])")
_REV_TOKEN = re.compile(r"^(?:r(?:ev)?\.?\s*)?([0-9]{1,2}|[a-z])$", re.I)
_ERRORS = {"#ref!", "#n/a", "#value!", "#name?", "#div/0!", "#null!", "#num!"}

MAX_PDF_PAGES = 80
MAX_OCR_PAGES = 15


class MdlExtractError(Exception):
    """User-facing problem with the MDL file (message shown as-is)."""


# ── text helpers ──────────────────────────────────────────────────────────────
def norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def clean(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    t = re.sub(r"\s+", " ", str(value).replace(" ", " ")).strip()
    return "" if t.lower() in _ERRORS else t


def header_field(text: Any) -> tuple[Optional[str], int]:
    """(field, score) for a header cell. Exact synonym 100; all words of a multi-word synonym present 92; fuzzy >= 88."""
    n = norm(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(text or "")))          # "DocumentDescription" -> "document description"
    if not n or len(n) > 60:
        return None, 0
    toks = n.split()
    for f in _PRIORITY:
        if n in SYNONYMS[f]:
            return f, 100
    best: tuple[Optional[str], int] = (None, 0)
    for f in _PRIORITY:
        for s in SYNONYMS[f]:
            st = s.split()
            if len(st) >= 2 and all(t in toks for t in st) and len(toks) <= len(st) + 3:
                if f != "document_number" and _NUMBERISH & set(toks) and not (_NUMBERISH & set(st)):
                    continue
                if 92 > best[1]:
                    best = (f, 92)
            elif len(st) == 1 and st[0] in toks and len(toks) <= 3 and st[0] not in ("document", "type", "class"):
                if f != "document_number" and (_NUMBERISH | {"date"}) & set(toks):
                    continue
                if 90 > best[1]:
                    best = (f, 90)
    if best[0]:
        return best
    try:
        from rapidfuzz import fuzz
        for f in _PRIORITY:
            for s in SYNONYMS[f]:
                if len(s) >= 6:
                    sc = fuzz.token_sort_ratio(n, s)
                    if sc >= 88 and sc > best[1]:
                        best = (f, int(sc))
    except Exception:                                                   # pragma: no cover
        pass
    return best


def _number_rank(header: str) -> int:
    """Which of several number columns is the document's own number: WABAG, then contractor, then unqualified, then client."""
    t = set(header.split())
    if "wabag" in t:
        return 4
    if "contractor" in t:
        return 3
    if "client" in t:
        return 0
    return 1 if "vendor" in t else 2


def detect_header(row: list[Any]) -> Optional[dict[str, int]]:
    """{field: column index} when the row is a document-list header (needs a number column and a name/description)."""
    cand: list[tuple[int, str, int]] = []
    numbers: list[tuple[int, int, int, bool]] = []                        # (rank, score, column, is the client's)
    for i, cell in enumerate(row):
        f, sc = header_field(cell)
        if f == "document_number":
            n = norm(cell)
            numbers.append((_number_rank(n), sc, i, "client" in n.split()))
        elif f:
            if f == "revision" and {"latest", "current"} & set(norm(cell).split()):
                sc += 5
            cand.append((sc, f, i))
    cols: dict[str, int] = {}
    used: set[int] = set()
    if numbers:
        numbers.sort(key=lambda x: (-x[0], -x[1], x[2]))
        cols["document_number"] = numbers[0][2]
        used.add(numbers[0][2])
        client = next((x for x in numbers[1:] if x[3]), None)
        if client:
            cols["client_document_number"] = client[2]
            used.add(client[2])
    for sc, f, i in sorted(cand, key=lambda x: (-x[0], _PRIORITY.index(x[1]))):
        if f not in cols and i not in used:
            cols[f] = i
            used.add(i)
    if "document_number" in cols and ("document_name" in cols or "document_description" in cols):
        return cols
    return None


def is_doc_code(text: str) -> bool:
    """A value that is clearly a document number (not a serial number, a date or a word): used to choose between columns."""
    t = text.strip()
    if not looks_doc_no(t) or len(t) < 4 or re.match(r"\d{4}-\d{2}-\d{2}", t) or re.fullmatch(r"[\d.,]+", t):
        return False
    return bool(re.search(r"[A-Za-z]", t)) or len(re.findall(r"[-/_]", t)) >= 2


def looks_doc_no(text: str) -> bool:
    t = text.strip()
    return bool(t) and len(t) >= 3 and any(ch.isdigit() for ch in t) and len(t) <= 80


def rid_for(doc_no: str, name: str, n: int) -> str:
    h = hashlib.sha1(f"{doc_no.lower()}|{name.lower()}".encode()).hexdigest()[:14]
    return f"r{h}" if n == 1 else f"r{h}-{n}"


# ── record building ───────────────────────────────────────────────────────────
def _record(values: dict[str, str], source: str, method: str, extra_flags: list[dict] | None = None) -> dict:
    rec = {f: clean(values.get(f, "")) for f in FIELDS}
    rec.update(source=source, method=method, edited=False, flags=list(extra_flags or []))
    return rec


def finalize(records: list[dict], name_from_description: bool) -> list[dict]:
    """Ids, duplicate and completeness flags."""
    counts: dict[str, int] = {}
    for r in records:
        k = r["document_number"].strip().lower()
        if k:
            counts[k] = counts.get(k, 0) + 1
    seen: dict[str, int] = {}
    for r in records:
        reflag(r, counts, name_from_description)
        key = f"{r['document_number'].lower()}|{r['document_name'].lower()}"
        seen[key] = seen.get(key, 0) + 1
        r["id"] = rid_for(r["document_number"], r["document_name"], seen[key])
    return records


def reflag(r: dict, counts: Optional[dict[str, int]] = None, name_from_description: bool = False) -> dict:
    """Recompute completeness flags (keeps the extraction-method flags)."""
    keep = [f for f in r.get("flags", []) if f.get("kind") == "method"]
    flags = list(keep)
    if not r["document_number"].strip():
        flags.append({"level": "error", "field": "document_number", "message": "Document number missing"})
    elif not looks_doc_no(r["document_number"]):
        flags.append({"level": "warning", "field": "document_number", "message": "Unusual document number - check it"})
    if not r["document_name"].strip():
        flags.append({"level": "error", "field": "document_name", "message": "Document name missing"})
    if not r["document_description"].strip():
        flags.append({"level": "info", "field": "document_description",
                      "message": "No separate description in the MDL" if name_from_description else "Description missing"})
    n = (counts or {}).get(r["document_number"].strip().lower(), 0)
    if n > 1:
        flags.append({"level": "warning", "field": "document_number", "message": f"Document number appears {n} times in the MDL"})
    if r.get("edited"):
        flags.append({"level": "info", "field": "", "message": "Corrected by the user"})
    r["flags"] = flags
    r["status"] = "error" if any(f["level"] == "error" for f in flags) else (
        "warning" if any(f["level"] == "warning" for f in flags) else "ok")
    return r


_CLIENT_ONLY = "No WABAG / contractor document number in this row - the client document number is used"
_STRUCK = "Struck through in the MDL - it may be deleted; check before using it"
_HIDDEN = "In a hidden row of the MDL sheet"


def _use_client_number(vals: dict[str, str]) -> Optional[dict]:
    """A row with only the client's number is still a document: that number is used, and the record says so."""
    own, client = vals.get("document_number", ""), vals.get("client_document_number", "")
    if not looks_doc_no(own) and is_doc_code(client):
        vals["document_number"] = client
        return {"level": "warning", "field": "document_number", "message": _CLIENT_ONLY, "kind": "method"}
    return None


def _from_rows(rows: list[list[Any]], cols: dict[str, int], source: str, method: str,
               method_flag: Optional[dict] = None, struck: Optional[set] = None, hidden: Optional[set] = None,
               first_row: int = 1) -> tuple[list[dict], int]:
    """Records from data rows under a header. Rows without a document number are headings / notes."""
    out, skipped = [], 0
    width = max(cols.values()) + 1
    for offset, row in enumerate(rows):
        row = list(row) + [None] * max(0, width - len(row))
        vals = {f: clean(row[i]) for f, i in cols.items()}
        if detect_header(row):
            continue                                            # a repeated header (continued table)
        fallback = _use_client_number(vals)
        dn = vals.get("document_number", "")
        if not dn:
            if any(clean(v) for v in row):
                skipped += 1
            continue
        if not looks_doc_no(dn) and not (vals.get("document_name") or vals.get("document_description")):
            skipped += 1
            continue
        flags = [f for f in (method_flag, fallback) if f]
        number = first_row + offset
        if struck and number in struck:
            flags.append({"level": "warning", "field": "", "message": _STRUCK, "kind": "method"})
        if hidden and number in hidden:
            flags.append({"level": "info", "field": "", "message": _HIDDEN, "kind": "method"})
        out.append(_record(vals, source, method, flags))
    return out, skipped


def _apply_name_rule(records: list[dict], cols: dict[str, int]) -> bool:
    """An MDL with only a DESCRIPTION column uses it for the document name (the title); description stays empty."""
    if "document_name" in cols or "document_description" not in cols:
        return False
    for r in records:
        r["document_name"], r["document_description"] = r["document_description"], ""
    return True


def _column_report(cols: dict[str, int], headers: list[Any], name_from_description: bool) -> list[dict]:
    rep = []
    for f in FIELDS:
        if f in cols:
            h = clean(headers[cols[f]]) if cols[f] < len(headers) else ""
            rep.append({"field": f, "header": h, "column": cols[f] + 1})
        else:
            rep.append({"field": f, "header": "", "column": None})
    if name_from_description:
        for r in rep:
            if r["field"] == "document_name":
                r["header"] = next((x["header"] for x in rep if x["field"] == "document_description"), "") + " (used as name)"
                r["column"] = cols["document_description"] + 1
            if r["field"] == "document_description":
                r["header"], r["column"] = "", None
    return rep


# ── Excel ─────────────────────────────────────────────────────────────────────
MAX_ROWS, MAX_COLS = 20000, 60


def _excel_sheets(data: bytes, ext: str) -> list[dict]:
    """[{name, rows, struck: {row: {column index}}, visible, path}] - cell values, plus which cells are struck through."""
    if ext == "xls":
        try:
            import xlrd
            book = xlrd.open_workbook(file_contents=data)
        except Exception as exc:
            raise MdlExtractError(f"The .xls file could not be opened: {exc}")
        return [{"name": sh.name, "rows": [sh.row_values(r) for r in range(min(sh.nrows, MAX_ROWS))], "struck": {},
                 "visible": not getattr(sh, "visibility", 0), "path": None} for sh in book.sheets()]
    try:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise MdlExtractError(f"The Excel file could not be opened (it may be corrupted or password protected): {exc}")
    out = []
    for ws in wb.worksheets:
        rows, struck = [], {}
        for number, cells in enumerate(ws.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLS), start=1):
            values = []
            for i, cell in enumerate(cells):
                value = cell.value
                values.append(value)
                if value is not None and getattr(getattr(cell, "font", None), "strike", False):
                    struck.setdefault(number, set()).add(i)
            rows.append(values)
        out.append({"name": ws.title, "rows": rows, "struck": struck, "visible": ws.sheet_state == "visible",
                    "path": getattr(ws, "_worksheet_path", None)})
    wb.close()
    return out


def _hidden_rows(data: bytes, path: Optional[str]) -> set[int]:
    """Row numbers marked hidden in one worksheet (streamed from the file; empty if it cannot be told)."""
    if not path:
        return set()
    out: set[int] = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z, z.open(path) as f:
            number = 0
            for _event, el in ElementTree.iterparse(f):
                if el.tag.endswith("}row"):
                    number = int(el.get("r") or number + 1)
                    if el.get("hidden") in ("1", "true"):
                        out.add(number)
                    el.clear()
    except Exception:
        return set()
    return out


def _find_list(sheets: list[dict]) -> Optional[tuple]:
    """
    The sheet and header row of the document list. Title blocks can look like a header, so every candidate is judged by what
    is under it: first the number of rows holding a real document number, then a visible sheet, an "MDL" name, more columns.
    """
    best = None
    for sheet in sheets:
        name = sheet["name"]
        if name.strip().lower() == "cover":
            continue
        rows = sheet["rows"]
        for i, row in enumerate(rows[:40]):
            cols = detect_header(row)
            if not cols:
                continue
            records, _ = _from_rows(rows[i + 1:], cols, name, "excel")
            real = sum(1 for r in records if is_doc_code(r["document_number"]))
            score = (real > 0, sheet["visible"], real, "mdl" in name.lower(), bool(records), len(cols))
            if best is None or score > best[0]:
                best = (score, sheet, i, cols)
    return best


def extract_excel(data: bytes, filename: str) -> dict:
    ext = filename.rsplit(".", 1)[-1].lower()
    best = _find_list(_excel_sheets(data, ext))
    if best is None:
        raise MdlExtractError("No document list was found: no sheet has a header row with a document-number column and a "
                              "document name / title / description column. Check the file, or add the documents manually.")
    _, sheet_info, hi, cols = best
    sheet, rows = sheet_info["name"], sheet_info["rows"]
    keys = {i for f, i in cols.items() if f in ("document_number", "client_document_number", "document_name", "document_description")}
    struck = {n for n, columns in sheet_info["struck"].items() if columns & keys}
    hidden = _hidden_rows(data, sheet_info["path"])
    records, skipped = _from_rows(rows[hi + 1:], cols, f"{sheet}", "excel", struck=struck, hidden=hidden, first_row=hi + 2)
    if not records:
        raise MdlExtractError(f"Sheet '{sheet}' has the document-list columns but no rows with a document number.")
    notes = []
    for message, text in ((_STRUCK, "struck through (possibly deleted)"), (_HIDDEN, "in hidden rows of the sheet"),
                          (_CLIENT_ONLY, "listed with a client document number only")):
        n = sum(1 for r in records if any(f["message"] == message for f in r["flags"]))
        if n:
            notes.append(f"{n} document(s) are {text}.")
    nfd = _apply_name_rule(records, cols)
    finalize(records, nfd)
    return {"source_type": "excel", "file_name": filename, "sheet": sheet, "header_row": hi + 1, "pages": None,
            "method": "excel", "columns": _column_report(cols, rows[hi], nfd), "name_from_description": nfd,
            "records": records, "rows_ignored": skipped, "notes": notes}


# ── PDF ───────────────────────────────────────────────────────────────────────
def _clean_table(tbl: list[list[Any]]) -> list[list[str]]:
    return [[clean(c) for c in row] for row in tbl if row and any(clean(c) for c in row)]


def _text_line_records(lines: list[tuple[int, str]], method: str, flag_msg: str) -> list[dict]:
    """Document records from free text lines: a document-number token, the rest of the line is the name."""
    out = []
    for page, line in lines:
        m = DOC_NO_RE.search(line)
        if not m or not any(ch.isdigit() for ch in m.group(1)):
            continue
        dn = m.group(1)
        if re.fullmatch(r"[0-9./\-]+", dn):                    # dates / plain numbers
            continue
        rest = (line[:m.start()] + " " + line[m.end():]).strip()
        rest = re.sub(r"^\d{1,4}[.)]?\s+", "", rest)            # leading serial number
        toks = rest.split()
        rev = ""
        if toks and _REV_TOKEN.match(toks[-1]) and len(toks) > 2:
            rev = toks.pop()
        name = " ".join(toks).strip(" -:|")
        if len(name) < 3:
            continue
        out.append(_record({"document_number": dn, "document_name": name, "revision": rev}, f"page {page}", method,
                           [{"level": "warning", "field": "", "message": flag_msg, "kind": "method"}]))
    return out


def _ocr_lines(data: bytes, npages: int) -> list[tuple[int, str]]:
    try:
        import pypdfium2 as pdfium
        import pytesseract
    except Exception as exc:
        raise MdlExtractError(f"This PDF has no text layer and OCR is not available on the server ({exc}). "
                              "Upload the MDL as Excel, or add the documents manually.")
    lines: list[tuple[int, str]] = []
    pdf = pdfium.PdfDocument(data)
    try:
        for i in range(min(len(pdf), MAX_OCR_PAGES)):
            img = pdf[i].render(scale=300 / 72).to_pil()
            try:
                d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            except Exception as exc:
                raise MdlExtractError(f"OCR failed on page {i + 1}: {exc}")
            groups: dict[tuple, list[tuple[int, int, str]]] = {}
            for k, word in enumerate(d["text"]):
                if word and word.strip():
                    key = (d["block_num"][k], d["par_num"][k], d["line_num"][k])
                    groups.setdefault(key, []).append((d["top"][k], d["left"][k], word.strip()))
            H = img.height
            for words in sorted(groups.values(), key=lambda ws: min(w[0] for w in ws)):
                top = min(w[0] for w in words)
                if 0.05 * H <= top <= 0.95 * H:                    # page header / footer bands are not records
                    lines.append((i + 1, " ".join(w[2] for w in sorted(words, key=lambda w: w[1]))))
    finally:
        pdf.close()
    return lines


def _password_protected(data: bytes) -> bool:
    """True when the PDF needs a password to be read (a PDF that only restricts printing / copying opens with an empty one)."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return bool(reader.is_encrypted) and not reader.decrypt("")
    except Exception:
        return False                                             # unreadable for another reason: reported by the opener


def extract_pdf(data: bytes, filename: str) -> dict:
    try:
        import pdfplumber
    except Exception as exc:                                            # pragma: no cover
        raise MdlExtractError(f"PDF support is not installed on the server: {exc}")
    if _password_protected(data):
        raise MdlExtractError("This PDF is password-protected. Upload an unlocked (accessible) copy of the MDL.")
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
        len(pdf.pages)                                           # a damaged file often fails only when the pages are read
    except Exception as exc:
        raise MdlExtractError(f"Invalid PDF file: it is corrupted or not a real PDF ({str(exc) or type(exc).__name__}).")
    notes: list[str] = []
    records: list[dict] = []
    skipped = 0
    header_cols: Optional[dict[str, int]] = None
    header_row: list[str] = []
    header_width = 0
    chars = 0
    text_lines: list[tuple[int, str]] = []
    with pdf:
        npages = len(pdf.pages)
        if npages > MAX_PDF_PAGES:
            notes.append(f"Only the first {MAX_PDF_PAGES} of {npages} pages were read.")
        for pno, page in enumerate(pdf.pages[:MAX_PDF_PAGES], start=1):
            chars += len(page.chars)
            h = float(page.height)
            try:
                words_lines = page.extract_text_lines()
            except Exception:
                words_lines = []
            for ln in words_lines:
                if 0.05 * h <= ln["top"] <= 0.95 * h:             # page header / footer bands are not records
                    text_lines.append((pno, ln["text"]))
            tables = []
            try:
                tables = page.extract_tables() or []
                if not tables:
                    tables = page.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"}) or []
            except Exception:
                tables = []
            for tbl in tables:
                rows = _clean_table(tbl)
                if not rows:
                    continue
                start = 0
                for i, row in enumerate(rows[:8]):
                    cols = detect_header(row)
                    if cols:
                        header_cols, header_row, header_width, start = cols, row, len(row), i + 1
                        break
                else:
                    if header_cols is None or abs(len(rows[0]) - header_width) > 1:
                        continue                                    # a table that is not the document list
                prev = None
                for row in rows[start:]:
                    width = max(header_cols.values()) + 1
                    row = row + [""] * max(0, width - len(row))
                    vals = {f: row[i] for f, i in header_cols.items()}
                    if detect_header(row):
                        continue
                    fallback = _use_client_number(vals)
                    if not vals.get("document_number"):
                        txt = [v for v in (vals.get("document_name"), vals.get("document_description")) if v]
                        other = [c for j, c in enumerate(row) if c and j not in header_cols.values()]
                        if prev is not None and txt and not other and prev["source"] == f"page {pno}":
                            for f in ("document_name", "document_description"):
                                if vals.get(f):
                                    prev[f] = (prev[f] + " " + vals[f]).strip()
                            if not any(x.get("message", "").startswith("Text continued") for x in prev["flags"]):
                                prev["flags"].append({"level": "warning", "field": "", "kind": "method",
                                                      "message": "Text continued on the next line was joined - check it"})
                        elif txt and vals.get("revision"):
                            # a title with a revision but no number is a document with a gap, not a heading: keep and flag it
                            prev = _record(vals, f"page {pno}", "pdf-table")
                            records.append(prev)
                        elif any(row):
                            skipped += 1
                        continue
                    if not looks_doc_no(vals["document_number"]):
                        skipped += 1
                        continue
                    prev = _record(vals, f"page {pno}", "pdf-table", [fallback] if fallback else None)
                    records.append(prev)
    method = "pdf-table"
    nfd = False
    columns = []
    if records:
        nfd = _apply_name_rule(records, header_cols)
        columns = _column_report(header_cols, header_row, nfd)
    elif chars >= 40:
        method = "pdf-text"
        records = _text_line_records(text_lines, method, "Read from text lines (no table header found) - check it")
        notes.append("No document table with recognisable headers was found; documents were read from text lines.")
    else:
        method = "ocr"
        records = _text_line_records(_ocr_lines(data, npages), method, "Read by OCR from a scanned page - check every value")
        notes.append("The PDF has no text layer (scanned); documents were read by OCR.")
    if not records:
        raise MdlExtractError("No document records could be read from this PDF. "
                              + ("It looks scanned and OCR found no document numbers. " if method == "ocr" else "")
                              + "Upload the MDL as Excel, or add the documents manually in the review table.")
    finalize(records, nfd)
    return {"source_type": "pdf", "file_name": filename, "sheet": None, "header_row": None, "pages": npages,
            "method": method, "columns": columns, "name_from_description": nfd, "records": records,
            "rows_ignored": skipped, "notes": notes}


# ── entry point ───────────────────────────────────────────────────────────────
def extract(data: bytes, filename: str) -> dict:
    if not data:
        raise MdlExtractError("The uploaded MDL file is empty.")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("xlsx", "xlsm", "xls"):
        res = extract_excel(data, filename)
    elif ext == "pdf" or data[:4] == b"%PDF":
        if data[:4] != b"%PDF":
            raise MdlExtractError("The file has a .pdf name but is not a PDF.")
        res = extract_pdf(data, filename)
    else:
        raise MdlExtractError("Unsupported MDL file type. Upload an Excel (.xlsx, .xlsm, .xls) or PDF file.")
    recs = res["records"]
    res["summary"] = {
        "records": len(recs),
        "errors": sum(1 for r in recs if r["status"] == "error"),
        "warnings": sum(1 for r in recs if r["status"] == "warning"),
        "duplicates": len({r["document_number"].lower() for r in recs
                           if any("appears" in f["message"] for f in r["flags"])}),
        "missing_description": sum(1 for r in recs if not r["document_description"]),
    }
    return res
