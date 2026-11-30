"""
Colours of a cover sheet.

A workbook may store a colour as a number in its own palette. The standard cover template draws its thin lines with palette
number 10, which is grey there but RED in the default palette: copied into another workbook the lines turned red (and white
cells green). Every cover sheet line is black, and the other colours are stored as the colour itself.
"""
from __future__ import annotations

from copy import copy

from openpyxl.styles import Side
from openpyxl.styles.colors import Color

BLACK = "FF000000"
_SIDES = ("left", "right", "top", "bottom", "diagonal")


def black_borders(ws) -> None:
    """Every border line of the sheet in black; the line styles stay."""
    for row in ws.iter_rows():
        for cell in row:
            if not cell.has_style:
                continue
            border = copy(cell.border)
            lines = {n: getattr(border, n) for n in _SIDES}
            if not any(s is not None and s.style for s in lines.values()):
                continue
            for name, side in lines.items():
                if side is not None and side.style:
                    setattr(border, name, Side(style=side.style, color=BLACK))
            cell.border = border


def _own(palette, color):
    """The colour a palette number stands for in its own workbook; anything else is returned unchanged."""
    if color is not None and color.type == "indexed" and color.indexed < len(palette):
        return Color(rgb="FF" + str(palette[color.indexed])[-6:])
    return color


def explicit_colours(source, target) -> None:
    """Write the font, fill and line colours of the `source` sheet's cell formats onto the same cells of `target` as real
    colours (the two may be the same sheet), so they do not change with the palette of the workbook they end up in."""
    palette = source.parent._colors
    for row in source.iter_rows():
        for cell in row:
            if not cell.has_style:
                continue
            to = target.cell(cell.row, cell.column)
            if cell.font is not None and cell.font.color is not None and cell.font.color.type == "indexed":
                font = copy(cell.font)
                font.color = _own(palette, cell.font.color)
                to.font = font
            fill = cell.fill
            if getattr(fill, "fill_type", None) and "indexed" in (fill.fgColor.type, fill.bgColor.type):
                fill = copy(fill)
                fill.fgColor, fill.bgColor = _own(palette, fill.fgColor), _own(palette, fill.bgColor)
                to.fill = fill
            border = cell.border
            if any(getattr(border, n) is not None and getattr(border, n).color is not None
                   and getattr(border, n).color.type == "indexed" for n in _SIDES):
                border = copy(border)
                for n in _SIDES:
                    side = getattr(border, n)
                    if side is not None and side.style:
                        setattr(border, n, Side(style=side.style, color=_own(palette, side.color)))
                to.border = border
