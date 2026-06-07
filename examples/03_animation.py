"""
Example 03 – Animated Bouncing Balls
ILI9486 3.5" TFT LCD  +  Raspberry Pi Pico (RP2040)

Demonstrates simple animation: 5 balls of different colors bounce
around the screen, erasing their previous position before redrawing.
"""

import time
import random
from ili9486 import ILI9486
from ili9486.colors import *

tft = ILI9486(rotation=1)  # 480 × 320

W = tft.width
H = tft.height

# --------------------------------------------------------------------------
# Ball definitions  [x, y, vx, vy, radius, color]
# --------------------------------------------------------------------------
balls = [
    [80,  80,  4,  3, 20, RED],
    [200, 150, -3, 4, 15, GREEN],
    [350, 60,  5, -3, 18, CYAN],
    [100, 250,  3,  5, 12, YELLOW],
    [420, 200, -4, -2, 25, MAGENTA],
]

tft.fill_screen(BLACK)
tft.draw_text(10, 4, "Bouncing Balls Demo", WHITE, size=2)

TITLE_H = 20

# --------------------------------------------------------------------------
# Animation loop
# --------------------------------------------------------------------------
print("Running animation (Ctrl+C to stop)...")
try:
    while True:
        for b in balls:
            x, y, vx, vy, r, c = b

            # Erase old position
            tft.fill_circle(x, y, r, BLACK)

            # Move
            x += vx
            y += vy

            # Bounce off walls
            if x - r < 0:
                x = r
                vx = abs(vx)
            elif x + r >= W:
                x = W - r - 1
                vx = -abs(vx)

            if y - r < TITLE_H:
                y = TITLE_H + r
                vy = abs(vy)
            elif y + r >= H:
                y = H - r - 1
                vy = -abs(vy)

            # Draw new position
            tft.fill_circle(x, y, r, c)
            tft.draw_circle(x, y, r, WHITE)   # outline

            # Update state
            b[0], b[1], b[2], b[3] = x, y, vx, vy

        time.sleep_ms(16)   # ~60 fps target

except KeyboardInterrupt:
    print("Stopped.")
    tft.fill_screen(BLACK)
    tft.draw_text(50, 140, "Goodbye!", WHITE, size=4)
