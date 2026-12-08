"""Draw the worked rank lookup, historical insert, and chunk split."""

import argparse
from pathlib import Path

from draw_rotated_chunk import (
    GREEN,
    HAIRLINE,
    PALE_GREEN,
    PAPER,
    SECONDARY,
    SEPARATOR,
    label,
    new_diagram,
    read_block,
)


WIDTH, HEIGHT = 640, 430
LEFT = 28
SLOT = 38
BLOCK_GAP = 7

BEFORE = ((30, 34), (37, 40, 43), (46, 49, 52))
INSERTED = ((30, 31), (34, 40, 37), (43, 46, 49, 52))
SPLIT_LEFT = ((30, 31), (33, 34, 37))
SPLIT_RIGHT = ((40, 43), (46, 49, 52))


def draw_index(pdf, chunks, shown, y):
    total = sum(count for _, count in chunks)
    scale = (WIDTH - 2 * LEFT) / total
    start = 0
    for name, count in chunks:
        x = LEFT + start * scale
        width = count * scale
        end = start + count
        active = name in shown
        pdf.setFillColor(SEPARATOR if active else PAPER)
        pdf.setStrokeColor(HAIRLINE)
        pdf.setLineWidth(0.65)
        pdf.rect(x, y, width, 30, fill=1, stroke=1)
        label(pdf, x + width / 2, y + 17, f"Chunk {name}", 10, bold=active, center=True)
        label(pdf, x + width / 2, y + 5, f"Ranks {start}-{end - 1}  |  Total {end}",
              8.7, color=SECONDARY, center=True)
        start = end


def draw_slots(pdf, name, blocks, picked, center, y):
    width = SLOT * sum(map(len, blocks)) + BLOCK_GAP * (len(blocks) - 1)
    x = center - width / 2
    label(pdf, center, y + 40, f"{name} physical slots", 9, color=SECONDARY, center=True)
    block_start = 0
    for block in blocks:
        order = read_block(block)
        for value in block:
            rank = order.index(value)
            is_picked = value == picked
            fill = PALE_GREEN if is_picked else SEPARATOR if rank == 0 else PAPER
            pdf.setFillColor(fill)
            pdf.setStrokeColor(GREEN if is_picked else HAIRLINE)
            pdf.setLineWidth(1.1 if is_picked else 0.65)
            pdf.rect(x, y, SLOT, 23, fill=1, stroke=1)
            if rank < 2:
                label(pdf, x + SLOT / 2, y + 27, "S" if rank == 0 else "H", 8.5,
                      color=SECONDARY, bold=True, center=True)
            label(pdf, x + SLOT / 2, y + 7.5, str(value), 11,
                  bold=is_picked or rank == 0, center=True)
            label(pdf, x + SLOT / 2, y - 11, str(block_start + rank), 8.5,
                  color=SECONDARY, center=True)
            x += SLOT
        block_start += len(block)
        x += BLOCK_GAP


def draw(path):
    pdf = new_diagram(path, WIDTH, HEIGHT, "Rank lookup, insert, and chunk split")
    panels = (
        ("Read data[8]", "Subtract A's five samples. Rank 3 in B returns 40.", 40, (("B", BEFORE),)),
        ("Insert 31", "Carry 34, then 43. Block 1 reads 34, 37, 40.", 31, (("B", INSERTED),)),
        ("Insert 33 and split", "Split the ten values in sorted order into two chunks of five.",
         33, (("B1", SPLIT_LEFT), ("B2", SPLIT_RIGHT))),
    )
    for panel, (title, outcome, picked, visible) in enumerate(panels):
        top = 410 - panel * 127
        label(pdf, LEFT, top, title, 14, bold=True)
        label(pdf, 219, top, outcome, 10, color=SECONDARY)
        chunks = [("A", 5), *((name, sum(map(len, blocks))) for name, blocks in visible), ("C", 5)]
        draw_index(pdf, chunks, {name for name, _ in visible}, top - 41)
        for (name, blocks), offset in zip(visible, (0,) if len(visible) == 1 else (-117, 117), strict=True):
            draw_slots(pdf, name, blocks, picked, WIDTH / 2 + offset, top - 93)
    label(pdf, LEFT, 28, "S  Separator (block rank 0)    H  List head (list rank 0)", 9, color=SECONDARY)
    label(pdf, LEFT, 13, "Numbers below the slots are ranks within each chunk. Totals in the index are cumulative.",
          9, color=SECONDARY)
    pdf.showPage()
    pdf.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    draw(parser.parse_args().output)
