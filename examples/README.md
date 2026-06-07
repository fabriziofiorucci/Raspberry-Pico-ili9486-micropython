# Examples

Copy any example to your Pico as `main.py` (it will run on boot) or paste into the Thonny REPL.

## Running with mpremote

```bash
# Run once without saving
mpremote run examples/01_hello_world.py

# Install as main.py (runs on boot)
mpremote cp examples/01_hello_world.py :main.py
```

## Running in Thonny

1. Open the file in Thonny.
2. Click **Run > Run current script** (F5).

---

## Example Descriptions

### 01_hello_world.py — Hello World & Shapes

A great starting point. Fills the screen, draws text at multiple sizes, then renders
every available primitive: lines, rectangles, rounded rectangles, circles, triangles.

![screenshot placeholder](../docs/01_hello_world.png)

---

### 02_colors_gradient.py — Gradients & Palette

Draws smooth red→green and blue→white gradients using `color565(r,g,b)`, then shows
a labelled swatch of all built-in named colours.

---

### 03_animation.py — Bouncing Balls

Five coloured balls bounce around the screen with Newtonian physics.
Demonstrates the erase-then-redraw animation pattern.

---

### 05_dashboard.py — System Dashboard

Reads the Pico's built-in temperature sensor and plots a rolling 60-second
temperature graph. Shows current value and uptime. No extra hardware needed.

---

### 06_sd_image.py — SD Card Image Viewer

Loads a raw RGB565 `.bin` image from an SD card and streams it directly to the
display using `push_pixels()` — no full image buffer needed, so it works within
the Pico's RAM constraints.  A bonus `slideshow()` helper cycles through every
`.bin` in a folder automatically.

---

## Tips

- Always initialise `ILI9486` before drawing — the display requires the full init sequence.
- `fill_screen()` is slow over bit-bang. Minimise full redraws in animation loops.
- `draw_text()` returns the x position after the last character, useful for chaining.
- Use `tft.color565(r, g, b)` to create any of the 65 536 available colours.
