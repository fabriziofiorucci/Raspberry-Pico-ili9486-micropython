"""
ILI9486 3.5" TFT LCD Driver for Raspberry Pi Pico (RP2040)
Parallel 8-bit 8080 interface — ultra-optimised via direct GPIO register writes
and TFT_eSPI-inspired pushBlock / pushPixels buffering strategy.

SPEED STRATEGY (inspired by Bodmer/TFT_eSPI)
============================================
TFT_eSPI's key insight for parallel interfaces: instead of toggling WR once
per byte inside a Python for-loop, pre-fill a bytearray line-buffer with the
repeated colour bytes and stream it through a tight @micropython.viper loop
that costs only ~3 instructions per byte.  This gives ~3–5× throughput on
solid-colour fills compared to the per-pixel register-write loop.

Three tiers of write path are used depending on the operation:

  1. push_block(color, n)  – solid colour, n pixels.
     Fills a 480-pixel (960-byte) line buffer once, then replays it with
     a viper loop for every subsequent line.  Throughput: ~3 mem32 ops/byte.

  2. push_pixels(buf)      – raw RGB565 bytearray.
     Streams an arbitrary pixel buffer with the same viper loop.
     Used by draw_rgb565_bitmap / draw_image.

  3. Single-pixel / control writes – direct register ops (unchanged).

NOTE: DB0-DB7 MUST be consecutive GPIOs starting at db_base (default GP0).

Pin mapping (default, all configurable):
  DB0-DB7  : GP0-GP7    data bus (must be 8 consecutive pins)
  CS       : GP8         chip select, active LOW
  RS/DC    : GP9         0=command, 1=data
  WR       : GP10        write strobe, active LOW
  RD       : GP11        read strobe, active LOW
  RST      : GP12        reset, active LOW
  LED      : GP13        backlight, active HIGH (or tie to 3.3 V)

Display resolution: 480×320 (landscape) / 320×480 (portrait)

Copyright (C) 2024 ili9486-micropython contributors
License: GNU General Public License v3.0 — see LICENSE
"""

from machine import Pin, mem32
import time

# RP2040 SIO GPIO registers
_SIO_BASE       = 0xD000_0000
_GPIO_OUT       = _SIO_BASE + 0x010
_GPIO_OUT_SET   = _SIO_BASE + 0x014
_GPIO_OUT_CLR   = _SIO_BASE + 0x018
_GPIO_OUT_XOR   = _SIO_BASE + 0x01C
_GPIO_OE_SET    = _SIO_BASE + 0x024
_GPIO_OE_CLR    = _SIO_BASE + 0x028

# ---------------------------------------------------------------------------
# ILI9486 Command definitions
# ---------------------------------------------------------------------------
class _CMD:
    NOP        = 0x00
    SWRESET    = 0x01
    SLPIN      = 0x10
    SLPOUT     = 0x11
    NORON      = 0x13
    INVOFF     = 0x20
    INVON      = 0x21
    DISPOFF    = 0x28
    DISPON     = 0x29
    CASET      = 0x2A
    PASET      = 0x2B
    RAMWR      = 0x2C
    RAMRD      = 0x2E
    MADCTL     = 0x36
    VSCRSADD   = 0x37
    PIXFMT     = 0x3A
    FRMCTR1    = 0xB1
    DFUNCTR    = 0xB6
    PWCTR1     = 0xC0
    PWCTR2     = 0xC1
    PWCTR3     = 0xC2
    VMCTR1     = 0xC5
    PGAMCTRL   = 0xE0
    NGAMCTRL   = 0xE1
    IFCTL      = 0xF6

# MADCTL flags
_MADCTL_MY  = 0x80   # Row address order
_MADCTL_MX  = 0x40   # Column address order
_MADCTL_MV  = 0x20   # Row/column exchange (landscape)
_MADCTL_BGR = 0x08   # BGR colour order

# Correct landscape entries use MV|BGR only; portrait entries
# use MX|BGR so the origin is at the top-left corner of the physical display.
_ROTATIONS = [
    _MADCTL_MX | _MADCTL_BGR,                              # 0  portrait normal
    _MADCTL_MX | _MADCTL_MV | _MADCTL_BGR,                 # 1  landscape
    _MADCTL_MY | _MADCTL_BGR,                              # 2  portrait inverted
    _MADCTL_MX | _MADCTL_MY | _MADCTL_MV | _MADCTL_BGR,    # 3  landscape inverted
]

# Internal line-buffer size (pixels).  480 = max display width.
_BUF_PIXELS = 480
_BUF_BYTES  = _BUF_PIXELS * 2   # 2 bytes per RGB565 pixel


class ILI9486:
    """
    Fast ILI9486 driver using direct RP2040 GPIO register writes with
    TFT_eSPI-style push_block / push_pixels buffering for maximum throughput.

    DB0-DB7 MUST be 8 consecutive GPIO pins (default GP0-GP7).
    """

    WIDTH_PORTRAIT  = 320
    HEIGHT_PORTRAIT = 480

    def __init__(
        self,
        db_base=0,
        cs=8,
        dc=9,
        wr=10,
        rd=11,
        rst=12,
        led=13,
        rotation=1,
    ):
        self._db_base = db_base
        self._db_mask = 0xFF << db_base

        self._cs_mask  = 1 << cs
        self._dc_mask  = 1 << dc
        self._wr_mask  = 1 << wr
        self._rd_mask  = 1 << rd
        self._rst_mask = 1 << rst

        for i in range(8):
            Pin(db_base + i, Pin.OUT)
        self._cs_pin  = Pin(cs,  Pin.OUT, value=1)
        self._dc_pin  = Pin(dc,  Pin.OUT, value=1)
        self._wr_pin  = Pin(wr,  Pin.OUT, value=1)
        self._rd_pin  = Pin(rd,  Pin.OUT, value=1)
        self._rst_pin = Pin(rst, Pin.OUT, value=1)
        self._led = Pin(led, Pin.OUT, value=1) if led is not None else None

        # Pre-allocate the line buffer used by push_block / push_pixels
        self._line_buf = bytearray(_BUF_BYTES)

        self._rotation = None
        self.width  = 0
        self.height = 0

        self._reset()
        self._init_display()
        self.set_rotation(rotation)

    # -----------------------------------------------------------------------
    # Ultra-fast register-level bus helpers
    # -----------------------------------------------------------------------

    @micropython.native
    def _write_bus(self, data: int):
        mem32[_GPIO_OUT_CLR] = self._db_mask
        mem32[_GPIO_OUT_SET] = (data & 0xFF) << self._db_base
        mem32[_GPIO_OUT_CLR] = self._wr_mask
        mem32[_GPIO_OUT_SET] = self._wr_mask

    @micropython.native
    def _write_cmd(self, cmd: int):
        mem32[_GPIO_OUT_CLR] = self._dc_mask | self._cs_mask
        mem32[_GPIO_OUT_CLR] = self._db_mask
        mem32[_GPIO_OUT_SET] = (cmd & 0xFF) << self._db_base
        mem32[_GPIO_OUT_CLR] = self._wr_mask
        mem32[_GPIO_OUT_SET] = self._wr_mask | self._cs_mask

    @micropython.native
    def _write_data(self, data: int):
        mem32[_GPIO_OUT_SET] = self._dc_mask
        mem32[_GPIO_OUT_CLR] = self._cs_mask
        mem32[_GPIO_OUT_CLR] = self._db_mask
        mem32[_GPIO_OUT_SET] = (data & 0xFF) << self._db_base
        mem32[_GPIO_OUT_CLR] = self._wr_mask
        mem32[_GPIO_OUT_SET] = self._wr_mask | self._cs_mask

    def _write_cmd_data(self, cmd: int, *data):
        self._write_cmd(cmd)
        for b in data:
            self._write_data(b)

    # -----------------------------------------------------------------------
    # TFT_eSPI-inspired push_pixels — viper inner loop
    # -----------------------------------------------------------------------
    # push_pixels streams a bytearray to the display at maximum speed.
    # The @micropython.viper decorator compiles the loop to native ARM Thumb2,
    # giving ~3 mem32 stores per byte (CLR data, SET data, CLR+SET WR).
    # This is the same strategy TFT_eSPI uses for its parallel pushBlock path.
    #
    # CS must already be LOW and DC must be HIGH (data mode) before calling.

    @micropython.viper
    def _push_pixels_raw(self, buf: ptr8, n_bytes: int):
        """
        Viper inner loop — pushes n_bytes bytes to the parallel bus.
        Caller is responsible for CS/DC state.
        """
        gpio_clr  = ptr32(_GPIO_OUT_CLR)
        gpio_set  = ptr32(_GPIO_OUT_SET)
        db        = int(self._db_base)
        db_mask   = int(self._db_mask)
        wr_mask   = int(self._wr_mask)
        i = 0
        while i < n_bytes:
            v = int(buf[i]) << db
            gpio_clr[0] = db_mask
            gpio_set[0] = v
            gpio_clr[0] = wr_mask
            gpio_set[0] = wr_mask
            i += 1

    @micropython.native
    def push_pixels(self, buf):
        """
        Stream an RGB565 bytearray to the display (window must be set first).
        TFT_eSPI equivalent: pushPixels().
        """
        mem32[_GPIO_OUT_SET] = self._dc_mask
        mem32[_GPIO_OUT_CLR] = self._cs_mask
        self._push_pixels_raw(buf, len(buf))
        mem32[_GPIO_OUT_SET] = self._cs_mask

    @micropython.native
    def push_block(self, color: int, n_pixels: int):
        """
        Push n_pixels of the same colour to the display (window must be set).
        TFT_eSPI equivalent: pushBlock().

        Strategy: fill a line-buffer (up to 480 px) once with the colour,
        then replay it in chunks — the Python loop overhead is amortised over
        _BUF_PIXELS iterations per call instead of 1.
        """
        hi = (color >> 8) & 0xFF
        lo = color & 0xFF
        buf = self._line_buf

        # Fill the line buffer with the colour (do this once)
        chunk = min(n_pixels, _BUF_PIXELS)
        i = 0
        while i < chunk * 2:
            buf[i]     = hi
            buf[i + 1] = lo
            i += 2

        mem32[_GPIO_OUT_SET] = self._dc_mask
        mem32[_GPIO_OUT_CLR] = self._cs_mask

        remaining = n_pixels
        while remaining > 0:
            px = remaining if remaining < _BUF_PIXELS else _BUF_PIXELS
            self._push_pixels_raw(buf, px * 2)
            remaining -= px

        mem32[_GPIO_OUT_SET] = self._cs_mask

    # -----------------------------------------------------------------------
    # Hardware reset
    # -----------------------------------------------------------------------

    def _reset(self):
        mem32[_GPIO_OUT_SET] = self._rst_mask
        time.sleep_ms(5)
        mem32[_GPIO_OUT_CLR] = self._rst_mask
        time.sleep_ms(20)
        mem32[_GPIO_OUT_SET] = self._rst_mask
        time.sleep_ms(150)

    # -----------------------------------------------------------------------
    # Initialisation
    # -----------------------------------------------------------------------

    def _init_display(self):
        self._write_cmd(_CMD.SWRESET)
        time.sleep_ms(120)
        self._write_cmd(_CMD.SLPOUT)
        time.sleep_ms(120)

        self._write_cmd_data(_CMD.PIXFMT, 0x55)
        self._write_cmd_data(_CMD.PWCTR1, 0x0E, 0x0E)
        self._write_cmd_data(_CMD.PWCTR2, 0x41, 0x00)
        self._write_cmd_data(_CMD.PWCTR3, 0x44)
        self._write_cmd_data(_CMD.VMCTR1, 0x00, 0x00, 0x00, 0x00)
        self._write_cmd_data(_CMD.FRMCTR1, 0xB0, 0x11)
        self._write_cmd_data(_CMD.DFUNCTR, 0x00, 0x42, 0x3B)
        self._write_cmd_data(_CMD.IFCTL,   0x00, 0x00, 0x06)

        self._write_cmd(_CMD.PGAMCTRL)
        for v in (0x0F,0x1F,0x1C,0x0C,0x0F,0x08,0x48,0x98,0x37,0x0A,0x13,0x04,0x11,0x0D,0x00):
            self._write_data(v)

        self._write_cmd(_CMD.NGAMCTRL)
        for v in (0x0F,0x32,0x2E,0x0B,0x0D,0x05,0x47,0x75,0x37,0x06,0x10,0x03,0x24,0x20,0x00):
            self._write_data(v)

        self._write_cmd(_CMD.NORON)
        time.sleep_ms(10)
        self._write_cmd(_CMD.DISPON)
        time.sleep_ms(120)

    # -----------------------------------------------------------------------
    # Rotation
    # -----------------------------------------------------------------------

    def set_rotation(self, rotation: int):
        rotation = rotation % 4
        self._rotation = rotation
        self._write_cmd_data(_CMD.MADCTL, _ROTATIONS[rotation])
        if rotation in (0, 2):
            self.width, self.height = self.WIDTH_PORTRAIT, self.HEIGHT_PORTRAIT
        else:
            self.width, self.height = self.HEIGHT_PORTRAIT, self.WIDTH_PORTRAIT

    # -----------------------------------------------------------------------
    # Address window
    # -----------------------------------------------------------------------

    @micropython.native
    def set_window(self, x0: int, y0: int, x1: int, y1: int):
        """Set active drawing window and issue RAMWR command."""
        db = self._db_base
        wm = self._wr_mask
        cm = self._cs_mask
        dm = self._db_mask

        def _send(v):
            mem32[_GPIO_OUT_CLR] = dm
            mem32[_GPIO_OUT_SET] = (v & 0xFF) << db
            mem32[_GPIO_OUT_CLR] = wm
            mem32[_GPIO_OUT_SET] = wm

        mem32[_GPIO_OUT_CLR] = self._dc_mask | cm
        _send(0x2A)
        mem32[_GPIO_OUT_SET] = self._dc_mask
        _send(x0 >> 8); _send(x0 & 0xFF)
        _send(x1 >> 8); _send(x1 & 0xFF)

        mem32[_GPIO_OUT_CLR] = self._dc_mask
        _send(0x2B)
        mem32[_GPIO_OUT_SET] = self._dc_mask
        _send(y0 >> 8); _send(y0 & 0xFF)
        _send(y1 >> 8); _send(y1 & 0xFF)

        mem32[_GPIO_OUT_CLR] = self._dc_mask
        _send(0x2C)
        mem32[_GPIO_OUT_SET] = self._dc_mask
        mem32[_GPIO_OUT_SET] = cm

    # -----------------------------------------------------------------------
    # Drawing primitives  (all use push_block / push_pixels internally)
    # -----------------------------------------------------------------------

    @micropython.native
    def fill_rect(self, x: int, y: int, w: int, h: int, color: int):
        """
        Fill a rectangle.
        Uses push_block (TFT_eSPI strategy) — ~3–5× faster than per-pixel loop.
        """
        if w <= 0 or h <= 0:
            return
        x1 = x + w - 1
        y1 = y + h - 1
        if x1 >= self.width:  x1 = self.width  - 1
        if y1 >= self.height: y1 = self.height - 1
        self.set_window(x, y, x1, y1)
        self.push_block(color, (x1 - x + 1) * (y1 - y + 1))

    def fill_screen(self, color: int):
        self.fill_rect(0, 0, self.width, self.height, color)

    @micropython.native
    def draw_pixel(self, x: int, y: int, color: int):
        if 0 <= x < self.width and 0 <= y < self.height:
            self.set_window(x, y, x, y)
            db = self._db_base; wm = self._wr_mask; dm = self._db_mask; cm = self._cs_mask
            mem32[_GPIO_OUT_CLR] = cm
            mem32[_GPIO_OUT_CLR] = dm
            mem32[_GPIO_OUT_SET] = ((color >> 8) & 0xFF) << db
            mem32[_GPIO_OUT_CLR] = wm; mem32[_GPIO_OUT_SET] = wm
            mem32[_GPIO_OUT_CLR] = dm
            mem32[_GPIO_OUT_SET] = (color & 0xFF) << db
            mem32[_GPIO_OUT_CLR] = wm; mem32[_GPIO_OUT_SET] = wm
            mem32[_GPIO_OUT_SET] = cm

    @micropython.native
    def draw_hline(self, x: int, y: int, w: int, color: int):
        if y < 0 or y >= self.height or w <= 0: return
        x0 = x if x > 0 else 0
        x1 = x + w - 1
        if x1 >= self.width: x1 = self.width - 1
        if x0 > x1: return
        self.set_window(x0, y, x1, y)
        self.push_block(color, x1 - x0 + 1)

    @micropython.native
    def draw_vline(self, x: int, y: int, h: int, color: int):
        if x < 0 or x >= self.width or h <= 0: return
        y0 = y if y > 0 else 0
        y1 = y + h - 1
        if y1 >= self.height: y1 = self.height - 1
        if y0 > y1: return
        self.set_window(x, y0, x, y1)
        self.push_block(color, y1 - y0 + 1)

    def draw_rect(self, x: int, y: int, w: int, h: int, color: int):
        self.draw_hline(x, y,         w, color)
        self.draw_hline(x, y + h - 1, w, color)
        self.draw_vline(x,         y, h, color)
        self.draw_vline(x + w - 1, y, h, color)

    def draw_line(self, x0: int, y0: int, x1: int, y1: int, color: int):
        """Bresenham line."""
        steep = abs(y1 - y0) > abs(x1 - x0)
        if steep:   x0,y0,x1,y1 = y0,x0,y1,x1
        if x0 > x1: x0,x1,y0,y1 = x1,x0,y1,y0
        dx = x1 - x0; dy = abs(y1 - y0)
        err = dx // 2
        ystep = 1 if y0 < y1 else -1
        while x0 <= x1:
            if steep: self.draw_pixel(y0, x0, color)
            else:     self.draw_pixel(x0, y0, color)
            err -= dy
            if err < 0:
                y0 += ystep
                err += dx
            x0 += 1

    def draw_circle(self, x0: int, y0: int, r: int, color: int):
        x, y, err = r, 0, 0
        while x >= y:
            self.draw_pixel(x0+x, y0+y, color); self.draw_pixel(x0+y, y0+x, color)
            self.draw_pixel(x0-y, y0+x, color); self.draw_pixel(x0-x, y0+y, color)
            self.draw_pixel(x0-x, y0-y, color); self.draw_pixel(x0-y, y0-x, color)
            self.draw_pixel(x0+y, y0-x, color); self.draw_pixel(x0+x, y0-y, color)
            y += 1
            if err <= 0: err += 2*y + 1
            else:        x -= 1; err += 2*(y-x) + 1

    def fill_circle(self, x0: int, y0: int, r: int, color: int):
        self.draw_vline(x0, y0-r, 2*r+1, color)
        x, y, p = 1, r, 1-r
        while x <= y:
            if p < 0: p += 2*x+3
            else:     y -= 1; p += 2*(x-y)+5
            self.draw_vline(x0+x, y0-y, 2*y+1, color)
            self.draw_vline(x0-x, y0-y, 2*y+1, color)
            self.draw_vline(x0+y, y0-x, 2*x+1, color)
            self.draw_vline(x0-y, y0-x, 2*x+1, color)
            x += 1

    def draw_triangle(self, x0,y0,x1,y1,x2,y2, color: int):
        self.draw_line(x0,y0,x1,y1,color)
        self.draw_line(x1,y1,x2,y2,color)
        self.draw_line(x2,y2,x0,y0,color)

    def fill_triangle(self, x0,y0,x1,y1,x2,y2, color: int):
        if y0>y1: x0,y0,x1,y1=x1,y1,x0,y0
        if y0>y2: x0,y0,x2,y2=x2,y2,x0,y0
        if y1>y2: x1,y1,x2,y2=x2,y2,x1,y1
        if y0==y2: return
        total_height = y2-y0
        for i in range(total_height+1):
            second_half = i>(y1-y0) or y1==y0
            seg_height  = (y2-y1) if second_half else (y1-y0)
            if seg_height==0: continue
            alpha = i/total_height
            beta  = (i-(y1-y0 if second_half else 0))/seg_height
            ax = int(x0+(x2-x0)*alpha)
            bx = int((x1+(x2-x1)*beta) if second_half else (x0+(x1-x0)*beta))
            if ax>bx: ax,bx=bx,ax
            self.draw_hline(ax, y0+i, bx-ax+1, color)

    def draw_round_rect(self, x,y,w,h,r, color: int):
        self.draw_hline(x+r, y,       w-2*r, color)
        self.draw_hline(x+r, y+h-1,   w-2*r, color)
        self.draw_vline(x,     y+r,   h-2*r, color)
        self.draw_vline(x+w-1, y+r,   h-2*r, color)
        self._round_corners(x,y,w,h,r,color,False)

    def fill_round_rect(self, x,y,w,h,r, color: int):
        self.fill_rect(x+r, y, w-2*r, h, color)
        self._round_corners(x,y,w,h,r,color,True)

    def _round_corners(self, x,y,w,h,r,color,filled):
        cx1,cy1 = x+r,     y+r
        cx2,cy2 = x+w-r-1, y+h-r-1
        xp,yp,err = r,0,0
        while xp>=yp:
            if filled:
                self.draw_vline(cx2+xp, cy1-yp, 2*yp+1+(cy2-cy1), color)
                self.draw_vline(cx1-xp, cy1-yp, 2*yp+1+(cy2-cy1), color)
            else:
                self.draw_pixel(cx2+xp,cy1-yp,color); self.draw_pixel(cx2+yp,cy1-xp,color)
                self.draw_pixel(cx1-xp,cy1-yp,color); self.draw_pixel(cx1-yp,cy1-xp,color)
                self.draw_pixel(cx1-xp,cy2+yp,color); self.draw_pixel(cx1-yp,cy2+xp,color)
                self.draw_pixel(cx2+xp,cy2+yp,color); self.draw_pixel(cx2+yp,cy2+xp,color)
            yp += 1
            if err<=0: err += 2*yp+1
            else:      xp -= 1; err += 2*(yp-xp)+1

    # -----------------------------------------------------------------------
    # Text
    # -----------------------------------------------------------------------

    def draw_char(self, x:int, y:int, char:str, color:int, bg:int=0, size:int=1, bg_fill:bool=False):
        from ili9486.fonts import FONT5x7
        c = ord(char)
        if c<0x20 or c>0x7E: c=0x3F
        glyph = FONT5x7[c-0x20]
        for col in range(5):
            line = glyph[col]
            for row in range(8):
                if line & (1<<row):
                    if size==1: self.draw_pixel(x+col,y+row,color)
                    else:       self.fill_rect(x+col*size,y+row*size,size,size,color)
                elif bg_fill:
                    if size==1: self.draw_pixel(x+col,y+row,bg)
                    else:       self.fill_rect(x+col*size,y+row*size,size,size,bg)

    def draw_text(self, x:int, y:int, text:str, color:int, bg:int=0, size:int=1, bg_fill:bool=False):
        cx = x
        for ch in text:
            if ch=='\n': y+=8*size; cx=x; continue
            self.draw_char(cx,y,ch,color,bg,size,bg_fill)
            cx += 6*size
        return cx

    # -----------------------------------------------------------------------
    # Bitmap blitting — uses push_pixels for maximum throughput
    # -----------------------------------------------------------------------

    def draw_bitmap(self, x:int, y:int, bitmap, w:int, h:int, color:int, bg:int=0):
        """Blit a 1-bit (packed) bitmap."""
        byte_width = (w+7)//8
        for j in range(h):
            for i in range(w):
                if bitmap[j*byte_width+i//8] & (1<<(7-(i%8))):
                    self.draw_pixel(x+i,y+j,color)
                else:
                    self.draw_pixel(x+i,y+j,bg)

    @micropython.native
    def draw_rgb565_bitmap(self, x:int, y:int, bitmap, w:int, h:int):
        """
        Blit a raw RGB565 byte buffer.
        Uses push_pixels (TFT_eSPI pushPixels equivalent) — no per-pixel Python loop.
        """
        self.set_window(x, y, x+w-1, y+h-1)
        self.push_pixels(bitmap)

    # draw_image is an alias matching TFT_eSPI naming convention
    draw_image = draw_rgb565_bitmap

    # -----------------------------------------------------------------------
    # Display control
    # -----------------------------------------------------------------------

    def set_backlight(self, on: bool):
        if self._led: self._led(1 if on else 0)

    def invert_display(self, invert: bool):
        self._write_cmd(_CMD.INVON if invert else _CMD.INVOFF)

    def sleep(self, enable: bool):
        self._write_cmd(_CMD.SLPIN if enable else _CMD.SLPOUT)
        time.sleep_ms(120)

    def scroll(self, dy: int):
        self._write_cmd(_CMD.VSCRSADD)
        self._write_data(dy >> 8)
        self._write_data(dy & 0xFF)

    # -----------------------------------------------------------------------
    # Color utilities
    # -----------------------------------------------------------------------

    @staticmethod
    def color565(r:int, g:int, b:int) -> int:
        return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)

    color_rgb = color565
