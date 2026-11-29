"""
The Process DB's density column was first headed "DENSITY (kg/cm3)"; the intended unit is kg/m3 and the heading now says so.
Values that were entered under the old heading are in kg/cm3 (water about 0.001) and are converted exactly (x 1,000,000).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

OLD_DENSITY = "DENSITY (kg/cm3)"
NEW_DENSITY = "DENSITY (kg/m3)"
# no material comes near 0.1 kg/cm3 (100,000 kg/m3): a larger number was not entered in kg/cm3
_LIMIT = Decimal("0.1")


def density_from_kg_cm3(value: Any) -> tuple[Any, bool]:
    """
    -> (value in kg/m3, True), or (None, False) when the value cannot be taken as kg/cm3: too large, negative, or a text
    holding a number. An empty value and a text without a number ("NA", "TBD") are returned as they are.
    """
    if value is None:
        return None, True
    text = str(value).strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite():
        return (None, False) if re.search(r"\d", text) else (value, True)
    if number < 0 or number > _LIMIT:
        return None, False
    converted = number * 1_000_000
    return (int(converted) if converted == converted.to_integral_value() else float(converted)), True
