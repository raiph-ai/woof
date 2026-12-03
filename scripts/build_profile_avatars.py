#!/usr/bin/env python3
"""Extract the approved three-by-two wolf sheet without altering its artwork."""
import argparse
from pathlib import Path
from PIL import Image

VARIANTS = ('gold', 'forest', 'blue', 'rose-flower', 'lavender-bow', 'ember')


def build(sheet, destination):
    source = Image.open(sheet).convert('RGB')
    width, height = source.size
    destination.mkdir(parents=True, exist_ok=True)
    for index, name in enumerate(VARIANTS):
        col, row = index % 3, index // 3
        tile = source.crop((col * width // 3, row * height // 2,
                            (col + 1) * width // 3, (row + 1) * height // 2))
        # The supplied sheet has white gutters. Bound the dark outlines, not the pale fur.
        mask = tile.convert('L').point([255 if value < 220 else 0 for value in range(256)])
        bounds = mask.getbbox()
        if not bounds or min(bounds[:2]) < 2 or bounds[2] > tile.width - 2 or bounds[3] > tile.height - 2:
            raise ValueError('Missing or clipped avatar: ' + name)
        art = tile.crop(bounds)
        edge = max(art.size)
        padding = round(edge * .07)
        square = Image.new('RGB', (edge + 2 * padding, edge + 2 * padding), 'white')
        square.paste(art, ((square.width - art.width) // 2, (square.height - art.height) // 2))
        result = square.resize((512, 512), Image.Resampling.LANCZOS)
        output = destination / ('wolf-' + name + '.png')
        result.save(output, optimize=True)
        assert result.size == (512, 512)
        print(name, 'source bounds:', bounds, 'output:', output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sheet', type=Path)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent.parent / 'web' / 'avatars')
    args = parser.parse_args()
    build(args.sheet, args.output)
