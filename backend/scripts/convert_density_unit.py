"""
Move saved Process DB densities from "DENSITY (kg/cm3)" to "DENSITY (kg/m3)" (x 1,000,000). Back up the database first.

    cd backend && python scripts/convert_density_unit.py            # report only
    cd backend && python scripts/convert_density_unit.py --apply
"""
import logging
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND.parent)]

from app.database import SessionLocal, engine  # noqa: E402
from app.services.process_db import convert_density_unit  # noqa: E402

engine.echo = False
logging.disable(logging.CRITICAL)
with SessionLocal() as db:
    r = convert_density_unit(db, "unit correction", apply="--apply" in sys.argv[1:])
print(f"found {r['found']} | converted {r['converted']} | left unchanged {len(r['skipped'])} {r['skipped'][:10]} | applied {r['applied']}")
for (old, new), n in sorted(Counter(r["changes"]).items(), key=lambda x: -x[1]):
    print(f"  {old!r:>14} kg/cm3 -> {new!r} kg/m3   ({n})")
