# ILI9486 — MicroPython TFT Driver for RP2040

> **Ultra-fast parallel 8-bit 8080 driver for the ILI9486 3.5″ TFT LCD,
> optimised for Raspberry Pi Pico via direct GPIO register writes and
> TFT_eSPI-inspired push-block buffering.**

---

## Features

- ⚡ **Direct SIO register writes** — no `Pin.value()` overhead, every cycle counts
- 🚀 **`@micropython.viper` inner loop** — ~3 `mem32` ops per byte, 3–5× faster than naïve per-pixel writes
- 🖼️ **TFT_eSPI-style `push_block` / `push_pixels`** — solid fills amortised over 480-pixel line buffers
- 🔄 **4 rotations** with corrected MADCTL flags (portrait, landscape, and their inverses)
- 🎨 **Full drawing primitive set** — pixels, lines, rects, circles, triangles, rounded rects, Bresenham lines
- 📝 **Text rendering** — built-in 5×7 font, scalable, with optional background fill
- 🖼️ **RGB565 bitmap blitting** — zero-copy `push_pixels` path for images
- 💡 **Backlight, inversion, sleep, and hardware scroll** support

---

## Hardware

![ILI9486 Pinout](img/ILI9486.png)

### Power

| Shield Pin | Pico Pin      | Notes                              |
|------------|---------------|------------------------------------|
| VCC        | VBUS (pin 40) | 5V supply — required for backlight |
| GND        | GND (pin 38)  | Common ground                      |


### Display Interface (8-bit parallel + control)

| Shield Pin | Pico GPIO | Pico Physical Pin | Description               |
|------------|-----------|-------------------|---------------------------|
| LCD_D0     | GP0       | Pin 1             | Data bus bit 0 (LSB)      |
| LCD_D1     | GP1       | Pin 2             | Data bus bit 1            |
| LCD_D2     | GP2       | Pin 4             | Data bus bit 2            |
| LCD_D3     | GP3       | Pin 5             | Data bus bit 3            |
| LCD_D4     | GP4       | Pin 6             | Data bus bit 4            |
| LCD_D5     | GP5       | Pin 7             | Data bus bit 5            |
| LCD_D6     | GP6       | Pin 9             | Data bus bit 6            |
| LCD_D7     | GP7       | Pin 10            | Data bus bit 7 (MSB)      |
| LCD_CS     | GP8       | Pin 11            | Chip Select (active LOW)  |
| LCD_RS     | GP9       | Pin 12            | Data / Command select     |
| LCD_WR     | GP10      | Pin 14            | Write strobe (active LOW) |
| LCD_RD     | GP11      | Pin 15            | Read strobe (active LOW)  |
| LCD_RST    | GP12      | Pin 16            | Reset (active LOW)        |

> All pins are configurable via constructor arguments. The data bus pins **must** be 8 consecutive GPIOs.

### SD Card (SPI, optional)

| Shield Pin | Pico GPIO | Pico Physical Pin | Description                    |
|------------|-----------|-------------------|--------------------------------|
| SD_DO      | GP16      | Pin 21*           | SD SPI MISO (use SPI0)         |
| SD_SS      | GP17      | Pin 22            | SD card chip select (use SPI0) |
| SD_SCK     | GP18      | Pin 24*           | SD SPI clock (use SPI0)        |
| SD_DI      | GP19      | Pin 25*           | SD SPI MOSI (use SPI0)         |

*Use `machine.SPI(1, ...)` and the `sdcard` MicroPython module for SD card access.

### Display Resolution

| Orientation | Width | Height |
|-------------|-------|--------|
| Portrait    | 320   | 480    |
| Landscape   | 480   | 320    |

---

## Installation

Copy `ili9486.py` (and the `ili9486/fonts.py` module if using text) to your Pico's filesystem:

```bash
mpremote cp ili9486.py :
mpremote cp -r ili9486/ :
```

Or with Thonny: open the file and use **File → Save copy → MicroPython device**.

---

## Quick Start

```python
from ili9486 import ILI9486

# Initialise with default pins, landscape orientation
tft = ILI9486(rotation=1)

WHITE = tft.color565(255, 255, 255)
RED   = tft.color565(255, 0,   0)
BLUE  = tft.color565(0,   0,   255)

# Fill the screen
tft.fill_screen(WHITE)

# Draw some shapes
tft.fill_rect(10, 10, 200, 100, BLUE)
tft.draw_rect(10, 10, 200, 100, RED)
tft.fill_circle(400, 160, 50, RED)
tft.draw_line(0, 0, 479, 319, RED)

# Write text
tft.draw_text(20, 150, "Hello, Pico!", RED, bg=WHITE, size=2, bg_fill=True)
```

---

## API Reference

### Constructor

```python
ILI9486(db_base=0, cs=8, dc=9, wr=10, rd=11, rst=12, led=13, rotation=1)
```

| Parameter | Default | Description                              |
|-----------|---------|------------------------------------------|
| `db_base` | `0`     | First GPIO of 8-pin data bus             |
| `cs`      | `8`     | Chip-select pin                          |
| `dc`      | `9`     | Data/command pin                         |
| `wr`      | `10`    | Write-strobe pin                         |
| `rd`      | `11`    | Read-strobe pin                          |
| `rst`     | `12`    | Hardware reset pin                       |
| `led`     | `13`    | Backlight pin (`None` to disable)        |
| `rotation`| `1`     | 0 = portrait, 1 = landscape, 2/3 = flipped |

---

### Drawing Primitives

```python
tft.draw_pixel(x, y, color)
tft.draw_hline(x, y, w, color)
tft.draw_vline(x, y, h, color)
tft.draw_line(x0, y0, x1, y1, color)          # Bresenham
tft.draw_rect(x, y, w, h, color)
tft.fill_rect(x, y, w, h, color)
tft.fill_screen(color)
tft.draw_circle(x0, y0, r, color)
tft.fill_circle(x0, y0, r, color)
tft.draw_triangle(x0,y0, x1,y1, x2,y2, color)
tft.fill_triangle(x0,y0, x1,y1, x2,y2, color)
tft.draw_round_rect(x, y, w, h, r, color)
tft.fill_round_rect(x, y, w, h, r, color)
```

### Text

```python
tft.draw_char(x, y, char, color, bg=0, size=1, bg_fill=False)
tft.draw_text(x, y, text, color, bg=0, size=1, bg_fill=False)
```

- Supports printable ASCII (0x20–0x7E)
- `size` scales the 5×7 glyph by integer multiplier
- `bg_fill=True` paints background pixels for clean overdrawing

### Bitmaps & Images

```python
# 1-bit packed bitmap
tft.draw_bitmap(x, y, bitmap, w, h, color, bg=0)

# Raw RGB565 buffer — fastest path
tft.draw_rgb565_bitmap(x, y, bitmap, w, h)
tft.draw_image(x, y, bitmap, w, h)   # alias
```

### Low-level Push API

```python
tft.set_window(x0, y0, x1, y1)   # Set drawing window + issue RAMWR
tft.push_block(color, n_pixels)   # Fill n pixels with one colour
tft.push_pixels(buf)              # Stream an RGB565 bytearray
```

### Display Control

```python
tft.set_rotation(rotation)        # 0–3
tft.set_backlight(on)             # True / False
tft.invert_display(invert)        # True / False
tft.sleep(enable)                 # True = sleep, False = wake
tft.scroll(dy)                    # Vertical scroll offset in lines
```

### Colour Helper

```python
color = ILI9486.color565(r, g, b)  # Pack 24-bit RGB → RGB565 int
```

---

## Speed Architecture

Three write paths are used, selected automatically based on the operation:

```
┌─────────────────────────────────────────────────────────────────┐
│  push_block(color, n)          solid-colour fill                │
│  → fill line-buffer once (480 px) → replay via viper loop       │
│  → ~3 mem32 ops/byte   ~3–5× faster than per-pixel Python loop  │
├─────────────────────────────────────────────────────────────────┤
│  push_pixels(buf)              raw RGB565 bytearray             │
│  → same viper inner loop; used by draw_image / bitmaps          │
├─────────────────────────────────────────────────────────────────┤
│  _write_cmd / _write_data      single control bytes             │
│  → direct SIO register writes via @micropython.native           │
└─────────────────────────────────────────────────────────────────┘
```

This mirrors the strategy used by [Bodmer/TFT_eSPI](https://github.com/Bodmer/TFT_eSPI) for STM32/ESP32 parallel interfaces — the key insight being that amortising the Python loop overhead over a full line buffer (rather than per pixel) gives a large multiplier on fill throughput.

---

## Troubleshooting

**Image is mirrored left-to-right**

The correct MADCTL flags vary between ILI9486 panel manufacturers. Toggle `_MADCTL_MX` in the relevant `_ROTATIONS` entry:

```python
# In ili9486.py — rotation 1 (landscape):
_MADCTL_MX | _MADCTL_MV | _MADCTL_BGR,   # add MX to un-mirror
```

**Display is blank / white**

- Check backlight — try `tft.set_backlight(True)` or tie LED to 3.3 V
- Confirm DB0–DB7 are on consecutive GPIOs starting at `db_base`
- Verify 3.3 V logic levels; the ILI9486 is **not** 5 V tolerant on most breakouts

**Colours are wrong (red/blue swapped)**

Remove or add `_MADCTL_BGR` from the active rotation entry.

**Text is garbled / ImportError on fonts**

Ensure `ili9486/fonts.py` is present on the device alongside `ili9486.py`.

---

## Rotation Reference

| Value | Orientation       | Width | Height | MADCTL               |
|-------|-------------------|-------|--------|----------------------|
| 0     | Portrait          | 320   | 480    | MX \| BGR            |
| 1     | Landscape         | 480   | 320    | MX \| MV \| BGR      |
| 2     | Portrait inverted | 320   | 480    | MY \| BGR            |
| 3     | Landscape inverted| 480   | 320    | MX \| MY \| MV \| BGR |

> If your panel is mirrored, toggle `MX` in the relevant entry — see Troubleshooting above.

---

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).

---

## Acknowledgements

- Inspired by [Bodmer/TFT_eSPI](https://github.com/Bodmer/TFT_eSPI) — the `push_block` / `push_pixels` strategy and viper loop architecture are direct adaptations of TFT_eSPI's parallel interface approach.
- ILI9486 datasheet, Ilitek Technology Corporation.
