"""
Example 04 – Live System Dashboard
ILI9486 3.5" TFT LCD  +  Raspberry Pi Pico (RP2040)

Reads the Pico's internal temperature sensor and ADC pins, then renders
a live updating dashboard with a scrolling graph.

No extra hardware needed – uses the on-chip temperature sensor.
"""

import time
import machine
from ili9486 import ILI9486
from ili9486.colors import *

tft = ILI9486(rotation=1)  # 480 × 320

W = tft.width
H = tft.height

# Internal temperature sensor is on ADC channel 4
temp_sensor = machine.ADC(4)

def read_temp_c() -> float:
    """Read Pico internal temperature in °C."""
    raw = temp_sensor.read_u16()
    voltage = raw * 3.3 / 65535
    return 27 - (voltage - 0.706) / 0.001721

# --------------------------------------------------------------------------
# Dashboard layout constants
# --------------------------------------------------------------------------
HEADER_H  = 36
GRAPH_X   = 10
GRAPH_Y   = HEADER_H + 10
GRAPH_W   = W - 20
GRAPH_H   = 160
GRAPH_BOT = GRAPH_Y + GRAPH_H

TEMP_MIN = 0.0
TEMP_MAX = 40.0

graph_buf = []   # rolling list of temperatures (max GRAPH_W values)

def draw_frame():
    """Draw static dashboard elements."""
    tft.fill_screen(BLACK)
    # Header bar
    tft.fill_rect(0, 0, W, HEADER_H, NAVY)
    tft.draw_text(8, 8, "Pico System Monitor", WHITE, size=2)
    tft.draw_text(W - 90, 10, "ILI9486", LIGHTGRAY, size=1)

    # Graph border
    tft.draw_rect(GRAPH_X - 1, GRAPH_Y - 1, GRAPH_W + 2, GRAPH_H + 2, DARKGRAY)

    # Y-axis labels
    for step in range(5):
        val = TEMP_MIN + (TEMP_MAX - TEMP_MIN) * step / 4
        gy  = GRAPH_BOT - int((val - TEMP_MIN) / (TEMP_MAX - TEMP_MIN) * GRAPH_H)
        tft.draw_hline(GRAPH_X, gy, GRAPH_W, DARKGREY)
        tft.draw_text(0, gy - 4, f"{val:.0f}", LIGHTGRAY, size=1)

    # Labels
    tft.draw_text(GRAPH_X, GRAPH_BOT + 8, "CPU Temperature (°C) – rolling 60 s", LIGHTGRAY, size=1)

def draw_value_box(temp: float):
    """Update the current value readout."""
    tft.fill_rect(0, GRAPH_BOT + 26, W, H - (GRAPH_BOT + 26), BLACK)
    tft.draw_text(10, GRAPH_BOT + 30, f"Temp: {temp:.2f} C", YELLOW, size=3)
    uptime = time.ticks_ms() // 1000
    tft.draw_text(10, GRAPH_BOT + 60, f"Uptime: {uptime}s", CYAN, size=2)

def add_graph_point(temp: float):
    """Add a temperature reading to the scrolling graph."""
    graph_buf.append(temp)
    if len(graph_buf) > GRAPH_W:
        graph_buf.pop(0)

    # Redraw graph area
    tft.fill_rect(GRAPH_X, GRAPH_Y, GRAPH_W, GRAPH_H, BLACK)
    # Redraw gridlines
    for step in range(5):
        val = TEMP_MIN + (TEMP_MAX - TEMP_MIN) * step / 4
        gy  = GRAPH_BOT - int((val - TEMP_MIN) / (TEMP_MAX - TEMP_MIN) * GRAPH_H)
        tft.draw_hline(GRAPH_X, gy, GRAPH_W, DARKGREY)

    # Plot line
    for i in range(1, len(graph_buf)):
        t0 = graph_buf[i - 1]
        t1 = graph_buf[i]
        x0 = GRAPH_X + i - 1
        x1 = GRAPH_X + i
        y0 = GRAPH_BOT - int((t0 - TEMP_MIN) / (TEMP_MAX - TEMP_MIN) * GRAPH_H)
        y1 = GRAPH_BOT - int((t1 - TEMP_MIN) / (TEMP_MAX - TEMP_MIN) * GRAPH_H)
        y0 = max(GRAPH_Y, min(GRAPH_BOT, y0))
        y1 = max(GRAPH_Y, min(GRAPH_BOT, y1))
        tft.draw_line(x0, y0, x1, y1, GREEN)

# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------
draw_frame()
print("Dashboard running (Ctrl+C to stop)...")

try:
    while True:
        temp = read_temp_c()
        add_graph_point(temp)
        draw_value_box(temp)
        print(f"Temp: {temp:.2f}°C")
        time.sleep(1)

except KeyboardInterrupt:
    print("Stopped.")
