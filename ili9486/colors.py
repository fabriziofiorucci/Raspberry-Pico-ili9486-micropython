"""
Predefined RGB565 color constants for ILI9486 display.

Colors are 16-bit RGB565 format as used by the ILI9486 driver.
Use ILI9486.color565(r, g, b) to create custom colors.
"""

# Basic web-safe colors
BLACK        = 0x0000
WHITE        = 0xFFFF
RED          = 0xF800
GREEN        = 0x07E0
BLUE         = 0x001F
CYAN         = 0x07FF
MAGENTA      = 0xF81F
YELLOW       = 0xFFE0
ORANGE       = 0xFD20
PINK         = 0xFC18
PURPLE       = 0x780F
BROWN        = 0x79E0
GREENYELLOW  = 0xAFE5

# Grays
DARKGRAY     = 0x7BEF
LIGHTGRAY    = 0xC618
GRAY         = 0x8410
SILVER       = 0xA510

# Dark shades
NAVY         = 0x000F
DARKGREEN    = 0x03E0
DARKCYAN     = 0x03EF
MAROON       = 0x7800
OLIVE        = 0x7BE0
DARKGREY     = 0x7BEF   # alias

# Light shades
LIGHTBLUE    = 0xAEDC
LIGHTGREEN   = 0x9FF3
LIGHTYELLOW  = 0xFFFC
LIGHTSALMON  = 0xFD0F
LIGHTPINK    = 0xFDB8

# Material Design primaries (approximate)
TEAL         = 0x0410
INDIGO       = 0x48F3
AMBER        = 0xFEA0
DEEP_ORANGE  = 0xFA40
DEEP_PURPLE  = 0x601E
LIME         = 0xC7E0

def from_rgb(r: int, g: int, b: int) -> int:
    """Convert 8-bit R,G,B to RGB565."""
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)

def from_hex(hex_str: str) -> int:
    """Convert a hex color string (e.g. '#FF8800' or 'FF8800') to RGB565."""
    h = hex_str.lstrip('#')
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return from_rgb(r, g, b)
