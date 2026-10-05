"""Generates the SamDownloader icon for Windows (.ico) and Android (mipmaps)."""
import os
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 1024


def draw_icon(rounded=True):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # Diagonal purple -> pink gradient
    grad = Image.new("RGBA", (S, S))
    px = grad.load()
    a, b = (124, 92, 255), (255, 79, 163)
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    if rounded:
        md.rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=255)
    else:
        md.rectangle((0, 0, S, S), fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    w = (255, 255, 255, 255)
    # Down arrow
    d.rounded_rectangle((452, 210, 572, 560), radius=40, fill=w)
    d.polygon([(300, 500), (724, 500), (512, 730)], fill=w)
    # Tray
    d.rounded_rectangle((260, 780, 764, 850), radius=35, fill=w)
    return img


def main():
    icon = draw_icon()
    win = os.path.join(ROOT, "assets")
    os.makedirs(win, exist_ok=True)
    icon.save(os.path.join(win, "icon.ico"), sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    icon.resize((512, 512), Image.LANCZOS).save(os.path.join(win, "icon.png"))
    # macOS app icon, and a square one for the iPhone Home Screen (iOS rounds the corners itself).
    icon.save(os.path.join(win, "icon.icns"))
    draw_icon(rounded=False).resize((512, 512), Image.LANCZOS).convert("RGB").save(os.path.join(win, "icon-square.png"))

    # iOS app icon: one 1024px square image (iOS rounds the corners).
    ios_icons = os.path.join(ROOT, "ios", "SamDownloader", "Assets.xcassets", "AppIcon.appiconset")
    os.makedirs(ios_icons, exist_ok=True)
    draw_icon(rounded=False).convert("RGB").save(os.path.join(ios_icons, "icon-1024.png"))
    with open(os.path.join(ios_icons, "Contents.json"), "w") as f:
        f.write('{"images":[{"filename":"icon-1024.png","idiom":"universal","platform":"ios","size":"1024x1024"}],'
                '"info":{"author":"xcode","version":1}}\n')
    with open(os.path.join(os.path.dirname(ios_icons), "Contents.json"), "w") as f:
        f.write('{"info":{"author":"xcode","version":1}}\n')

    res = os.path.join(ROOT, "android", "app", "src", "main", "res")
    square = draw_icon(rounded=False)
    for name, size in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
        d = os.path.join(res, f"mipmap-{name}")
        os.makedirs(d, exist_ok=True)
        icon.resize((size, size), Image.LANCZOS).save(os.path.join(d, "ic_launcher.png"))
        # Round variant: circle-masked
        r = square.resize((size, size), Image.LANCZOS)
        m = Image.new("L", (size, size), 0)
        ImageDraw.Draw(m).ellipse((0, 0, size - 1, size - 1), fill=255)
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(r, (0, 0), m)
        out.save(os.path.join(d, "ic_launcher_round.png"))
    print("icons written")


if __name__ == "__main__":
    main()
