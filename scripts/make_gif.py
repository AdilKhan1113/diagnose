"""Assemble captured PNG frames into docs/img/demo.gif.

uv run --with pillow python scripts/make_gif.py frames docs/img/demo.gif
"""

import sys
from pathlib import Path

from PIL import Image


def main() -> None:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    frames = [Image.open(p).convert("RGB") for p in sorted(src.glob("frame-*.png"))]
    if not frames:
        sys.exit("no frames")
    # One shared adaptive palette keeps colours stable from frame to frame and the file small.
    palette = frames[-1].quantize(colors=128, method=Image.Quantize.MEDIANCUT)
    quantized = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    quantized[0].save(dst, save_all=True, append_images=quantized[1:], duration=220, loop=0, optimize=True)
    print(f"{dst}: {len(frames)} frames, {dst.stat().st_size / 1024:.0f} KiB")


if __name__ == "__main__":
    main()
