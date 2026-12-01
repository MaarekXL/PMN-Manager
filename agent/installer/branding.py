"""Render the installer artwork using the PMN-Manager dashboard palette."""

import os
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont


BACKGROUND = '#060A18'
PANEL = '#0D1530'
TRACK = '#303951'
CYAN = '#22E5EA'
RED = '#E5112E'
TEXT = '#EDEFF3'


def mark(width=256):
    image = Image.new('RGBA', (256, 256))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((7, 7, 248, 248), radius=54, fill=BACKGROUND)
    draw.rounded_rectangle((19, 19, 236, 236), radius=44, fill=PANEL, outline=TRACK, width=5)
    draw.line([(46, 147), (82, 147), (103, 106), (126, 165), (161, 98), (180, 119), (210, 119)],
              fill=CYAN, width=13, joint='curve')
    draw.ellipse((193, 103, 225, 135), fill=RED)
    return image.resize((width, width), Image.Resampling.LANCZOS)


def sidebar(path):
    image = Image.new('RGB', (328, 628), BACKGROUND)
    draw = ImageDraw.Draw(image)
    for row in range(628):
        blend = row / 628
        shade = tuple(round(start + (end - start) * blend)
                      for start, end in zip((6, 10, 24), (13, 21, 48)))
        draw.line((0, row, 328, row), fill=shade)
    for y in range(24, 628, 40):
        for x in range(24, 328, 40):
            draw.ellipse((x, y, x + 2, y + 2), fill=TRACK)
    draw.rectangle((0, 0, 6, 627), fill=RED)
    draw.rectangle((7, 609, 327, 612), fill=CYAN)
    symbol = mark(150)
    image.paste(symbol, (89, 160), symbol)
    font_dir = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    title = ImageFont.truetype(str(font_dir / 'segoeuib.ttf'), 66)
    subtitle = ImageFont.truetype(str(font_dir / 'segoeui.ttf'), 24)
    draw.text((164, 361), 'PMN', font=title, fill=TEXT, anchor='mm')
    draw.text((164, 412), 'MANAGER', font=subtitle, fill=CYAN, anchor='mm')
    image.save(path)


def main(output):
    output.mkdir(parents=True, exist_ok=True)
    mark().save(output / 'PMN.ico', sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    mark(120).save(output / 'PMN-mark.png')
    sidebar(output / 'PMN-sidebar.png')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
