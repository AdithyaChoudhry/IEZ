"""The "SAMPLE" WordArt of the datasheet templates is taken out of the generated document - and nothing else."""
import io
import zipfile
from pathlib import Path
from xml.dom import minidom

import openpyxl

from utils import datasheet_library as DL
from utils.datasheet_submission import finish_package
from utils.sample_stamp import clean_drawing, clean_output, is_stamp, remove_sample_stamps, shape_text

from test_datasheet_library import HEADER, api, approval, form, iodb_for, run, tags_for  # noqa: F401

XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def shape(name, *paragraphs):
    """paragraphs: each a list of text runs."""
    body = "".join("<a:p>" + "".join(f"<a:r><a:t>{t}</a:t></a:r>" for t in runs) + "</a:p>" for runs in paragraphs)
    return (f'<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="9" name="{name}"/><xdr:cNvSpPr/></xdr:nvSpPr><xdr:spPr/>'
            f"<xdr:txBody><a:bodyPr/>{body}</xdr:txBody></xdr:sp>")


def anchor(inner):
    return f"<xdr:twoCellAnchor><xdr:from/><xdr:to/>{inner}<xdr:clientData/></xdr:twoCellAnchor>"


def drawing(*anchors):
    return f'<?xml version="1.0" encoding="UTF-8"?><xdr:wsDr xmlns:xdr="{XDR}" xmlns:a="{A}">{"".join(anchors)}</xdr:wsDr>'.encode()


def names(xml):
    return [e.getAttribute("name") for e in minidom.parseString(xml).getElementsByTagNameNS(XDR, "cNvPr")]


PICTURE = '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="2" name="Picture 12"/></xdr:nvPicPr></xdr:pic>'


def test_only_a_shape_that_says_exactly_sample_is_a_stamp():
    for text in ("SAMPLE", "sample", "  Sample \n", "S A M P L E"):
        assert is_stamp(text)
    for text in ("SAMPLE LINE", "SAMPLE WATER", "SAMPLE POINT", "SAMPLE CONNECTION", "SAMPLES", "EXAMPLE", ""):
        assert not is_stamp(text)


def test_stamp_is_removed_whatever_its_name_and_other_objects_stay():
    xml = drawing(anchor(shape("Anything 77", ["SAMPLE"])), anchor(PICTURE), anchor(shape("Text Box 1", ["SAMPLE POINT"])),
                  anchor(shape("Text Box 2", ["NOTE"])))
    out, n = clean_drawing(xml)
    assert n == 1 and names(out) == ["Picture 12", "Text Box 1", "Text Box 2"]
    assert out.count(b"twoCellAnchor>") == 6                                  # three anchors left, opening + closing


def test_text_split_over_runs_is_recognised():
    out, n = clean_drawing(drawing(anchor(shape("W", ["SAM", "P", "LE"]))))
    assert n == 1 and names(out) == []
    two_lines = minidom.parseString(drawing(anchor(shape("W", ["SAMPLE"], ["POINT"])))).getElementsByTagNameNS(XDR, "sp")[0]
    assert shape_text(two_lines) == "SAMPLE POINT"


def test_stamp_inside_a_group_leaves_the_rest_of_the_group():
    group = f'<xdr:grpSp><xdr:nvGrpSpPr><xdr:cNvPr id="1" name="Group"/></xdr:nvGrpSpPr>{shape("W", ["SAMPLE"])}{PICTURE}</xdr:grpSp>'
    out, n = clean_drawing(drawing(anchor(group)))
    assert n == 1 and names(out) == ["Group", "Picture 12"]


def test_a_drawing_without_a_stamp_is_returned_byte_for_byte():
    xml = drawing(anchor(PICTURE), anchor(shape("Text Box", ["SAMPLE LINE"])))
    assert clean_drawing(xml) == (xml, 0)


def test_a_workbook_without_a_stamp_and_its_sample_cell_values_are_untouched():
    wb = openpyxl.Workbook()
    wb.active.append(["SAMPLE", "SAMPLE POINT", "SAMPLE WATER"])
    b = io.BytesIO()
    wb.save(b)
    data = b.getvalue()
    assert remove_sample_stamps(data) is data
    assert remove_sample_stamps(b"not a workbook") == b"not a workbook"


def _stamps(xlsx: bytes) -> int:
    z = zipfile.ZipFile(io.BytesIO(xlsx))
    return sum(clean_drawing(z.read(n))[1] for n in z.namelist() if n.startswith("xl/drawings/") and n.endswith(".xml"))


def test_generated_radar_datasheet_loses_the_stamp_and_nothing_else():
    master = Path(DL.LIB_DIR) / DL.entry("lt_radar")["file"]
    original = master.read_bytes()
    data, name, err, _ = DL.generate("lt_radar", iodb_for("lt_radar", 3), tags_for("lt_radar", 3), header=HEADER)
    assert not err
    done = finish_package(data, name, HEADER, None)
    assert _stamps(done) >= 1                                                 # the template's stamp arrives here ...
    clean = clean_output(done, name)
    assert _stamps(clean) == 0                                                # ... and is gone from the document
    a, b = zipfile.ZipFile(io.BytesIO(done)), zipfile.ZipFile(io.BytesIO(clean))
    assert a.namelist() == b.namelist()
    changed = [n for n in a.namelist() if a.read(n) != b.read(n)]
    assert changed and all(n.startswith("xl/drawings/") and n.endswith(".xml") for n in changed)
    openpyxl.load_workbook(io.BytesIO(clean))
    assert master.read_bytes() == original


def test_every_workbook_of_a_zip_is_cleaned():
    data, name, err, _ = DL.generate("pt", iodb_for("pt", 2), tags_for("pt", 2), header=HEADER)
    done = finish_package(data, name, HEADER, None)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as out:
        out.writestr("A.xlsx", done)
        out.writestr("B.xlsx", done)
    cleaned = zipfile.ZipFile(io.BytesIO(clean_output(z.getvalue(), "Datasheets.zip")))
    assert cleaned.namelist() == ["A.xlsx", "B.xlsx"] and all(_stamps(cleaned.read(n)) == 0 for n in cleaned.namelist())


def test_the_downloaded_datasheet_and_the_pdf_source_are_clean(api, db):
    from app.routers import deliverables
    _, job = run(api, **form(approval(db)))
    assert job["status"] == "done", job
    download = api.get("/api/sop-datasheet/download").content
    assert _stamps(download) == 0
    assert _stamps(deliverables._outputs[(5151, "datasheet")]["bytes"]) == 0          # the PDF is made from these bytes
