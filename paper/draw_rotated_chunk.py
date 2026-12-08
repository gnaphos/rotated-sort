"""Draw the physical slots of a rotated chunk before and after an insert."""

import argparse
from pathlib import Path

import reportlab
from reportlab.lib.colors import HexColor, white
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


WIDTH, HEIGHT = 640, 340
LEFT = 28
CELL = (WIDTH - 2 * LEFT) / 12
ROW_HEIGHT = 29

INK = HexColor("#1c293d")
SECONDARY = HexColor("#4c5e73")
PAPER = HexColor("#f7f9fc")
SEPARATOR = HexColor("#dce7f8")
HAIRLINE = HexColor("#aab9cb")
GREEN = HexColor("#087967")
PALE_GREEN = HexColor("#e5f5ee")

BEFORE = ((10, 20), (30, 40, 50), (60, 70, 80, 90), (100, 110, None))
AFTER = ((10, 20), (30, 40, 35), (50, 70, 80, 60), (90, 100, 110))


def pivot(block):
    active = [value for value in block[1:] if value is not None]
    return active.index(max(active))


def read_block(block):
    separator, *samples = block
    start = pivot(block) + 1
    return (separator, *samples[start:], *samples[:start])


def label(pdf, x, y, text, size=10, *, color=INK, bold=False, center=False):
    pdf.setFillColor(color)
    pdf.setFont("DiagramBold" if bold else "DiagramSans", size)
    if center:
        pdf.drawCentredString(x, y, text)
    else:
        pdf.drawString(x, y, text)


def triangle(pdf, x, y, color):
    path = pdf.beginPath()
    path.moveTo(x, y)
    path.lineTo(x - 3.6, y + 5)
    path.lineTo(x + 3.6, y + 5)
    path.close()
    pdf.setFillColor(color)
    pdf.drawPath(path, fill=1, stroke=0)


def arrow(pdf, start, end, y, caption):
    pdf.setStrokeColor(GREEN)
    pdf.setLineWidth(1.3)
    pdf.line(start, y, end, y)
    pdf.line(end - 4, y + 3, end, y)
    pdf.line(end - 4, y - 3, end, y)
    label(pdf, (start + end) / 2, y + 8, caption, 9, color=GREEN, bold=True, center=True)


def wrap_arrow(pdf, start, end, y):
    pdf.setStrokeColor(GREEN)
    pdf.setLineWidth(1.3)
    pdf.bezier(start, y, start, y + 18, end, y + 18, end, y)
    pdf.line(end, y, end - 3, y + 4)
    pdf.line(end, y, end + 3, y + 4)
    label(pdf, (start + end) / 2, y + 16, "Wrap 60 to 70", 9, color=GREEN, bold=True, center=True)


def swatch(pdf, x, y, background, *, border=HAIRLINE, dashed=False):
    pdf.setFillColor(background)
    pdf.setStrokeColor(border)
    pdf.setLineWidth(0.8)
    if dashed:
        pdf.setDash(2, 2)
    pdf.rect(x, y, 13, 11, fill=1, stroke=1)
    pdf.setDash()


def draw_row(pdf, blocks, y, *, previous=None):
    x = LEFT
    for index, block in enumerate(blocks):
        for offset, value in enumerate(block):
            cell_x = x + offset * CELL
            changed = previous is not None and value != previous[index][offset]
            fill = SEPARATOR if offset == 0 else PALE_GREEN if changed else PAPER
            pdf.setFillColor(white if value is None else fill)
            pdf.setStrokeColor(GREEN if changed else HAIRLINE)
            pdf.setLineWidth(1.2 if changed else 0.6)
            if value is None:
                pdf.setDash(3, 3)
            pdf.rect(cell_x, y, CELL, ROW_HEIGHT, fill=1, stroke=1)
            pdf.setDash()
            if value is not None:
                label(pdf, cell_x + CELL / 2, y + 9.5, str(value), 13,
                      bold=offset == 0 or changed, center=True)

        position = pivot(block)
        color = GREEN if previous is not None and position != pivot(previous[index]) else SECONDARY
        triangle(pdf, x + (position + 1.5) * CELL, y + ROW_HEIGHT + 1.5, color)
        label(pdf, x + len(block) * CELL / 2, y - 15, f"p = {position}", 9, color=color, center=True)
        if index:
            pdf.setStrokeColor(SECONDARY)
            pdf.setLineWidth(1.8)
            pdf.line(x, y, x, y + ROW_HEIGHT)
        x += len(block) * CELL


def new_diagram(path, width, height, title):
    fonts = Path(reportlab.__file__).with_name("fonts")
    pdfmetrics.registerFont(TTFont("DiagramSans", fonts / "Vera.ttf"))
    pdfmetrics.registerFont(TTFont("DiagramBold", fonts / "VeraBd.ttf"))
    pdf = canvas.Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName="DiagramSans")
    pdf.setTitle(title)
    return pdf


def draw(path):
    pdf = new_diagram(path, WIDTH, HEIGHT, "Inside a rotated chunk")

    label(pdf, LEFT, 304, "Inside a rotated chunk", 26, bold=True)
    label(pdf, LEFT, 283, "One uncompressed time-series chunk receives a late sample at timestamp 35.", 11, color=SECONDARY)

    swatch(pdf, LEFT, 252, SEPARATOR)
    label(pdf, LEFT + 19, 253, "Separator (block rank 0)", 9, color=SECONDARY)
    swatch(pdf, 171, 252, PALE_GREEN, border=GREEN)
    label(pdf, 190, 253, "Changed slot", 9, color=SECONDARY)
    triangle(pdf, 277, 255, SECONDARY)
    label(pdf, 288, 253, "Pivot marks the list maximum", 9, color=SECONDARY)
    swatch(pdf, 453, 252, white, dashed=True)
    label(pdf, 472, 253, "Free slot", 9, color=SECONDARY)

    label(pdf, LEFT, 225, "Physical storage before the insert", 12, bold=True)
    start = LEFT
    centers = []
    for index, block in enumerate(BEFORE):
        center = start + len(block) * CELL / 2
        block_name = "Block 3 (growing tail)" if index == 3 else f"Block {index}"
        label(pdf, center, 208, block_name, 9.5, color=SECONDARY, center=True)
        centers.append(center)
        start += len(block) * CELL
    draw_row(pdf, BEFORE, 166)

    arrow(pdf, centers[1] + 13, centers[2] - 13, 122, "Carry 50 to block 2")
    arrow(pdf, centers[2] + 13, centers[3] - 13, 122, "Carry 90 to the tail")
    label(pdf, LEFT, 98, "Physical storage after the insert", 12, bold=True)
    draw_row(pdf, AFTER, 55, previous=BEFORE)
    head_x = centers[2] + 1.5 * CELL
    wrap_arrow(pdf, head_x, centers[2] - 0.5 * CELL, 91)
    label(pdf, head_x, 40, "Head (list rank 0)", 9, color=GREEN, bold=True, center=True)

    label(pdf, LEFT, 17, "p is the zero-based pivot position within the list after the separator.", 9, color=SECONDARY)
    pdf.showPage()
    pdf.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(args.output)
