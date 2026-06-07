"""
Example 01 – Hello World & Graphics Showcase
ILI9486 3.5" TFT LCD  +  Raspberry Pi Pico (RP2040)

Demonstrates:
  - Display initialisation
  - Screen fill
  - Text rendering at various sizes
  - Primitive shapes: lines, rectangles, circles, triangles
  - Color constants

Wiring (default):
  DB0-DB7 → GP0-GP7
  CS      → GP8
  DC      → GP9
  WR      → GP10
  RD      → GP11
  RST     → GP12
  LED     → GP13
  GND     → GND
  VCC     → 3.3V (or 5V with level shifter — shield runs on 3.3V logic)
"""

import time
from ili9486 import ILI9486
from ili9486.colors import *

# --------------------------------------------------------------------------
# Initialise display  (all pins are at their defaults)
# --------------------------------------------------------------------------
tft = ILI9486(rotation=1)   # Landscape 480×320

print(f"Display ready: {tft.width}×{tft.height}")

# --------------------------------------------------------------------------
# 1. Fill screen with solid color
# --------------------------------------------------------------------------
tft.fill_screen(BLACK)
time.sleep_ms(300)

# --------------------------------------------------------------------------
# 2. Hello World text
# --------------------------------------------------------------------------
tft.draw_text(10, 10, "Hello, Pico!", WHITE, size=3)
tft.draw_text(10, 40, "ILI9486  3.5\"  TFT", CYAN,  size=2)
tft.draw_text(10, 62, "MicroPython driver", YELLOW, size=2)

# --------------------------------------------------------------------------
# 3. Horizontal colour bars
# --------------------------------------------------------------------------
bar_colors = [RED, GREEN, BLUE, CYAN, MAGENTA, YELLOW, WHITE, ORANGE]
bar_h = 30
bar_y = 90
for i, c in enumerate(bar_colors):
    tft.fill_rect(0, bar_y + i * bar_h, tft.width, bar_h, c)

time.sleep_ms(2000)

# --------------------------------------------------------------------------
# 4. Shapes on a black canvas
# --------------------------------------------------------------------------
tft.fill_screen(BLACK)
time.sleep_ms(200)

# Rectangles
tft.fill_rect(10,  10, 100, 60, RED)
tft.draw_rect(120, 10, 100, 60, GREEN)
tft.fill_round_rect(230, 10, 100, 60, 12, BLUE)
tft.draw_round_rect(340, 10, 100, 60, 12, YELLOW)

# Lines
for i in range(0, tft.width, 30):
    tft.draw_line(0, 80, i, tft.height - 1, CYAN)

# Circles
tft.fill_circle(80,  200, 50, MAGENTA)
tft.draw_circle(200, 200, 50, WHITE)
tft.fill_circle(320, 200, 50, ORANGE)
tft.draw_circle(420, 200, 40, GREEN)

# Triangles
tft.fill_triangle(50, 100, 130, 100, 90, 160, RED)
tft.draw_triangle(160, 100, 240, 100, 200, 160, CYAN)

# --------------------------------------------------------------------------
# 5. Text overlay
# --------------------------------------------------------------------------
tft.draw_text(10, 285, "Shapes demo complete!", WHITE, size=1, bg_fill=True, bg=BLACK)

print("Demo complete!")
