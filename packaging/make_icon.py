"""Draws the app icon (a painter's palette) and writes packaging/icon.icns."""
import os
import subprocess
import tempfile

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))


def draw(size):
    s = size / 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([80 * s, 80 * s, 944 * s, 944 * s], radius=190 * s, fill=(246, 240, 228, 255))
    d.ellipse([190 * s, 250 * s, 840 * s, 790 * s], fill=(201, 151, 96, 255))       # palette
    d.ellipse([560 * s, 560 * s, 700 * s, 700 * s], fill=(246, 240, 228, 255))      # thumb hole
    for (x, y), c in zip([(330, 380), (480, 330), (630, 380), (330, 560)],
                         [(220, 60, 60), (240, 190, 40), (60, 120, 210), (60, 160, 90)]):
        d.ellipse([(x - 55) * s, (y - 55) * s, (x + 55) * s, (y + 55) * s], fill=c + (255,))
    return img


iconset = os.path.join(tempfile.mkdtemp(), "icon.iconset")
os.makedirs(iconset)
for n in (16, 32, 128, 256, 512):
    draw(n).save(os.path.join(iconset, f"icon_{n}x{n}.png"))
    draw(n * 2).save(os.path.join(iconset, f"icon_{n}x{n}@2x.png"))
subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(HERE, "icon.icns")], check=True)
print("packaging/icon.icns")
