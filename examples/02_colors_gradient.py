"""
Example 02 – Color Gradient & Palette Demo
ILI9486 3.5" TFT LCD  +  Raspberry Pi Pico (RP2040)

Draws smooth RGB gradients across the display using color565().
Also shows a labelled color swatch palette.
"""

import time
from ili9486 import ILI9486
from ili9486.colors import *

tft = ILI9486(rotation=1)   # 480 × 320 landscape

# --------------------------------------------------------------------------
# Full-width red→green gradient (top half of screen)
# --------------------------------------------------------------------------
print("Drawing red→green gradient...")
h_half = tft.height // 2
for x in range(tft.width):
    r = 255 - int(x * 255 / tft.width)
    g = int(x * 255 / tft.width)
    color = tft.color565(r, g, 0)
    tft.draw_vline(x, 0, h_half, color)

# --------------------------------------------------------------------------
# Full-width blue→white gradient (bottom half)
# --------------------------------------------------------------------------
print("Drawing blue→white gradient...")
for x in range(tft.width):
    v = int(x * 255 / tft.width)
    color = tft.color565(v, v, 255)
    tft.draw_vline(x, h_half, h_half, color)

time.sleep(2)

# --------------------------------------------------------------------------
# Labelled color swatches
# --------------------------------------------------------------------------
print("Drawing color swatches...")
tft.fill_screen(BLACK)

swatches = [
    ("RED",     RED),
    ("GREEN",   GREEN),
    ("BLUE",    BLUE),
    ("CYAN",    CYAN),
    ("MAGENTA", MAGENTA),
    ("YELLOW",  YELLOW),
    ("ORANGE",  ORANGE),
    ("PURPLE",  PURPLE),
    ("WHITE",   WHITE),
    ("GRAY",    GRAY),
]

cols = 5
sw_w = tft.width  // cols
sw_h = 100

for i, (name, color) in enumerate(swatches):
    col = i % cols
    row = i // cols
    x = col * sw_w
    y = row * sw_h
    tft.fill_rect(x + 2, y + 2, sw_w - 4, sw_h - 24, color)
    tft.draw_rect(x + 1, y + 1, sw_w - 2, sw_h - 4, WHITE)
    # Label below swatch
    tx = x + (sw_w - len(name) * 6) // 2
    tft.draw_text(tx, y + sw_h - 20, name, WHITE, size=1)

tft.draw_text(10, 220, "Color palette demo", CYAN, size=2)
print("Done.")
