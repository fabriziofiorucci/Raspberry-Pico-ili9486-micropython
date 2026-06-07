"""
Example 04 – Live System Dashboard
ILI9486 3.5" TFT LCD  +  Raspberry Pi Pico (RP2040)

Loads a raw RGB565 binary image from an SD card and displays it on the TFT.

Image format
------------
The display expects raw RGB565 — 2 bytes per pixel, big-endian, row-major,
no header.  Convert any image to this format on your PC before copying to SD:

    Using Python + Pillow:

        from PIL import Image
        img = Image.open("photo.jpg").convert("RGB")
        img = img.resize((480, 320))          # match your target resolution
        with open("photo.bin", "wb") as f:
            for r, g, b in img.getdata():
                rgb565 = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
                f.write(rgb565.to_bytes(2, "big"))

    Or with ImageMagick:

        magick photo.jpg -resize 480x320! -depth 8 RGB:- |
        python3 -c "
        import sys, struct
        data = sys.stdin.buffer.read()
        out = bytearray()
        for i in range(0, len(data), 3):
            r,g,b = data[i],data[i+1],data[i+2]
            out += struct.pack('>H', ((r&0xF8)<<8)|((g&0xFC)<<3)|(b>>3))
        sys.stdout.buffer.write(out)
        " > photo.bin

SD wiring (SPI, default pins)
------------------------------
    SD CS/SS → GP17
    SD MOSI  → GP19
    SD MISO  → GP16
    SD SCK   → GP18

"""

import os
import machine
import sdcard
from ili9486 import ILI9486

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

IMAGE_PATH  = "/sd/photo.bin"   # path on the SD card
IMG_WIDTH   = 480               # pixels — must match your converted image
IMG_HEIGHT  = 320

# SD card SPI pins
SD_MISO = 16
SD_CS   = 17
SD_SCK  = 18
SD_MOSI = 19

# Read chunk size in pixels.  480 px = one full landscape row = 960 bytes.
# Larger chunks are faster but use more RAM.  Keep it a multiple of IMG_WIDTH
# so rows are always aligned.
CHUNK_PIXELS = 480
CHUNK_BYTES  = CHUNK_PIXELS * 2


# ---------------------------------------------------------------------------
# Mount SD card
# ---------------------------------------------------------------------------

def mount_sd():
    spi = machine.SPI(
        0,
        baudrate=20_000_000,
        polarity=0,
        phase=0,
        sck=machine.Pin(SD_SCK),
        mosi=machine.Pin(SD_MOSI),
        miso=machine.Pin(SD_MISO),
    )
    cs  = machine.Pin(SD_CS, machine.Pin.OUT)
    sd  = sdcard.SDCard(spi, cs)
    vfs = os.VfsFat(sd)
    os.mount(vfs, "/sd")
    print("SD card mounted at /sd")
    print("Contents:", os.listdir("/sd"))


# ---------------------------------------------------------------------------
# Display a raw RGB565 .bin file
# ---------------------------------------------------------------------------

def display_image(tft, path, w, h):
    """
    Stream a raw RGB565 binary file from SD directly to the display.

    The file is read in CHUNK_BYTES slices and fed straight into
    tft.push_pixels() — the same viper fast-path used by draw_rgb565_bitmap.
    Peak RAM use is just CHUNK_BYTES (960 bytes at default settings).
    """
    total_bytes = w * h * 2

    try:
        size = os.stat(path)[6]
    except OSError:
        print(f"ERROR: file not found — {path}")
        return

    if size < total_bytes:
        print(f"WARNING: file is {size} bytes but {w}×{h} image needs "
              f"{total_bytes} bytes.  Image may be truncated.")

    print(f"Displaying {path}  ({w}×{h}, {size} bytes) …")

    # Set the drawing window once for the whole image
    tft.set_window(0, 0, w - 1, h - 1)

    buf = bytearray(CHUNK_BYTES)
    mv  = memoryview(buf)          # avoid copies when slicing

    with open(path, "rb") as f:
        remaining = total_bytes
        while remaining > 0:
            to_read = min(CHUNK_BYTES, remaining)
            n = f.readinto(mv[:to_read])
            if n == 0:
                break                          # unexpected EOF
            tft.push_pixels(mv[:n])
            remaining -= n

    print("Done.")


# ---------------------------------------------------------------------------
# Slideshow helper — display every .bin in a folder, one after another
# ---------------------------------------------------------------------------

def slideshow(tft, folder="/sd", delay_ms=3000):
    """
    Cycle through all .bin files in *folder*, displaying each for delay_ms ms.
    Images must all be IMG_WIDTH × IMG_HEIGHT.
    """
    while True:
        files = [f for f in os.listdir(folder) if f.lower().endswith(".bin")]
        if not files:
            print("No .bin images found in", folder)
            return

        for fname in sorted(files):
            path = folder + "/" + fname
            display_image(tft, path, IMG_WIDTH, IMG_HEIGHT)
            machine.idle()
            import time
            time.sleep_ms(delay_ms)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Initialise display (landscape, default pins)
    tft = ILI9486(rotation=1)
    tft.fill_screen(tft.color565(0, 0, 0))

    # Mount SD card
    mount_sd()

    # --- Option A: show a single image ---
    display_image(tft, IMAGE_PATH, IMG_WIDTH, IMG_HEIGHT)

    # --- Option B: run a slideshow of every .bin in /sd ---
    # slideshow(tft, folder="/sd", delay_ms=4000)


if __name__ == "__main__":
    main()
