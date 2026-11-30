"""The wires and boxes of a loop drawing are shapes, which openpyxl drops when it re-saves a workbook. Adding the cover sheet
and preparing the PDF must put every loop's drawing back. All data here is made up."""
import io
import zipfile
from pathlib import Path

import openpyxl
import pytest

from utils import deliverable_output as DO
from utils import workbook_assembly as WA
from utils.coversheet_generator import generate_cover_sheet
from utils.loop_engine import analysis as A
from utils.loop_engine import fixture as FX
from utils.loop_engine import generate as G
from utils.loop_engine import registry as REG

DIR = Path(__file__).resolve().parents[1] / "app" / "templates" / "loop_wiring"
TPL = (DIR / "LOOP_TYPICAL_TEMPLATES_FINAL_CORRECTED.xlsx").read_bytes()
IOM = (DIR / "STANDARD_IO_ASSIGNMENT_TEMPLATE_Final.xlsx").read_bytes()
LOOPS = ["FX01-P-0001", "FX07-F-0001"]


@pytest.fixture(scope="module")
def loops():
    reg = REG.build_registry(TPL, IOM)
    an = A.analyze(FX.rows_to_source(FX.make_fixture(TPL, IOM)), reg, A.read_matrix(IOM))
    data, stats = G.generate_workbook(an, LOOPS, "fixture.xlsx")
    return data, [stats["sheet_names"][n] for n in LOOPS]


def drawings(data: bytes) -> dict[str, bytes]:
    z = zipfile.ZipFile(io.BytesIO(data))
    return {name: z.read(part) for name, part in WA._sheet_drawings(z).items()}


def cover() -> bytes:
    data, _name, err = generate_cover_sheet({"client": "ACME"}, [{"rev_no": "0", "date": "27-11-2026", "description": "x",
                                                                  "prepared_by": "AB", "checked_by": "CD", "approved_by": "EF"}])
    assert err is None, err
    return data


def test_every_loop_keeps_its_wires_when_the_cover_sheet_is_added(loops):
    data, names = loops
    before = drawings(data)
    assert all(b"cxnSp" in before[n] or b":sp>" in before[n] for n in names)
    out, title = DO.insert_cover(data, cover())
    after = drawings(out)
    assert all(after[n] == before[n] for n in names)
    wb = openpyxl.load_workbook(io.BytesIO(out))                              # opens, cover first, loop values kept
    assert wb.sheetnames[0] == title and set(names) <= set(wb.sheetnames) and wb[names[0]]["AG5"].value
    assert zipfile.ZipFile(io.BytesIO(out)).testzip() is None
    assert [n for n in after if n == title]                                   # the cover keeps its own picture


def test_the_wires_survive_a_second_re_save_for_the_pdf(loops):
    data, names = loops
    before = drawings(data)
    printed = DO.prepare_for_print(DO.insert_cover(data, cover())[0])
    assert all(drawings(printed)[n] == before[n] for n in names)


def test_a_zip_of_workbooks_keeps_shapes_too(loops):
    data, names = loops
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as z:
        z.writestr("loops.xlsx", data)
    out = zipfile.ZipFile(io.BytesIO(DO.insert_cover_in_zip(package.getvalue(), cover()))).read("loops.xlsx")
    assert all(drawings(out)[n] == drawings(data)[n] for n in names)


def test_pictures_removed_on_purpose_stay_removed():
    """Only shapes are put back: a picture-only drawing that code took off a sheet is not restored."""
    first = DO.insert_cover(_plain(), cover())[0]
    wb = openpyxl.load_workbook(io.BytesIO(first))
    name = next(n for n in wb.sheetnames if wb[n]._images)
    wb[name]._images = []
    buf = io.BytesIO()
    wb.save(buf)
    assert name not in drawings(WA.restore_template_drawings(buf.getvalue(), first, wb.sheetnames))


def _plain() -> bytes:
    wb = openpyxl.Workbook()
    wb.active["A1"] = "x"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
