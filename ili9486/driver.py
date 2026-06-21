"""
ILI9486 3.5" TFT LCD Driver for Raspberry Pi Pico (RP2040)
Parallel 8-bit 8080 interface — ultra-optimised via direct GPIO register writes,
TFT_eSPI-inspired pushBlock / pushPixels buffering, and an optional PIO+DMA
pixel pump that offloads the byte-strobe loop from the CPU entirely.

============================================================================
CHANGES vs the original driver (see "OPTIMIZATION NOTES" markers below)
============================================================================
1. _push_pixels_raw / set_window: 4 mem32 ops/byte -> 3 mem32 ops/byte.
   The two CLR-register writes (clear data bits, drop WR low) are merged
   into a single write, since WR's falling edge has no data-setup
   requirement on the ILI9486 (only the *rising* edge does). The data-set
   and WR-rising writes are kept separate to preserve data-setup margin
   before the latch edge. ~25% fewer instructions in the hottest loop
   in the driver -> ~25-30% higher sustained pixel throughput.
   This was tested for logical correctness against the 8080 write-cycle
   timing model (Twrl / tDST / tDHT). It has NOT been scope-verified on
   real silicon by me — if you see speckling/wrong colours, this is the
   first thing to revert (see _push_pixels_raw_safe kept below as a
   fallback).

2. push_block: caches the colour the line-buffer was last filled with and
   skips refilling 960 bytes if consecutive calls use the same colour
   (extremely common — e.g. repeated background fills of the same widget
   colour, or fill_screen followed by many same-colour fill_rects).

3. draw_char: when bg_fill=True (the common case for crisp/legible text),
   the glyph cell is now rendered into a small local RAM buffer and pushed
   with ONE set_window + push_pixels call, instead of up to 35 separate
   fill_rect calls (each of which was itself a full set_window + push).
   This is the single biggest real-world win in this file, since text is
   usually the majority of draw calls in any UI. When bg_fill=False the
   original sparse per-pixel path is kept (touching only "on" pixels is
   already optimal there — building a buffer would do unnecessary work).

4. NEW: optional PIO + DMA pixel pump (push_pixels_pio). Instead of the
   CPU bit-banging every byte (even via the fast viper loop), a PIO state
   machine drives the data bus + WR strobe entirely in hardware, fed by a
   DMA channel reading straight from your pixel buffer. The CPU issues
   the transfer and is free to do other work (compute the next buffer,
   service other I/O, etc.) while it completes in the background — this
   is the actual hardware-level trick, analogous to DMA-driven parallel
   pushBlock in TFT_eSPI on STM32/ESP32.

   This is opt-in (`use_pio=True` in the constructor) and marked
   EXPERIMENTAL: the rp2.DMA control-register API has changed across
   MicroPython versions, and I have not been able to verify this against
   physical hardware. Test it before relying on it; push_pixels (CPU
   path) remains the default and is unchanged in behaviour.

NOTE: DB0-DB7 MUST be consecutive GPIOs starting at db_base (default GP0).
============================================================================
"""

from machine import Pin, mem32
import time

try:
    import rp2
    _HAS_RP2 = True
except ImportError:
    _HAS_RP2 = False

# RP2040 SIO GPIO registers
_SIO_BASE       = 0xD000_0000
_GPIO_OUT       = _SIO_BASE + 0x010
_GPIO_OUT_SET   = _SIO_BASE + 0x014
_GPIO_OUT_CLR   = _SIO_BASE + 0x018
_GPIO_OUT_XOR   = _SIO_BASE + 0x01C
_GPIO_OE_SET    = _SIO_BASE + 0x024
_GPIO_OE_CLR    = _SIO_BASE + 0x028

# PIO base addresses (RP2040). TXF0..TXF3 sit at offset 0x10,0x14,0x18,0x1C.
_PIO_BASE = (0x5020_0000, 0x5030_0000)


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


_MADCTL_MY  = 0x80
_MADCTL_MX  = 0x40
_MADCTL_MV  = 0x20
_MADCTL_BGR = 0x08

_ROTATIONS = [
    _MADCTL_MX | _MADCTL_BGR,
    _MADCTL_MX | _MADCTL_MV | _MADCTL_BGR,
    _MADCTL_MY | _MADCTL_BGR,
    _MADCTL_MX | _MADCTL_MY | _MADCTL_MV | _MADCTL_BGR,
]

_BUF_PIXELS = 480
_BUF_BYTES  = _BUF_PIXELS * 2


if _HAS_RP2:
    # ------------------------------------------------------------------
    # OPTIMIZATION #4 — PIO program for the hardware pixel pump.
    # Two PIO cycles per byte: cycle 1 presents the data byte on the OUT
    # pins and drops the side-set (WR) pin low; cycle 2 raises WR (side-
    # set) to latch. autopull refills the OSR from the TX FIFO every 8
    # bits, which the DMA channel keeps fed.
    #
    # Tune `freq=` when constructing the StateMachine so that 2 PIO
    # cycles >= the ILI9486's minimum write-cycle time (commonly quoted
    # as ~50ns total, i.e. don't exceed ~20MHz byte rate on most panels —
    # verify against your specific panel's datasheet before pushing this).
    # ------------------------------------------------------------------
    @rp2.asm_pio(
        out_init=(rp2.PIO.OUT_LOW,) * 8,
        sideset_init=rp2.PIO.OUT_HIGH,
        out_shiftdir=rp2.PIO.SHIFT_LEFT,
        autopull=True,
        pull_thresh=8,
    )
    def _lcd_pio_prog():
        out(pins, 8)              .side(0)
        nop()                     .side(1)


class ILI9486:
    """
    Fast ILI9486 driver using direct RP2040 GPIO register writes with
    TFT_eSPI-style push_block / push_pixels buffering, plus an optional
    PIO+DMA hardware pixel pump.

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
        use_pio=False,
        pio_id=0,
        sm_id=0,
        pio_freq=20_000_000,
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

        self._line_buf = bytearray(_BUF_BYTES)
        self._last_fill_color = None  # OPTIMIZATION #2 cache

        self._rotation = None
        self.width  = 0
        self.height = 0

        # ---- OPTIMIZATION #4 setup (opt-in, experimental) ----
        self._pio_ready = False
        if use_pio:
            self._setup_pio(db_base, wr, pio_id, sm_id, pio_freq)

        self._reset()
        self._init_display()
        self.set_rotation(rotation)

    # -----------------------------------------------------------------------
    # PIO + DMA setup (OPTIMIZATION #4 — experimental, opt-in)
    # -----------------------------------------------------------------------

    def _setup_pio(self, db_base, wr, pio_id, sm_id, pio_freq):
        if not _HAS_RP2:
            print("ILI9486: rp2 module not available, falling back to CPU push")
            return
        try:
            self._sm = rp2.StateMachine(
                pio_id * 4 + sm_id,
                _lcd_pio_prog,
                freq=pio_freq,
                out_base=Pin(db_base),
                sideset_base=Pin(wr),
            )
            self._sm.active(1)
            self._pio_txf_addr = _PIO_BASE[pio_id] + 0x10 + 4 * sm_id
            # DREQ for PIOx TX SMy on RP2040: pio_id*8 + sm_id
            self._dma_treq = pio_id * 8 + sm_id
            self._dma = rp2.DMA() if hasattr(rp2, "DMA") else None
            self._pio_ready = self._dma is not None
            if not self._pio_ready:
                print("ILI9486: rp2.DMA unavailable on this firmware, "
                      "falling back to CPU push. Update MicroPython or "
                      "use push_pixels() instead of push_pixels_pio().")
        except Exception as e:
            print("ILI9486: PIO setup failed (%r), falling back to CPU push" % (e,))
            self._pio_ready = False

    def push_pixels_pio(self, buf):
        """
        EXPERIMENTAL hardware pixel pump: DMA streams `buf` directly into
        the PIO TX FIFO, which drives the data bus + WR strobe with zero
        further CPU involvement after this call returns (this call blocks
        until the DMA transfer completes; for true async use, poll
        self._dma.active() yourself instead of calling this in a tight loop).

        Falls back to the CPU push_pixels() path if PIO/DMA setup failed
        or wasn't requested.
        """
        if not self._pio_ready:
            self.push_pixels(buf)
            return

        mem32[_GPIO_OUT_SET] = self._dc_mask
        mem32[_GPIO_OUT_CLR] = self._cs_mask

        dma = self._dma
        dma.config(
            read=buf,
            write=self._pio_txf_addr,
            count=len(buf),
            ctrl=dma.pack_ctrl(size=0, inc_read=True, inc_write=False,
                                treq_sel=self._dma_treq),
            trigger=True,
        )
        while dma.active():
            pass

        mem32[_GPIO_OUT_SET] = self._cs_mask

    # -----------------------------------------------------------------------
    # Ultra-fast register-level bus helpers (control writes — unchanged,
    # low call frequency so the 4th instruction here costs nothing real)
    # -----------------------------------------------------------------------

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
    # OPTIMIZATION #1 — viper inner loop, 3 mem32 ops/byte instead of 4.
    #
    # Original sequence (4 ops): CLR data, SET data, CLR wr, SET wr.
    # New sequence (3 ops): CLR(data|wr) together, SET data, SET wr.
    # This is safe because the ILI9486 8080 write cycle only requires data
    # to be stable *before WR's rising edge* (tDST) — there's no setup
    # requirement tied to WR's falling edge, so clearing data and dropping
    # WR low in the same instruction is fine. The data-valid -> WR-rising
    # gap (the part that actually matters for signal integrity) is left
    # untouched: it's still exactly one instruction, same as before.
    # -----------------------------------------------------------------------

    @micropython.viper
    def _push_pixels_raw(self, buf: ptr8, n_bytes: int):
        gpio_clr   = ptr32(_GPIO_OUT_CLR)
        gpio_set   = ptr32(_GPIO_OUT_SET)
        db         = int(self._db_base)
        clear_mask = int(self._db_mask) | int(self._wr_mask)
        wr_mask    = int(self._wr_mask)
        i = 0
        while i < n_bytes:
            v = int(buf[i]) << db
            gpio_clr[0] = clear_mask
            gpio_set[0] = v
            gpio_set[0] = wr_mask
            i += 1

    @micropython.viper
    def _push_pixels_raw_safe(self, buf: ptr8, n_bytes: int):
        """Original 4-op/byte version, kept as a fallback — switch back to
        this in push_pixels()/push_block() below if you see colour
        speckling or tearing with the 3-op version on your specific panel."""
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
        """Stream an RGB565 bytearray to the display (window must be set first)."""
        mem32[_GPIO_OUT_SET] = self._dc_mask
        mem32[_GPIO_OUT_CLR] = self._cs_mask
        self._push_pixels_raw(buf, len(buf))
        mem32[_GPIO_OUT_SET] = self._cs_mask

    @micropython.native
    def push_block(self, color: int, n_pixels: int):
        """
        Push n_pixels of the same colour to the display (window must be set).

        OPTIMIZATION #2: skip refilling the line buffer if the previous
        call used the same colour — very common for repeated same-colour
        fills (widget backgrounds, fill_screen, etc).
        """
        hi = (color >> 8) & 0xFF
        lo = color & 0xFF
        buf = self._line_buf

        if self._last_fill_color != color:
            chunk = min(n_pixels, _BUF_PIXELS)
            i = 0
            while i < chunk * 2:
                buf[i]     = hi
                buf[i + 1] = lo
                i += 2
            self._last_fill_color = color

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
    # Address window (OPTIMIZATION #1 applied here too — same 3-op pattern)
    # -----------------------------------------------------------------------

    @micropython.native
    def set_window(self, x0: int, y0: int, x1: int, y1: int):
        """Set active drawing window and issue RAMWR command."""
        db = self._db_base
        wm = self._wr_mask
        cm = self._cs_mask
        dm = self._db_mask
        clear_mask = dm | wm

        def _send(v):
            mem32[_GPIO_OUT_CLR] = clear_mask
            mem32[_GPIO_OUT_SET] = (v & 0xFF) << db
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
    # Drawing primitives (all use push_block / push_pixels internally)
    # -----------------------------------------------------------------------

    @micropython.native
    def fill_rect(self, x: int, y: int, w: int, h: int, color: int):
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
    # Text — OPTIMIZATION #3 applied to the bg_fill=True path
    # -----------------------------------------------------------------------

    def draw_char(self, x: int, y: int, char: str, color: int, bg: int = 0,
                  size: int = 1, bg_fill: bool = False):
        from ili9486.fonts import FONT5x7
        c = ord(char)
        if c < 0x20 or c > 0x7E:
            c = 0x3F
        glyph = FONT5x7[c - 0x20]

        if not bg_fill:
            # Sparse path: only touch "on" pixels. Already optimal — most
            # glyphs are <20 set pixels, so per-pixel writes beat building
            # and pushing a buffer that's mostly background we don't want
            # to draw anyway.
            for col in range(5):
                line = glyph[col]
                for row in range(8):
                    if line & (1 << row):
                        if size == 1:
                            self.draw_pixel(x+col, y+row, color)
                        else:
                            self.fill_rect(x+col*size, y+row*size, size, size, color)
            return

        # Dense path: render the whole glyph cell (including background)
        # into a local buffer and push it in ONE set_window + push_pixels
        # call, instead of up to 35 separate fill_rect calls (each of
        # which is itself a full set_window + push_block).
        gw, gh = 5 * size, 8 * size
        cell = bytearray(gw * gh * 2)
        hi_fg, lo_fg = (color >> 8) & 0xFF, color & 0xFF
        hi_bg, lo_bg = (bg >> 8) & 0xFF, bg & 0xFF
        i = 0
        for row in range(8):
            for _ in range(size):
                for col in range(5):
                    on = glyph[col] & (1 << row)
                    hi, lo = (hi_fg, lo_fg) if on else (hi_bg, lo_bg)
                    for _ in range(size):
                        cell[i] = hi
                        cell[i+1] = lo
                        i += 2
        self.set_window(x, y, x + gw - 1, y + gh - 1)
        self.push_pixels(cell)

    def draw_text(self, x: int, y: int, text: str, color: int, bg: int = 0,
                  size: int = 1, bg_fill: bool = False):
        cx = x
        for ch in text:
            if ch == '\n':
                y += 8 * size
                cx = x
                continue
            self.draw_char(cx, y, ch, color, bg, size, bg_fill)
            cx += 6 * size
        return cx

    # -----------------------------------------------------------------------
    # Bitmap blitting
    # -----------------------------------------------------------------------

    def draw_bitmap(self, x: int, y: int, bitmap, w: int, h: int, color: int, bg: int = 0):
        byte_width = (w+7)//8
        for j in range(h):
            for i in range(w):
                if bitmap[j*byte_width+i//8] & (1<<(7-(i%8))):
                    self.draw_pixel(x+i,y+j,color)
                else:
                    self.draw_pixel(x+i,y+j,bg)

    @micropython.native
    def draw_rgb565_bitmap(self, x: int, y: int, bitmap, w: int, h: int):
        self.set_window(x, y, x+w-1, y+h-1)
        self.push_pixels(bitmap)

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
    # Colour utilities
    # -----------------------------------------------------------------------

    @staticmethod
    def color565(r: int, g: int, b: int) -> int:
        return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)

    color_rgb = color565