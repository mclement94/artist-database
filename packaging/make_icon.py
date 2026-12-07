"""
Makes packaging/icon.icns (the app icon) from packaging/icon-source.png:
the logo is trimmed and centred on a white rounded square, the Mac app icon shape.
To change the icon: replace icon-source.png (square PNG, ideally 1024x1024), delete icon.icns, rebuild.
"""
import os
import subprocess
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "icon-source.png")


def logo():
    """The source image with its white/transparent border trimmed off."""
    img = Image.open(SOURCE).convert("RGBA")
    flat = Image.new("RGBA", img.size, "white")
    flat.alpha_composite(img)
    box = ImageChops.difference(flat.convert("RGB"), Image.new("RGB", img.size, "white")).getbbox()
    return flat.crop(box) if box else flat


def icon_1024(art):
    canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    body = (100, 100, 924, 924)  # Apple's grid: 824 px body with room for the shadow
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((100, 112, 924, 936), radius=185, fill=(0, 0, 0, 70))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(14)))
    ImageDraw.Draw(canvas).rounded_rectangle(body, radius=185, fill="white")
    room = 560  # the logo's longest side, leaving a calm margin inside the rounded square
    art = art.copy()
    art.thumbnail((room, room), Image.LANCZOS)
    canvas.alpha_composite(art, ((1024 - art.width) // 2, (1024 - art.height) // 2))
    return canvas


big = icon_1024(logo())
big.save(os.path.join(HERE, "icon-preview.png"))
iconset = os.path.join(tempfile.mkdtemp(), "icon.iconset")
os.makedirs(iconset)
for n in (16, 32, 128, 256, 512):
    big.resize((n, n), Image.LANCZOS).save(os.path.join(iconset, f"icon_{n}x{n}.png"))
    big.resize((n * 2, n * 2), Image.LANCZOS).save(os.path.join(iconset, f"icon_{n}x{n}@2x.png"))
subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(HERE, "icon.icns")], check=True)
print("packaging/icon.icns")
