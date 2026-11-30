"""Loop type CV-AO (control valve command): its own typicals with junction box wiring, in the library and in the standard I/O
Assignment. All data here is made up."""
import io
import re
import zipfile
from pathlib import Path

import openpyxl
import pytest

from utils.loop_engine import analysis as A
from utils.loop_engine import fixture as FX
from utils.loop_engine import generate as G
from utils.loop_engine import registry as REG

DIR = Path(__file__).resolve().parents[1] / "app" / "templates" / "loop_wiring"
TPL = (DIR / "LOOP_TYPICAL_TEMPLATES_FINAL_CORRECTED.xlsx").read_bytes()
IOM = (DIR / "STANDARD_IO_ASSIGNMENT_TEMPLATE_Final.xlsx").read_bytes()
CODES = [f"8{spd}-{term}" for term in "MD" for spd in "ABC"]


@pytest.fixture(scope="module")
def reg():
    return REG.build_registry(TPL, IOM)


def loop(reg_, spd="C", term="M", **change):
    rows = FX.make_loop("CV-AO", spd, term, FX.example_loops(IOM)["CV-AO"], reg_, 1)
    for r in rows:
        r.update(change)
    return rows


def run(rows, reg_):
    return A.analyze(FX.rows_to_source(rows), reg_, A.read_matrix(IOM))


@pytest.mark.parametrize("code", CODES)
def test_each_valve_typical_has_one_output_block_and_its_own_titles(reg, code):
    t = reg.templates[code]
    assert [(s.sig, s.io_type) for s in t.slots] == [("S1", "AO")] and t.sheet_name.startswith(f"{code}_CV-AO_")
    ws = openpyxl.load_workbook(io.BytesIO(TPL))[t.sheet_name]
    text = " ".join(str(c.value) for row in ws.iter_rows(max_col=31) for c in row if c.value and not str(c.value).startswith("="))
    assert f"TYPICAL {code} : CONTROL VALVE COMMAND (AO 4-20 mA)" in text and "VALVE POSITIONER" in text and "JUNCTION BOX" in text
    assert "TRANSMITTER" not in text.upper() and "MOTOR" not in text.upper() and "AI channel" not in text
    twin = reg.templates["1" + code[1:]]                                     # same wiring as the AI 2-wire typical
    z = zipfile.ZipFile(io.BytesIO(TPL))
    assert z.read(t.drawing) == z.read(twin.drawing) and t.drawing != twin.drawing and t.columns == twin.columns


@pytest.mark.parametrize("spd,term", [(s, t) for t in "MD" for s in "ABC"])
def test_a_valve_command_loop_passes_and_is_drawn(reg, spd, term):
    an = run(loop(reg, spd, term), reg)
    L = an.loops[0]
    assert L.typical == f"8{spd}-{term}" and L.status == "PASS", [i.text for i in L.issues]
    data, stats = G.generate_workbook(an)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert stats["sheets"] == 1 and wb[wb.sheetnames[1]]["AG5"].value == "XXXX-FCV-0001".replace("XXXX", "FX01")


def test_the_junction_box_is_required_and_only_an_analog_output_fits(reg):
    an = run(loop(reg, JB_TAG=""), reg)
    assert any(i.code == "MISSING REQUIRED FIELD" and i.field == "JB_TAG" for i in an.loops[0].issues)
    an = run(loop(reg, IO_TYPE="AI", MODULE_TAG="AI101", MODULE_TYPE="AI 08"), reg)
    assert any(i.code == "IO TYPE NOT COMPATIBLE WITH LOOP TYPE" for i in an.loops[0].issues)


def test_the_standard_io_assignment_offers_the_new_loop_type():
    wb = openpyxl.load_workbook(io.BytesIO(IOM))
    assert [wb["LOOKUPS"].cell(11, c).value for c in (5, 11, 12)] == ["CV-AO", 8, "CV-AO"]
    for name, column in (("L_LT", "E"), ("LT_CODE", "L"), ("LT_NO", "K")):
        assert wb.defined_names[name].attr_text == f"LOOKUPS!${column}$4:${column}$11"
    matrix = A.read_matrix(IOM)
    assert matrix["JB_TAG"]["CV-AO"] == "R" and matrix["JB_TAG"]["_condition"].startswith("Loops with JB")
    assert matrix["DB_TAG"]["CV-AO"] == "-" and matrix["DB_TAG"]["_condition"] == "Loop type AI-4W"
    tm = wb["TYPICAL_MATRIX"]
    listed = {str(tm.cell(r, 1).value): tm.cell(r, 5).value for r in range(1, tm.max_row + 1)}
    assert all(re.fullmatch(rf"{c}_CV-AO_.+", listed[c]) for c in CODES)
    assert openpyxl.load_workbook(io.BytesIO(TPL)).sheetnames[-6:] == [listed[c] for c in CODES]


def test_running_the_build_step_again_changes_nothing():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from add_cv_ao_typicals import add_templates, add_to_master
    assert add_templates(TPL) == TPL and add_to_master(IOM) == IOM
