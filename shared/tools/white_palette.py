"""Convert a talk's colours from the black theme to the white one (shared/theme/white.css), in place.

The rule, the same for every talk:
  neutral greys (channels within NEUTRAL of each other) flip lightness, v -> 255 - v, so what was bright on black is
  dark on white and what stepped back stays stepped back (background #000 -> #FFF, text #EDEDED -> #121212);
  hued colours keep their hue and saturation and are darkened only as far as needed to reach a contrast against white
  of 3.0 (graphics, WCAG 1.4.11), or 4.5 for the colours given with --text (used as text); otherwise left as they are.
Colours are found as #rgb, #rrggbb, #rrggbbaa, rgb() and rgba() in .css, .json, .js, .svg and .html files.
PNG images (--image IN OUT): near-neutral pixels flip lightness, hued pixels and alpha are kept (white lettering
on a logo becomes black; a crimson shield stays crimson).

  python3 shared/tools/white_palette.py <files...>              dry run: the table of colours and what each becomes
  python3 shared/tools/white_palette.py <files...> --write      rewrite the files in place
  python3 shared/tools/white_palette.py --text "#4FB3BF" <files...> --write
  python3 shared/tools/white_palette.py --image in.png out.png

Every colour is reported with its contrast on black before and on white after; any below 4.5 after is marked, since
it must not carry text.
"""

import argparse
import colorsys
import re
import sys

NEUTRAL = 6
COLOR = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*(?:,\s*[\d.]+\s*)?\)")


def luminance(rgb):
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def is_neutral(rgb):
    return max(rgb) - min(rgb) <= NEUTRAL


def convert(rgb, target=3.0):
    """The white-theme colour for one black-theme colour (r, g, b), 0-255."""
    if is_neutral(rgb):
        return tuple(255 - c for c in rgb)
    if contrast(rgb, (255, 255, 255)) >= target:
        return tuple(rgb)
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    while l > 0:
        l = max(0.0, l - 0.005)
        out = tuple(round(c * 255) for c in colorsys.hls_to_rgb(h, l, s))
        if contrast(out, (255, 255, 255)) >= target:
            return out
    return (0, 0, 0)


def parse(token):
    if token.startswith("#"):
        h = token[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)), (h[6:8] if len(h) == 8 else None), "hex"
    nums = re.findall(r"[\d.]+", token)
    return tuple(int(n) for n in nums[:3]), (nums[3] if len(nums) == 4 else None), "rgba" if len(nums) == 4 else "rgb"


def render(rgb, alpha, kind):
    if kind == "hex":
        return "#" + "".join(f"{c:02X}" for c in rgb) + (alpha.upper() if alpha else "")
    if kind == "rgba":
        return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {alpha})"
    return f"rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"


def convert_files(paths, text_colors, write):
    texts = {tuple(parse(t)[0]) for t in text_colors}
    seen = {}
    for path in paths:
        src = open(path, encoding="utf-8").read()

        def swap(m):
            rgb, alpha, kind = parse(m.group(0))
            out = convert(rgb, 4.5 if rgb in texts else 3.0)
            seen.setdefault(rgb, [out, set()])[1].add(path)
            return render(out, alpha, kind)

        new = COLOR.sub(swap, src)
        if write and new != src:
            open(path, "w", encoding="utf-8").write(new)
    print(f"{'black theme':>12}  {'on black':>8}   {'white theme':>12}  {'on white':>8}")
    for rgb, (out, files) in sorted(seen.items(), key=lambda kv: -luminance(kv[0])):
        flag = "" if contrast(out, (255, 255, 255)) >= 4.5 else "  < 4.5: not for text"
        print(f"{render(rgb, None, 'hex'):>12}  {contrast(rgb, (0, 0, 0)):8.1f}   {render(out, None, 'hex'):>12}  "
              f"{contrast(out, (255, 255, 255)):8.1f}{flag}")
    print(f"{len(seen)} colours in {len(paths)} files" + ("" if write else " (dry run: nothing written)"))


def convert_image(src, dst):
    import numpy as np
    from PIL import Image
    im = np.asarray(Image.open(src).convert("RGBA")).astype(float)
    rgb, a = im[..., :3], im[..., 3:]
    spread = rgb.max(-1, keepdims=True) - rgb.min(-1, keepdims=True)
    flipped = np.where(spread <= 40, 255 - rgb, rgb)            # near-neutral pixels flip; antialiased edges too
    Image.fromarray(np.concatenate([flipped, a], -1).astype("uint8")).save(dst)
    print(f"{src} -> {dst}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="*")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--text", action="append", default=[], help="a colour used as text: held to 4.5:1")
    ap.add_argument("--image", nargs=2, metavar=("IN", "OUT"))
    a = ap.parse_args()
    if a.image:
        convert_image(*a.image)
    if a.files:
        convert_files(a.files, a.text, a.write)
    if not a.image and not a.files:
        ap.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
