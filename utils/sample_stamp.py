"""
sample_stamp.py - takes the "SAMPLE" stamp of the source datasheet templates out of a generated datasheet workbook.

    remove_sample_stamps(xlsx)          -> the workbook without any drawing shape whose whole text is SAMPLE
    clean_output(data, file name)       the last step of datasheet generation: a workbook or a .zip of workbooks
    remove_sample_stamps_in_zip(zip)    -> the same for every workbook inside a .zip of datasheets

The templates carry the stamp as a DrawingML WordArt shape on top of the sheet, next to the logos. Only a shape (xdr:sp) whose
complete text is the single word SAMPLE (any case, spaces and line breaks ignored, text may be split over several runs) is removed,
together with its anchor when nothing else is in it. Pictures, other shapes and text boxes ("SAMPLE POINT", "SAMPLE LINE" ...), cell
values and every other part of the package are left as they are: only the drawing parts that held a stamp are rewritten.

The XML is edited with a namespace-aware DOM (minidom), which keeps every prefix and declaration Excel expects.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from xml.dom import minidom

logger = logging.getLogger(__name__)

_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_ANCHORS = {"twoCellAnchor", "oneCellAnchor", "absoluteAnchor"}
_OBJECTS = {"sp", "pic", "grpSp", "graphicFrame", "cxnSp", "contentPart"}
_STAMP = "sample"
_DRAWING_PART = re.compile(r"^xl/drawings/[^/]+\.xml$")


def _elements(node):
    return [c for c in node.childNodes if c.nodeType == c.ELEMENT_NODE]


def shape_text(shape) -> str:
    """All text of a shape: the runs of a paragraph joined, paragraphs separated by a space."""
    paragraphs = []
    for p in shape.getElementsByTagNameNS(_A, "p"):
        paragraphs.append("".join(n.data for t in p.getElementsByTagNameNS(_A, "t") for n in t.childNodes
                                  if n.nodeType in (n.TEXT_NODE, n.CDATA_SECTION_NODE)))
    return " ".join(paragraphs)


def is_stamp(text: str) -> bool:
    return re.sub(r"\s+", "", text or "").casefold() == _STAMP


def _holds_object(node) -> bool:
    """True while there is still a drawing object somewhere below `node`."""
    return any((c.namespaceURI == _XDR and c.localName in _OBJECTS) or _holds_object(c) for c in _elements(node))


def _prune(node) -> None:
    """After a shape was removed from `node`: drop the containers that are left without any drawing object."""
    while node is not None and node.nodeType == node.ELEMENT_NODE:
        parent = node.parentNode
        group = node.namespaceURI == _XDR and node.localName == "grpSp"
        anchor = node.namespaceURI == _XDR and node.localName in _ANCHORS
        alternate = node.namespaceURI == _MC and node.localName in ("AlternateContent", "Choice", "Fallback")
        if not (group or anchor or alternate) or _holds_object(node):
            return
        if node.localName in ("Choice", "Fallback"):              # decided together with its AlternateContent
            node = parent
            continue
        parent.removeChild(node)
        node = parent


def clean_drawing(xml: bytes) -> tuple[bytes, int]:
    """-> (the drawing part without stamps, how many were removed). Unchanged bytes when there is none."""
    doc = minidom.parseString(xml)
    stamps = [s for s in doc.getElementsByTagNameNS(_XDR, "sp") if is_stamp(shape_text(s))]
    if not stamps:
        return xml, 0
    parents = []
    for shape in stamps:
        parents.append(shape.parentNode)
        shape.parentNode.removeChild(shape)
    for parent in parents:
        _prune(parent)
    return doc.toxml(encoding="UTF-8"), len(stamps)


def remove_sample_stamps(data: bytes) -> bytes:
    """The workbook without SAMPLE stamps; the very same bytes when it has none (or is not a readable .xlsx)."""
    try:
        src = zipfile.ZipFile(io.BytesIO(data))
        changed, removed = {}, 0
        for name in src.namelist():
            if not _DRAWING_PART.match(name):
                continue
            xml = src.read(name)
            if _XDR.encode() not in xml:
                continue
            new, n = clean_drawing(xml)
            if n:
                changed[name], removed = new, removed + n
        if not changed:
            return data
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
            for item in src.infolist():
                out.writestr(item, changed[item.filename] if item.filename in changed else src.read(item.filename))
        logger.info("Removed %d SAMPLE stamp(s) from the datasheet workbook", removed)
        return buf.getvalue()
    except Exception:                                    # the engineering output is never lost to this step
        logger.exception("The SAMPLE stamp could not be removed; the workbook is left as generated")
        return data


def clean_output(data: bytes, filename: str) -> bytes:
    """Run on the finished document, after every step that restores template drawings, so nothing can bring the stamp back."""
    return remove_sample_stamps_in_zip(data) if filename.lower().endswith(".zip") else remove_sample_stamps(data)


def remove_sample_stamps_in_zip(package: bytes) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(package))
    buf = io.BytesIO()
    changed = False
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for item in src.infolist():
            part = src.read(item.filename)
            if item.filename.lower().endswith(".xlsx"):
                new = remove_sample_stamps(part)
                changed, part = changed or new is not part, new
            out.writestr(item, part)
    return buf.getvalue() if changed else package
