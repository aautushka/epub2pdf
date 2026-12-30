#!/usr/bin/env python3
"""
epub2pdf — Convert EPUB to a beautifully formatted PDF for tablet reading.
Usage: python epub2pdf.py input.epub [output.pdf] [--device DEVICE] [--no-cv] [--no-sr]
"""

import argparse
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET


# ── Device presets ───────────────────────────────────────────────────────────
# Each preset defines the physical page size (matching the screen) and margins.
# "ipad-pro" targets the 12.9" iPad Pro; "ipad" covers the 10.2" iPad (9th gen)
# and similarly-sized 10.3" Android tablets (e.g. Huawei MatePad).
DEVICE_PRESETS: dict[str, dict] = {
    "ipad-pro": dict(
        page_w=7.76, page_h=10.34,
        margin_lr=1.15, margin_top="0.82in", margin_bot="0.72in",
    ),
    "ipad": dict(
        page_w=6.14, page_h=8.18,
        margin_lr=0.70, margin_top="0.60in", margin_bot="0.52in",
    ),
}
DEFAULT_DEVICE = "ipad-pro"

# Active preset — overridden in main() via --device
PAGE_WIDTH       = "7.76in"
PAGE_HEIGHT      = "10.34in"
MARGIN_LR        = "1.15in"
MARGIN_TOP       = "0.82in"
MARGIN_BOT       = "0.72in"
CONTENT_WIDTH_IN  = 7.76 - 2 * 1.15   # usable width after margins = 5.46in
TARGET_LABEL_PT   = 8.0               # chart/diagram labels should render at ~8pt
TARGET_TABLE_PT   = 9.0               # rasterized table text should render at ~9pt
FORMULA_TARGET_PT = 8.5               # target cap/digit height in pt for formulas (matches 12pt prose)
SR_MAX_HEIGHT_PX  = 250               # images shorter than this are formula candidates
SR_MAX_SAT_STD    = 0.05              # saturation std below this → near-grayscale
SR_MIN_WHITE_FRAC = 0.55              # minimum fraction of near-white background pixels in formulas
SR_SCALE          = 4                 # upscale factor for formula images
FORMULA_DPI       = 200               # fallback DPI when formula glyph height cannot be measured

PAGE_CSS = r"""
/* Reset */
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

/* Page — margins controlled by Playwright, not here */
@page { size: __PAGE_SIZE__; }

/* Base */
html { font-size: 12pt; }
body {
  font-family: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Palatino, Georgia, serif;
  line-height: 1.38;
  color: #181818;
  text-rendering: optimizeLegibility;
  -webkit-font-smoothing: antialiased;
  overflow-wrap: break-word; /* prevent long URLs in notes from triggering Chromium page scaling */
  orphans: 3;
  widows: 3;
}

/* Headings */
h1, h2, h3, h4, h5, h6 {
  color: #111;
  page-break-after: avoid;
  page-break-inside: avoid;
}
h1 {
  font-size: 1.6em;
  font-weight: normal;
  text-align: center;
  letter-spacing: 0.04em;
  line-height: 1.2;
  margin: 1.6em 0 1.0em;
  padding-bottom: 0.5em;
  border-bottom: 0.75pt solid #bbb;
}
/* chapter-number h1 followed by chapter-title h1: suppress double border */
h1:has(+ h1) { border-bottom: none; padding-bottom: 0; margin-bottom: 0.15em; }
h2 {
  font-size: 1em;
  font-weight: normal;
  font-variant: small-caps;
  font-variant-caps: small-caps;
  letter-spacing: 0.08em;
  line-height: 1.3;
  margin: 1.6em 0 0.8em;
}
h1 + h2 {
  text-align: center;
  margin-top: -0.4em;
  margin-bottom: 1.0em;
}
h3 {
  font-size: 0.9em;
  font-weight: normal;
  font-style: normal;
  font-variant: small-caps;
  letter-spacing: 0.06em;
  line-height: 1.3;
  margin: 1.2em 0 0.6em;
}
h4 { font-size: 1em; font-weight: bold; font-style: italic; margin: 1.2em 0 0.3em; }
h5, h6 { font-size: 0.95em; font-style: italic; margin: 1em 0 0.3em; }

/* Paragraphs — indent only, zero inter-paragraph space */
p { margin: 0; text-align: justify; hyphens: auto; }
p + p { text-indent: 1.4em; }
/* Only h1 (chapter title) suppresses indent on the following paragraph;
   subheadings (h2-h6) follow with an indented paragraph like surrounding text */
h1 + p,
blockquote + p, figure + p, ul + p, ol + p,
div.chapter > p:first-child { text-indent: 0; }

/* Drop cap only on the first body paragraph that follows a chapter title */
div.chapter > h1 + p:not(.fig-caption):not(.no-dropcap)::first-letter,
div.chapter > h1 + figure.ornament + p:not(.fig-caption):not(.no-dropcap)::first-letter {
  float: left;
  font-size: 3.1em;
  line-height: 0.82;
  margin: 0.06em 0.08em 0 0;
  font-family: "Baskerville", "Hoefler Text", Georgia, serif;
}

/* Links */
a { color: inherit; text-decoration: none; }

/* Images */
/* Page break only when a new chapter heading (h1) begins a spine item */
div.chapter-start { page-break-before: always; }

img {
  max-width: 100%;
  height: auto;
  display: block;
  margin: 1.4em auto;
  page-break-inside: avoid;
}
img:not([style]) { max-height: 3.5in; }
/* Inline images within text (arrows, symbols) — never scale taller than font height (1em) */
p img, li img, td img, th img, dd img {
  display: inline;
  vertical-align: -0.15em;
  margin: 0 0.06em;
  max-height: 1.0em !important;
  width: auto !important;
}
figure { page-break-inside: avoid; break-inside: avoid; page-break-before: avoid; break-before: avoid; margin: 1.4em 0; text-align: center; }
figure.ornament { margin: 0.4em 0 0.8em; }
figure.ornament img { max-height: 0.14in !important; width: auto !important; margin: 0 auto; }
div.fig-block { page-break-inside: avoid; break-inside: avoid; margin: 1.2em 0; }
/* Figure caption paragraph: space above, caption styling, stays with its figure */
p.fig-caption {
  page-break-inside: avoid;
  break-inside: avoid;
  page-break-after: avoid;
  break-after: avoid;
  margin-top: 1.4em;
  margin-bottom: 0.3em;
  font-size: 0.82em;
  color: #444;
  text-align: center;
  text-indent: 0 !important;
  font-variant: small-caps;
  letter-spacing: 0.04em;
}
figcaption, p.fig-note {
  page-break-inside: avoid;
  break-inside: avoid;
  page-break-before: avoid;
  break-before: avoid;
  font-size: 0.82em;
  color: #444;
  margin-top: 0.4em;
  margin-bottom: 1.0em;
  text-align: center;
  text-indent: 0 !important;
  font-style: normal;
}

/* Blockquote */
blockquote {
  margin: 1em 1.8em;
  font-size: 0.96em;
  font-style: italic;
  color: #333;
}

/* Code */
code, kbd, samp {
  font-family: "Menlo", "Courier New", monospace;
  font-size: 0.84em;
}
pre {
  font-family: "Menlo", "Courier New", monospace;
  font-size: 0.82em;
  background: #f7f7f7;
  border-left: 2pt solid #ccc;
  padding: 0.8em 1em;
  page-break-inside: avoid;
  margin: 1.2em 0;
  white-space: pre-wrap;
  word-break: break-all;
}
pre code { font-size: inherit; }

/* Tables — booktabs style: horizontal rules only, no grid */
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82em;
  line-height: 1.3;
  margin: 1.5em 0;
  page-break-inside: auto;
}
tr { page-break-inside: avoid; }
thead tr:first-child th { border-top: 1.5pt solid #222; }
thead tr:last-child  th { border-bottom: 0.75pt solid #555; }
tbody tr:last-child  td { border-bottom: 1.5pt solid #222; }
th, td { padding: 0.28em 0.7em; text-align: left; vertical-align: top; border: none; }
th { font-weight: normal; font-variant: small-caps; letter-spacing: 0.04em; }

/* Lists */
ul, ol { margin: 0.6em 0 0.6em 1.8em; }
li { margin-bottom: 0.15em; }
li p { text-indent: 0; margin: 0; }
span.list_ornament { display: inline-block; width: 2em; margin-right: 0.25em; text-align: right; text-indent: 0; }

/* Horizontal rule → ornamental section break */
hr { border: none; margin: 1.8em 0; text-align: center; }
hr::after { content: "✦"; color: #bbb; font-size: 0.85em; letter-spacing: 0.4em; }

/* Superscripts / footnote markers — small, tight, don't disrupt line height */
sup, sub {
  font-size: 0.65em;
  line-height: 0;
  position: relative;
  vertical-align: baseline;
}
sup { top: -0.5em; }
sub { bottom: -0.3em; }

/* Footnotes */
.footnote, .footnotes {
  font-size: 0.83em;
  color: #555;
  border-top: 0.5pt solid #ccc;
  margin-top: 2em;
  padding-top: 0.6em;
}
"""

HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
{css}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def check_deps(use_cv: bool, use_sr: bool) -> tuple[bool, bool]:
    """Check deps; return (cv_available, sr_available)."""
    missing = []
    try:
        import bs4  # noqa: F401
    except ImportError:
        missing.append("beautifulsoup4")
    try:
        import playwright  # noqa: F401
    except ImportError:
        missing.append("playwright")
    if missing:
        die(
            f"Missing packages: pip install {' '.join(missing)}\n"
            "Also run: playwright install chromium"
        )

    # Pillow + numpy are shared by both CV and SR
    pil_ok = True
    if use_cv or use_sr:
        try:
            import PIL  # noqa: F401
        except ImportError:
            print("warning: Pillow not installed — CV/SR disabled (pip install Pillow)", file=sys.stderr)
            pil_ok = False

    numpy_ok = True
    if use_sr and pil_ok:
        try:
            import numpy  # noqa: F401
        except ImportError:
            print("warning: numpy not installed — SR disabled (pip install numpy)", file=sys.stderr)
            numpy_ok = False

    cv_ok = False
    if use_cv and pil_ok:
        try:
            import pytesseract
            pytesseract.get_tesseract_version()
            cv_ok = True
        except Exception:
            print("warning: pytesseract/Tesseract not available — CV sizing disabled\n"
                  "         pip install pytesseract  &&  brew install tesseract", file=sys.stderr)

    sr_ok = use_sr and pil_ok and numpy_ok
    return cv_ok, sr_ok


def extract_epub(epub_path: Path, dest: Path) -> None:
    with zipfile.ZipFile(epub_path) as zf:
        zf.extractall(dest)


def find_opf(root: Path) -> Path:
    container = ET.parse(root / "META-INF" / "container.xml")
    ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
    opf_rel = container.find(".//c:rootfile", ns).get("full-path")
    return root / opf_rel


def parse_opf(opf_path: Path) -> tuple[dict, list[Path]]:
    opf_dir = opf_path.parent
    tree = ET.parse(opf_path)
    ns = {
        "opf": "http://www.idpf.org/2007/opf",
        "dc":  "http://purl.org/dc/elements/1.1/",
    }

    meta: dict[str, str] = {}
    for tag in ("title", "creator", "language"):
        el = tree.find(f".//dc:{tag}", ns)
        if el is not None and el.text:
            meta[tag] = el.text.strip()

    # Manifest: collect HTML spine items and CSS files
    manifest: dict[str, Path] = {}
    css_paths: list[Path] = []
    for item in tree.findall(".//opf:item", ns):
        iid  = item.get("id", "")
        href = item.get("href", "")
        mt   = item.get("media-type", "")
        if not href:
            continue
        if "html" in mt or "xhtml" in mt:
            manifest[iid] = opf_dir / unquote(href)
        elif mt == "text/css":
            p = opf_dir / unquote(href)
            if p.exists():
                css_paths.append(p)

    # Spine order
    spine: list[Path] = []
    for itemref in tree.findall(".//opf:itemref", ns):
        idref = itemref.get("idref", "")
        if idref in manifest:
            p = manifest[idref]
            if p.exists():
                spine.append(p)

    return meta, spine, css_paths


def build_heading_class_map(css_paths: list[Path]) -> dict[str, str]:
    """Parse EPUB CSS files; return {class_name: 'h1'|'h2'} for <p> classes that are
    visually headings: large font-size (or large top margin for front/back-matter
    and chapter titles) AND a heading-related class name.
    Pure size (dropcap, big, etc.) without a semantic name is excluded."""
    import re
    # Class name must contain a heading-related word to qualify.
    _HEADING_NAME = re.compile(
        r'(?:^|[-_\d])(?:head|title|subtitle|subhead|subheading|chapter|chap|section|sec|heading|fm|bm)(?:[-_\d]|$)',
        re.IGNORECASE,
    )
    _NON_HEADING = re.compile(
        r'(?:^|[-_\d])(?:toc|contents|running|note|box|fig|tab|col|copy|dedi|epigraph|ack|index|source|verse)(?:[-_\d]|$)',
        re.IGNORECASE,
    )
    _TOC_TITLE = re.compile(r'toc[-_]?title', re.IGNORECASE)

    class_sizes: dict[str, float] = {}
    class_top_margins: dict[str, float] = {}
    for css_path in css_paths:
        try:
            css = css_path.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r'(?:[\w-]+)?\.([\w-]+)\s*\{([^}]+)\}', css):
                cls, props = m.group(1), m.group(2)
                if not _HEADING_NAME.search(cls):
                    continue  # not a semantic heading class
                if _NON_HEADING.search(cls) and not _TOC_TITLE.search(cls):
                    continue
                fs = re.search(r'font-size:\s*([\d.]+)em', props)
                if fs:
                    size = float(fs.group(1))
                    if size > class_sizes.get(cls, 0):
                        class_sizes[cls] = size
                # Detect large top margin (margin-top: Xem/X% or margin: Xem ...)
                mt = re.search(r'margin(?:-top)?:\s*([\d.]+)(em|%)', props)
                if mt:
                    val = float(mt.group(1))
                    unit = mt.group(2)
                    em_equiv = val / 3.0 if unit == "%" else val
                    if em_equiv > class_top_margins.get(cls, 0):
                        class_top_margins[cls] = em_equiv
        except Exception:
            pass

    heading_map: dict[str, str] = {}
    all_classes = set(class_sizes) | set(class_top_margins)
    for cls in all_classes:
        size = class_sizes.get(cls, 1.0)
        mt_em = class_top_margins.get(cls, 0.0)
        is_top_level = bool(re.search(
            r'(?:^|[-_\d])(?:title|chapter|chap|part|fm|bm|toc[-_]?title)(?:[-_\d]|$)',
            cls, re.IGNORECASE,
        )) and not bool(re.search(r'num', cls, re.IGNORECASE))
        if re.search(r'(?:^|[-_\d])sub(?:title|head|heading)?(?:[-_\d]|$)', cls, re.IGNORECASE):
            if size >= 1.1:
                heading_map[cls] = "h2"
        elif size >= 1.3 or (is_top_level and size >= 1.0 and mt_em >= 3.0):
            heading_map[cls] = "h1"
        elif size >= 1.1 or (size >= 1.0 and mt_em >= 1.4):
            heading_map[cls] = "h2"
    return heading_map


def _strip_legacy_media_blocks(css: str) -> str:
    """Remove legacy Kindle @media amzn-mobi / amzn-kf8 blocks (with nested braces)
    and CSS comments so their overrides don't clobber standard EPUB rules."""
    import re
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.DOTALL)
    out: list[str] = []
    i = 0
    n = len(css)
    while i < n:
        m = re.search(r'@media\s+[^{]+\{', css[i:], re.IGNORECASE)
        if not m:
            out.append(css[i:])
            break
        start = i + m.start()
        header = m.group(0)
        brace_open = i + m.end() - 1
        depth = 1
        j = brace_open + 1
        while j < n and depth > 0:
            if css[j] == '{':
                depth += 1
            elif css[j] == '}':
                depth -= 1
            j += 1
        out.append(css[i:start])
        # Drop legacy e-reader (amzn-mobi/kf8), dark-mode, and small-screen max-width media blocks;
        # only keep rules inside general screen/print/min-width media blocks.
        if not re.search(r'amzn-(?:mobi|kf8)|prefers-color-scheme\s*:\s*dark|max-width', header, re.IGNORECASE):
            out.append(css[brace_open + 1 : max(brace_open + 1, j - 1)])
        i = j
    return "".join(out)


def build_paragraph_style_map(css_paths: list[Path]) -> dict[str, str]:
    """Parse EPUB CSS files; return {class_name: inline_css_str} for paragraph/cell
    layout properties (alignment, indentation, margins, small font-size) that would
    otherwise be lost when EPUB stylesheets are stripped."""
    import re
    raw_props: dict[str, dict[str, str]] = {}
    for css_path in css_paths:
        try:
            css = _strip_legacy_media_blocks(css_path.read_text(encoding="utf-8", errors="replace"))
            for m in re.finditer(r'([^{}]+)\{([^}]*)\}', css):
                sel_group, body = m.group(1), m.group(2)
                for sel in sel_group.split(","):
                    sel = sel.strip()
                    # Only match standalone single-class selectors (e.g. ".list0" or "p.list0"),
                    # not compound overrides like ".center.list0" or ".center > span.list_ornament".
                    sm = re.match(r'^(?:p|div|td|th|li|span)?\.([\w-]+)$', sel, re.IGNORECASE)
                    if not sm:
                        continue
                    cls = sm.group(1)
                    d = raw_props.setdefault(cls, {})
                    for decl in body.split(";"):
                        if ":" not in decl:
                            continue
                        k, v = decl.split(":", 1)
                        d[k.strip().lower()] = v.strip()
        except Exception:
            pass

    style_map: dict[str, str] = {}
    for cls, d in raw_props.items():
        # Skip generic body-text classes and inline list ornaments (styled in PAGE_CSS)
        if re.search(r'^(?:calibre\d*|indent|x\d+-body-text|list_ornament)$', cls, re.IGNORECASE):
            continue

        kept: list[str] = []

        # Text alignment (center / right / left when non-prose)
        ta = d.get("text-align", "")
        if ta in ("center", "right"):
            kept.append(f"text-align: {ta}")
            kept.append("text-indent: 0")

        # Parse margin shorthand or individual margin properties
        mt_val = mb_val = ml_val = mr_val = 0.0
        if "margin" in d:
            parts = d["margin"].split()
            nums = []
            for p in parts:
                nm = re.match(r'^(-?[\d.]+)(em|pt|px|%)?$', p)
                if nm:
                    v = float(nm.group(1))
                    u = nm.group(2) or "em"
                    if u == "pt":
                        v /= 12.0
                    elif u == "px":
                        v /= 16.0
                    elif u == "%":
                        v /= 10.0
                    nums.append(v)
                else:
                    nums.append(0.0)
            if len(nums) == 1:
                mt_val = mb_val = ml_val = mr_val = nums[0]
            elif len(nums) == 2:
                mt_val, mb_val = nums[0], nums[0]
                mr_val, ml_val = nums[1], nums[1]
            elif len(nums) == 3:
                mt_val, mr_val, mb_val, ml_val = nums[0], nums[1], nums[2], nums[1]
            elif len(nums) >= 4:
                mt_val, mr_val, mb_val, ml_val = nums[0], nums[1], nums[2], nums[3]

        for side, attr in (("top", "margin-top"), ("bottom", "margin-bottom"),
                           ("left", "margin-left"), ("right", "margin-right")):
            if attr in d:
                nm = re.match(r'^(-?[\d.]+)(em|pt|px|%)?$', d[attr])
                if nm:
                    v = float(nm.group(1))
                    u = nm.group(2) or "em"
                    if u == "pt":
                        v /= 12.0
                    elif u == "px":
                        v /= 16.0
                    elif u == "%":
                        v /= 10.0
                    if side == "top":
                        mt_val = v
                    elif side == "bottom":
                        mb_val = v
                    elif side == "left":
                        ml_val = v
                    elif side == "right":
                        mr_val = v

        # Also check padding-left as left indent (used in some EPUBs for lists/hanging indents)
        if "padding-left" in d and ml_val == 0:
            nm = re.match(r'^(-?[\d.]+)(em|pt|px|%)?$', d["padding-left"])
            if nm:
                v = float(nm.group(1))
                u = nm.group(2) or "em"
                if u == "pt":
                    v /= 12.0
                elif u == "px":
                    v /= 16.0
                elif u == "%":
                    v /= 10.0
                ml_val = v

        # Text-indent: preserve explicit 0 or hanging negative indent.
        # Invariant: a negative hanging text-indent must never exceed margin-left,
        # otherwise the first line starts at x < 0 and gets clipped by the page margin.
        ti = d.get("text-indent", "")
        ti_m = re.match(r'^(-?[\d.]+)(em|pt|px|%)?$', ti)
        has_hanging_indent = False
        if ti_m:
            ti_v = float(ti_m.group(1))
            ti_u = ti_m.group(2) or "em"
            if ti_u == "pt":
                ti_v /= 12.0
            elif ti_u == "px":
                ti_v /= 16.0
            elif ti_u == "%":
                ti_v /= 10.0
            if ti_v < -0.05:
                ml_val = min(max(ml_val, abs(ti_v)), 4.5)
                ti_v = -min(abs(ti_v), ml_val, 2.25)
                has_hanging_indent = True
                kept.append(f"text-indent: {ti_v:.2f}em")
                if ta == "left":
                    kept.append("text-align: left")
            elif ti_v == 0.0 and "text-indent: 0" not in kept:
                kept.append("text-indent: 0")

        # Vertical spacing (scene breaks, paragraph transitions like indentt/noindentt/toc_chap)
        if mt_val >= 0.25:
            capped_mt = min(mt_val, 3.5)
            kept.append(f"margin-top: {capped_mt:.2f}em")
        if mb_val >= 0.25:
            capped_mb = min(mb_val, 2.5)
            kept.append(f"margin-bottom: {capped_mb:.2f}em")

        # Left/right block indentation (blockquotes, poems, TOC sub-items, hanging lists)
        if ml_val >= 0.5 or has_hanging_indent:
            kept.append(f"margin-left: {min(ml_val, 4.5):.2f}em")
            if ta == "left" and "text-align: left" not in kept:
                kept.append("text-align: left")
        if mr_val >= 0.5:
            kept.append(f"margin-right: {min(mr_val, 4.5):.2f}em")

        # Smaller font-size for copyright, footnotes, table notes, blockquotes
        fs = d.get("font-size", "")
        fs_m = re.match(r'^([\d.]+)em$', fs)
        if fs_m:
            fs_v = float(fs_m.group(1))
            if fs_v <= 0.82:
                kept.append(f"font-size: {max(fs_v, 0.72):.2f}em")
            elif re.search(r'blockquote|poem|epigraph|quote|verse|copy|fn|note|source', cls, re.IGNORECASE) and fs_v <= 0.95:
                kept.append(f"font-size: {fs_v:.2f}em")

        # Preserve italic or bold on semantic classes
        if d.get("font-style") == "italic":
            kept.append("font-style: italic")
        if d.get("font-weight") in ("bold", "700"):
            kept.append("font-weight: bold")

        if kept:
            style_map[cls] = "; ".join(kept) + ";"
    return style_map


def cv_image_width(img_path: Path) -> str | None:
    """OCR one image; return CSS width string scaled so labels read at TARGET_LABEL_PT
    (or TARGET_TABLE_PT for text-dense table images), or None."""
    try:
        from PIL import Image
        import pytesseract

        img = Image.open(img_path).convert("RGB")
        W, H = img.size

        def _clamp_dims(w_in: float, max_h: float = 3.0) -> float:
            w_in = min(w_in, CONTENT_WIDTH_IN * 0.95)
            h_in = w_in * H / W
            if h_in > max_h:
                w_in = max_h * W / H
            return max(w_in, 0.5)

        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        heights = [
            h for h, conf, text in zip(data["height"], data["conf"], data["text"])
            if isinstance(conf, (int, float)) and conf > 60   # 60 filters handwriting noise
            and isinstance(text, str) and text.strip()
            and h > 5
        ]

        if not heights:
            # No text detected — size by native pixel dimensions at assumed 150 DPI,
            # capped at 2.5in tall so pure-diagram images don't fill the page.
            w_in = W / 150
            h_in = H / 150
            if h_in > 2.5:
                w_in = 2.5 * W / H
            return f"{_clamp_dims(w_in):.3f}in"

        heights.sort()
        char_h_px = heights[len(heights) // 2]   # median detected text height

        # Text-dense images (>= 10 detected words, such as rasterized tables or multi-panel
        # exhibits) need readable 9pt text and enough vertical room (up to 6.2in) so their
        # columns and rows aren't crushed by the 3.0in diagram cap.
        if len(heights) >= 10:
            target_w = (W / char_h_px) * (TARGET_TABLE_PT / 72)
            max_h = min(6.2, CONTENT_WIDTH_IN * 1.15)
            return f"{_clamp_dims(target_w, max_h=max_h):.3f}in"

        target_w = (W / char_h_px) * (TARGET_LABEL_PT / 72)
        return f"{_clamp_dims(target_w, max_h=3.0):.3f}in"
    except Exception:
        return None


def is_formula_image(img: "Image.Image") -> bool:  # type: ignore[name-defined]
    """Return True if image looks like a typeset formula: short, near-grayscale,
    and mostly white/light paper background."""
    import numpy as np
    _, h = img.size
    if h > SR_MAX_HEIGHT_PX:
        return False
    rgb = np.array(img.convert("RGB"), dtype=np.float32)
    max_c = rgb.max(axis=2)
    min_c = rgb.min(axis=2)
    with np.errstate(divide="ignore", invalid="ignore"):
        sat = np.where(max_c > 0, (max_c - min_c) / max_c, 0.0)
    if float(sat.std()) >= SR_MAX_SAT_STD:
        return False
    gray = rgb.mean(axis=2)
    if float(np.mean(gray > 200)) < SR_MIN_WHITE_FRAC:
        return False
    return True


def measure_formula_glyph_px(img: "Image.Image") -> float | None:  # type: ignore[name-defined]
    """Measure the typical main-line character (cap/digit) height in pixels inside a
    formula image using 8-connected ink components, without OCR."""
    from collections import deque
    import numpy as np

    gray = np.array(img.convert("L"))
    h, w = gray.shape
    bw = gray < 180
    if not bw.any():
        return None

    visited = np.zeros_like(bw, dtype=bool)
    comp_heights: list[int] = []

    for r in range(h):
        for c in range(w):
            if bw[r, c] and not visited[r, c]:
                q = deque([(r, c)])
                visited[r, c] = True
                rmin = rmax = r
                cmin = cmax = c
                count = 0
                while q:
                    cr, cc = q.popleft()
                    count += 1
                    if cr < rmin:
                        rmin = cr
                    if cr > rmax:
                        rmax = cr
                    if cc < cmin:
                        cmin = cc
                    if cc > cmax:
                        cmax = cc
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            nr, nc = cr + dr, cc + dc
                            if 0 <= nr < h and 0 <= nc < w and bw[nr, nc] and not visited[nr, nc]:
                                visited[nr, nc] = True
                                q.append((nr, nc))
                ch = rmax - rmin + 1
                cw = cmax - cmin + 1
                # Keep character-sized blobs; drop tiny dots/bars (ch < 5) and wide
                # horizontal fraction/brace bars (cw > ch * 2.5).
                if ch >= 5 and cw <= ch * 2.5 and count >= 5:
                    comp_heights.append(ch)

    if not comp_heights:
        return None
    # 70th percentile selects main-line capital/digit height, ignoring subscripts
    # at the bottom end and occasional tall brackets/summation signs at the top end.
    return float(np.percentile(comp_heights, 70))


def estimate_formula_dpi(glyph_px_values: list[float]) -> float:
    """Compute a single book-wide effective DPI for formula images from measured
    per-image glyph heights so all equations render at a uniform font size."""
    import numpy as np
    valid = [g for g in glyph_px_values if g and g > 0]
    if not valid:
        return float(FORMULA_DPI)
    median_glyph_px = float(np.median(valid))
    target_in = FORMULA_TARGET_PT / 72.0
    dpi = median_glyph_px / target_in
    return float(min(max(dpi, 60.0), 600.0))


def calibrate_formula_dpi(formula_originals: dict[Path, tuple[int, int]]) -> float:
    """Measure glyph heights across all formula images in `formula_originals`
    (accounting for any in-place SR upscaling) and return the calibrated book DPI."""
    from PIL import Image
    glyphs: list[float] = []
    for p, (orig_w, orig_h) in formula_originals.items():
        try:
            with Image.open(p) as im:
                if im.size != (orig_w, orig_h) and orig_w > 0 and orig_h > 0:
                    im = im.resize((orig_w, orig_h), Image.BILINEAR)
                g = measure_formula_glyph_px(im)
                if g is not None:
                    glyphs.append(g)
        except Exception:
            pass
    return estimate_formula_dpi(glyphs)


def upscale_formulas(image_paths: list[Path]) -> dict[Path, tuple[int, int]]:
    """Upscale formula images in-place (Lanczos ×SR_SCALE).
    Returns {path: (original_W, original_H)} for every image that was upscaled."""
    from PIL import Image
    originals: dict[Path, tuple[int, int]] = {}
    n = len(image_paths)
    for i, p in enumerate(image_paths, 1):
        print(f"  SR  {i}/{n}: {p.name:<40}", end="\r", flush=True)
        try:
            img = Image.open(p)
            w, h = img.size
            # Skip ultra-wide thin divider rules/ornaments (e.g. 286×12) so their
            # native dimensions stay small and they aren't blurred by 4× upscaling.
            if h <= 20 and w >= h * 8:
                continue
            if is_formula_image(img):
                originals[p] = (w, h)
                upscaled = img.convert("L").resize(
                    (w * SR_SCALE, h * SR_SCALE), Image.LANCZOS
                )
                upscaled.save(p)
        except Exception:
            pass
    if n:
        print()
    return originals


def collect_image_paths(spine: list[Path]) -> list[Path]:
    """Return all unique image paths referenced in spine HTML files, in order."""
    from bs4 import BeautifulSoup
    seen: set[Path] = set()
    result: list[Path] = []
    for html_path in spine:
        try:
            soup = BeautifulSoup(html_path.read_bytes(), "lxml")
            for tag in soup.find_all("img"):
                src = tag.get("src", "")
                if src and not src.startswith(("http://", "https://", "data:")):
                    resolved = (html_path.parent / unquote(src)).resolve()
                    if resolved.exists() and resolved not in seen:
                        seen.add(resolved)
                        result.append(resolved)
        except Exception:
            pass
    return result


def run_ocr(
    image_paths: list[Path],
    formula_originals: dict[Path, tuple[int, int]] | None = None,
    formula_dpi: float | None = None,
) -> dict[Path, str | None]:
    """Compute CSS widths for all images in parallel (one thread per CPU core).
    Formula images use glyph-calibrated book DPI sizing; all others go through pytesseract OCR.
    ThreadPoolExecutor is used because pytesseract spawns external processes,
    releasing the GIL and making parallelism effective without pickle overhead."""
    import os
    from concurrent.futures import ThreadPoolExecutor, as_completed

    eff_dpi = (
        formula_dpi
        if formula_dpi is not None
        else (calibrate_formula_dpi(formula_originals) if formula_originals else float(FORMULA_DPI))
    )

    def _size_one(p: Path) -> tuple[Path, str | None]:
        if formula_originals and p in formula_originals:
            orig_w, orig_h = formula_originals[p]
            w_in = orig_w / eff_dpi
            h_in = orig_h / eff_dpi
            max_w = CONTENT_WIDTH_IN * 0.92
            max_h = 2.5
            scale = min(1.0, max_w / max(w_in, 1e-6), max_h / max(h_in, 1e-6))
            w_in = max(w_in * scale, 0.05)
            return p, f"{w_in:.3f}in"
        return p, cv_image_width(p)

    n = len(image_paths)
    sizes: dict[Path, str | None] = {}
    workers = min(os.cpu_count() or 4, n or 1)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(_size_one, p): p for p in image_paths}
        done = 0
        for fut in as_completed(futures):
            done += 1
            print(f"  OCR {done}/{n}", end="\r", flush=True)
            p, result = fut.result()
            sizes[p] = result
    if n:
        print()
    return sizes


def has_chapter_heading(html_path: Path,
                         heading_map: dict[str, str] | None = None) -> bool:
    """Return True if this spine item opens a new chapter or standalone front/back-matter section.
    heading_map accounts for EPUBs that use <p class="..."> instead of <h1>.
    Skips wrapper divs and looks at the first few block elements."""
    import re
    from bs4 import BeautifulSoup
    _SECTION_CLASS = re.compile(
        r'(?:^|[-_\d])(?:half[-_]?title|copy(?:right|t)?|dedi(?:cation)?|epigraph|toc[-_]?title)(?:[-_\d]|$)',
        re.IGNORECASE,
    )
    try:
        soup = BeautifulSoup(html_path.read_bytes(), "lxml")
        body = soup.find("body")
        if not body:
            return False
        checked = 0
        for el in body.find_all(["h1", "h2", "p"]):
            if not el.get_text(strip=True):
                continue
            classes = el.get("class", [])
            if el.name == "h1":
                return True
            if el.name == "h2" and any(
                re.search(r'(?:^|[-_\d])(?:chapter|chap|part|title|fm|bm)(?:[-_\d]|$)', c, re.IGNORECASE)
                for c in classes
            ):
                return True
            if checked == 0 and any(_SECTION_CLASS.search(c) for c in classes):
                return True
            if heading_map:
                for cls in classes:
                    if heading_map.get(cls) == "h1":
                        return True
                    if heading_map.get(cls) == "h2" and re.search(
                        r'(?:^|[-_\d])(?:half[-_]?title|chapter[-_]?title|chap[-_]?title|part[-_]?title|fm[-_]?head|bm[-_]?head)(?:[-_\d]|$)',
                        cls,
                        re.IGNORECASE,
                    ):
                        return True
            checked += 1
            if checked >= 3:  # chapter number + title = 2 elements max before giving up
                return False
        return False
    except Exception:
        return False


def _is_caption_para(p_tag) -> bool:
    """Return True if a <p> tag is a figure/table caption or title."""
    import re
    classes = " ".join(p_tag.get("class", []))
    if re.search(r'(?:^|[-_\d])(?:fig|tab|cap|caption|illustration)(?:[-_\d]|$)', classes, re.IGNORECASE):
        return True
    txt = p_tag.get_text(" ", strip=True)
    # Match standalone label ("Table 1.2") or label followed by punctuation/capitalized title,
    # not a prose sentence like "Table 1.2 summarizes this information."
    if re.match(
        r'^(?:figure|fig\.|table|tab\.|plate|chart|exhibit)\s+[\dIVX]+(?:\.[\dIVX]+)*(?:\s*$|\s*[:.\-–—]\s+\S|\s+[A-Z])',
        txt,
    ):
        return True
    return False


def _is_note_para(p_tag) -> bool:
    """Return True if a <p> tag immediately after a figure/table is a source/note caption."""
    import re
    classes = " ".join(p_tag.get("class", []))
    if re.search(r'(?:^|[-_\d])(?:tsource|source|fig[-_]?note|tab[-_]?note|caption)(?:[-_\d]|$)', classes, re.IGNORECASE):
        return True
    txt = p_tag.get_text(" ", strip=True)
    if re.match(r'^(?:notes?|sources?)\s*:', txt, re.IGNORECASE):
        return True
    return False


def _is_ornament_figure(fig_tag, heading_names: set[str] = {"h1", "h2", "h3"}) -> bool:
    """Return True if an image wrapper is a decorative chapter/heading divider ornament."""
    import re
    classes = " ".join(fig_tag.get("class", []))
    if re.search(r'(?:imagech\d*|orn(?:ament)?|divider|dingbat|fleur)', classes, re.IGNORECASE):
        return True
    img = fig_tag.find("img")
    if img:
        src = img.get("src", "")
        if src.startswith("file://"):
            try:
                from PIL import Image
                p = Path(unquote(urlparse(src).path))
                if p.exists():
                    with Image.open(p) as im:
                        w, h = im.size
                        if h <= 60 and w >= h * 4:
                            prev = fig_tag.find_previous_sibling()
                            if prev and prev.name in heading_names:
                                return True
            except Exception:
                pass
    return False


def chapter_body(html_path: Path, cv_sizes: dict[Path, str | None] | None = None,
                 new_chapter: bool = False,
                 heading_map: dict[str, str] | None = None,
                 style_map: dict[str, str] | None = None) -> str:
    """Return the inner body content of a chapter with absolute image paths."""
    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    import warnings
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

    raw = html_path.read_bytes()
    # Always use lxml (HTML mode) — lxml-xml would preserve XHTML self-closing
    # non-void elements like <em/> which Chromium HTML5 mode treats as an
    # unclosed opening tag, cascading italic/bold to end of document.
    try:
        soup = BeautifulSoup(raw, "lxml")
    except Exception:
        soup = BeautifulSoup(raw, "html.parser")

    # Resolve image paths to absolute file:// URIs
    for tag in soup.find_all(True):
        for attr in ("src", "href", "xlink:href"):
            val = tag.get(attr, "")
            if val and not val.startswith(("http://", "https://", "data:", "file://")):
                resolved = (html_path.parent / unquote(val)).resolve()
                if resolved.exists():
                    tag[attr] = resolved.as_uri()

    # Remove embedded EPUB stylesheets — our CSS takes over entirely
    for tag in soup.find_all(["style", "link"]):
        tag.decompose()

    # Remove empty index/poetry offset spacer spans
    import re as _re
    for span in list(soup.find_all("span")):
        if span.decomposed:
            continue
        if any(_re.search(r'^(?:indexoffset|poetryoffset)$', c, _re.IGNORECASE) for c in span.get("class", [])):
            span.decompose()

    # Remove duplicate MOBI fallback boxes (.textbox-mobi-show) only when a normal .textbox sibling exists
    for div in list(soup.find_all("div")):
        if div.decomposed:
            continue
        if any(_re.search(r'textbox-mobi-show', c, _re.IGNORECASE) for c in div.get("class", [])):
            parent = div.parent
            if parent and len(parent.find_all("div", recursive=False)) > 1:
                div.decompose()

    # Deduplicate images inside the same parent:
    # - Remove a fallback image (.squeeze-amzn / .mobi-only / .kf8-only) ONLY if another <img>
    #   exists in the same parent container (so a lone image in a MOBI->EPUB book is never lost).
    # - Remove consecutive sibling <img> tags with the exact same src.
    _mobi_img_re = _re.compile(r'(?:squeeze-amzn|amzn-show|mobi-only|kf8-only)', _re.IGNORECASE)
    for img in list(soup.find_all("img")):
        if img.decomposed:
            continue
        parent = img.parent
        if not parent:
            continue
        sibling_imgs = [el for el in parent.find_all("img", recursive=False) if not el.decomposed]
        if len(sibling_imgs) > 1 and any(_mobi_img_re.search(c) for c in img.get("class", [])):
            img.decompose()
            continue
        src = img.get("src", "")
        prv = img.find_previous_sibling()
        if src and prv and prv.name == "img" and prv.get("src") == src:
            img.decompose()

    # Strip inline styles and size attrs that fight our CSS
    for tag in soup.find_all(True):
        tag.attrs.pop("style", None)
        tag.attrs.pop("color", None)
    for tag in soup.find_all(["table", "thead", "tbody", "tfoot", "tr", "th", "td",
                               "img", "figure", "svg", "col", "colgroup"]):
        tag.attrs.pop("width", None)
        tag.attrs.pop("height", None)

    # Remap <p> tags that the EPUB CSS styled as headings (large font-size) to real h1/h2/h3.
    # This fixes Calibre-exported EPUBs that use <p class="Chapter-Title"> instead of <h1>.
    if heading_map:
        for p_tag in soup.find_all("p"):
            for cls in p_tag.get("class", []):
                if cls in heading_map:
                    p_tag.name = heading_map[cls]
                    break
        # If a chapter number (e.g. "Chapter 1") was promoted to h2 immediately before an h1
        # chapter title, promote it to h1 so the h1:has(+ h1) CSS rule pairs them cleanly.
        for h2_tag in soup.find_all("h2"):
            nxt = h2_tag.find_next_sibling()
            if nxt and nxt.name == "h1":
                h2_tag.name = "h1"

    # Promote image-only <p> and <div> wrappers to <figure> so they stay block/centered.
    # Leaves elements that mix text + images alone (those images become inline via CSS).
    for tag in soup.find_all(["p", "div"]):
        if tag.find("img") and not tag.get_text(strip=True):
            tag.name = "figure"
            if _is_ornament_figure(tag):
                existing_cls = list(tag.get("class", []))
                if "ornament" not in existing_cls:
                    existing_cls.append("ornament")
                tag["class"] = existing_cls

    # Tag real figure/table captions and notes with semantic classes (.fig-caption / .fig-note)
    # so prose paragraphs or headings preceding an image aren't mistaken for captions.
    for p_tag in soup.find_all("p"):
        if _is_caption_para(p_tag):
            nxt = p_tag.find_next_sibling()
            prv = p_tag.find_previous_sibling()
            if (nxt and nxt.name in ("figure", "table", "div")) or (prv and prv.name in ("figure", "table", "div")):
                cls_list = list(p_tag.get("class", []))
                if "fig-caption" not in cls_list:
                    cls_list.append("fig-caption")
                p_tag["class"] = cls_list
        elif _is_note_para(p_tag):
            prv = p_tag.find_previous_sibling()
            if prv and prv.name in ("figure", "table", "div"):
                cls_list = list(p_tag.get("class", []))
                if "fig-note" not in cls_list:
                    cls_list.append("fig-note")
                p_tag["class"] = cls_list

    # Mark wrapper <div>s that group a caption + figure/table + note as .fig-block
    # so Chromium keeps the caption and table/figure on the same page.
    for div_tag in soup.find_all("div"):
        if div_tag.find("p", class_="fig-caption") and div_tag.find(["figure", "table"]):
            cls_list = list(div_tag.get("class", []))
            if "fig-block" not in cls_list:
                cls_list.append("fig-block")
            div_tag["class"] = cls_list

        # Re-apply layout-preserving inline styles from EPUB CSS onto non-heading elements
    if style_map:
        for tag in soup.find_all(["p", "div", "td", "th", "li", "span"]):
            classes = tag.get("class", [])
            if "fig-caption" in classes or "fig-note" in classes:
                continue
            styles = [style_map[c] for c in classes if c in style_map]
            if styles:
                tag["style"] = " ".join(styles)

    # Suppress drop-cap on non-prose paragraphs (epigraphs, copyright, TOC, centered/indented)
    for h1_tag in soup.find_all("h1"):
        nxt = h1_tag.find_next_sibling()
        while nxt and nxt.name == "figure" and "ornament" in nxt.get("class", []):
            nxt = nxt.find_next_sibling()
        if nxt and nxt.name == "p":
            p_cls = " ".join(nxt.get("class", []))
            p_style = nxt.get("style", "")
            import re as _re
            if (
                _re.search(r'blockquote|quote|epigraph|poem|verse|copy|toc|dedi|author|publisher|center', p_cls, _re.IGNORECASE)
                or "margin-left:" in p_style
                or "text-align: center" in p_style
                or "text-align: right" in p_style
            ):
                cls_list = list(nxt.get("class", []))
                if "no-dropcap" not in cls_list:
                    cls_list.append("no-dropcap")
                nxt["class"] = cls_list

    # Apply CV-computed widths as inline styles to block figures only (after all stripping),
    # skipping ornaments and inline text symbols (which are capped at 1em font height by CSS).
    if cv_sizes:
        for tag in soup.find_all("img"):
            parent = tag.parent
            if not parent or parent.name != "figure" or "ornament" in parent.get("class", []):
                continue
            src = tag.get("src", "")
            if src.startswith("file://"):
                img_path = Path(unquote(urlparse(src).path))
                w = cv_sizes.get(img_path)
                if w:
                    tag["style"] = f"width: {w}; height: auto;"

    body = soup.find("body")
    raw_html = body.decode_contents() if body else str(soup)
    cls = "chapter chapter-start" if new_chapter else "chapter"
    return f'<div class="{cls}">\n{raw_html}\n</div>'


def _clean_title(title: str) -> str:
    """Strip trailing parenthesized codes (ISBNs, etc.) from EPUB title strings."""
    import re
    return re.sub(r'\s*\([0-9X\-]{8,}\)\s*$', '', title).strip()


def render_pdf(html_path: Path, pdf_path: Path, title: str = "") -> None:
    from playwright.sync_api import sync_playwright

    display_title = _clean_title(title)
    _style = f"font-family:Georgia,serif;color:#aaa;width:100%;padding:0 {MARGIN_LR};"
    header = (
        f'<div style="{_style}font-size:8pt;font-style:italic;text-align:center;">'
        f'{display_title}</div>'
    )
    footer = (
        f'<div style="{_style}font-size:9pt;text-align:center;">'
        '<span class="pageNumber"></span></div>'
    )

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(html_path.as_uri(), wait_until="networkidle")
        page.pdf(
            path=str(pdf_path),
            width=PAGE_WIDTH,
            height=PAGE_HEIGHT,
            print_background=True,
            display_header_footer=True,
            header_template=header,
            footer_template=footer,
            margin={"top": MARGIN_TOP, "right": MARGIN_LR, "bottom": MARGIN_BOT, "left": MARGIN_LR},
        )
        browser.close()


def get_spine_item_image(html_path: Path) -> Path | None:
    """If this spine item has exactly one image and no body text, return the image path.

    Handles both standard <img src="..."> and Calibre's SVG pattern:
    <svg><image xlink:href="..."/></svg>.
    """
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(html_path.read_text(encoding="utf-8", errors="replace"), "lxml")
    except Exception:
        return None
    body = soup.find("body") or soup
    if body.get_text(strip=True):
        return None

    import re as _re
    _hidden_cls_re = _re.compile(
        r'(?:squeeze-amzn|textbox-mobi-show|amzn-show|mobi-only|kf8-only)',
        _re.IGNORECASE,
    )
    all_imgs = [img for img in body.find_all("img") if img.get("src")]
    non_mobi_imgs = [
        img for img in all_imgs
        if not any(_hidden_cls_re.search(c) for c in img.get("class", []))
    ]
    # Only filter out .squeeze-amzn if at least one non-mobi image is present on the page
    active_imgs = non_mobi_imgs if non_mobi_imgs else all_imgs
    srcs = [img.get("src", "") for img in active_imgs]
    # SVG <image> used by Calibre; lxml HTML parser keeps "xlink:href" as a literal attr name
    for svg_img in body.find_all("image"):
        href = svg_img.get("xlink:href") or svg_img.get("href") or ""
        if href:
            srcs.append(href)

    srcs = list(dict.fromkeys(srcs))
    if len(srcs) != 1:
        return None
    try:
        return (html_path.parent / unquote(srcs[0])).resolve()
    except Exception:
        return None


def segment_spine(spine: list[Path]) -> list[tuple[str, list]]:
    """Split spine into ('fullbleed', [image_path, ...]) or ('content', [html_path, ...]) segments.

    Consecutive image-only items are grouped together; consecutive text items likewise.
    This allows full-bleed rendering of cover/title pages and section-break images anywhere
    in the spine, not just at the front.
    """
    classified: list[tuple[str, object]] = []
    for p in spine:
        img = get_spine_item_image(p)
        if img is not None and img.exists():
            classified.append(("fullbleed", img))
        else:
            classified.append(("content", p))

    segments: list[tuple[str, list]] = []
    for kind, item in classified:
        if segments and segments[-1][0] == kind:
            segments[-1][1].append(item)
        else:
            segments.append((kind, [item]))
    return segments


def render_fullbleed_pdf(image: Path, pdf_path: Path) -> None:
    """Render a single image as a full-bleed, margin-free, header-free PDF page."""
    from playwright.sync_api import sync_playwright

    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<style>*{margin:0;padding:0;box-sizing:border-box}"
        "html,body{width:100%;height:100%;overflow:hidden}"
        "img{width:100%;height:100%;object-fit:cover;display:block}"
        "</style></head><body>"
        f"<img src='{image.as_uri()}'>"
        "</body></html>"
    )
    tmp_html = pdf_path.parent / f"_{pdf_path.stem}.html"
    tmp_html.write_text(html, encoding="utf-8")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(tmp_html.as_uri(), wait_until="networkidle")
        page.pdf(
            path=str(pdf_path),
            width=PAGE_WIDTH,
            height=PAGE_HEIGHT,
            print_background=True,
            display_header_footer=False,
            margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
        )
        browser.close()


def merge_pdfs(pdf_paths: list[Path], output: Path) -> None:
    from pypdf import PdfWriter, PdfReader
    writer = PdfWriter()
    for p in pdf_paths:
        reader = PdfReader(str(p))
        for page in reader.pages:
            writer.add_page(page)
    with open(output, "wb") as f:
        writer.write(f)


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert EPUB to PDF for tablet reading.")
    ap.add_argument("epub",   type=Path, help="Input .epub file")
    ap.add_argument("output", type=Path, nargs="?", help="Output .pdf (default: same stem as input)")
    ap.add_argument("--device", default=DEFAULT_DEVICE,
                    choices=list(DEVICE_PRESETS),
                    help=f"Target device preset (default: {DEFAULT_DEVICE})")
    ap.add_argument("--no-cv", action="store_false", dest="use_cv",
                    help="Disable OCR-based image sizing (faster, uses fixed max-height fallback)")
    ap.add_argument("--no-sr", action="store_false", dest="use_sr",
                    help="Disable super-resolution upscaling of formula images")
    args = ap.parse_args()

    # Apply device preset — update module globals so all functions see the right values
    preset = DEVICE_PRESETS[args.device]
    g = globals()
    g["PAGE_WIDTH"]       = f"{preset['page_w']}in"
    g["PAGE_HEIGHT"]      = f"{preset['page_h']}in"
    g["MARGIN_LR"]        = f"{preset['margin_lr']}in"
    g["MARGIN_TOP"]       = preset["margin_top"]
    g["MARGIN_BOT"]       = preset["margin_bot"]
    g["CONTENT_WIDTH_IN"] = preset["page_w"] - 2 * preset["margin_lr"]
    g["PAGE_CSS"]         = PAGE_CSS.replace("__PAGE_SIZE__",
                                f"{g['PAGE_WIDTH']} {g['PAGE_HEIGHT']}")
    print(f"Device      : {args.device}  ({g['PAGE_WIDTH']} × {g['PAGE_HEIGHT']})")

    use_cv, use_sr = check_deps(args.use_cv, args.use_sr)

    epub_path: Path = args.epub.resolve()
    if not epub_path.exists():
        die(f"File not found: {epub_path}")
    if epub_path.suffix.lower() != ".epub":
        die(f"Expected an .epub file, got: {epub_path.name}")

    pdf_path: Path = (args.output or epub_path.with_suffix(".pdf")).resolve()

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)

        print(f"Extracting  {epub_path.name} …")
        extract_epub(epub_path, tmp)

        print("Parsing OPF …")
        opf_path = find_opf(tmp)
        meta, spine, css_paths = parse_opf(opf_path)

        if not spine:
            die("No readable chapters found in EPUB spine.")

        print(f"  Title   : {meta.get('title', '(unknown)')}")
        if meta.get("creator"):
            print(f"  Author  : {meta['creator']}")
        print(f"  Chapters: {len(spine)}")

        segments = segment_spine(spine)
        n_fullbleed = sum(len(items) for kind, items in segments if kind == "fullbleed")
        content_items = [p for kind, items in segments if kind == "content" for p in items]
        if n_fullbleed:
            print(f"  Full-bleed pages: {n_fullbleed}")

        cv_sizes: dict[Path, str | None] | None = None
        if use_cv or use_sr:
            image_paths = collect_image_paths(content_items)
            print(f"Found {len(image_paths)} unique images")

            formula_originals: dict[Path, tuple[int, int]] = {}
            if use_sr and image_paths:
                print("Super-resolving formula images …")
                formula_originals = upscale_formulas(image_paths)
                print(f"  Upscaled {len(formula_originals)}/{len(image_paths)} formula images {SR_SCALE}×")

            if use_cv and image_paths:
                print("OCR-sizing images …")
                cv_sizes = run_ocr(image_paths, formula_originals or None)
                sized = sum(1 for v in cv_sizes.values() if v)
                print(f"  Sized {sized}/{len(image_paths)} via OCR ({len(image_paths)-sized} fallback)")

        heading_map = build_heading_class_map(css_paths)
        if heading_map:
            print(f"  Heading classes: {', '.join(sorted(heading_map))}")
        style_map = build_paragraph_style_map(css_paths)

        title = meta.get("title", epub_path.stem)
        lang  = meta.get("language", "en")

        print("Rendering PDF via Chromium …")
        seg_pdfs: list[Path] = []
        for seg_idx, (kind, items) in enumerate(segments):
            fp = tmp / f"_seg{seg_idx}.pdf"
            if kind == "fullbleed":
                for img_idx, img in enumerate(items):
                    img_fp = tmp / f"_seg{seg_idx}_{img_idx}.pdf"
                    print(f"  Full-bleed: {img.name}")
                    render_fullbleed_pdf(img, img_fp)
                    seg_pdfs.append(img_fp)
            else:
                print(f"Building HTML for content segment {seg_idx} …")
                chapters = [
                    chapter_body(p, cv_sizes=cv_sizes,
                                 new_chapter=has_chapter_heading(p, heading_map),
                                 heading_map=heading_map,
                                 style_map=style_map)
                    for p in items
                ]
                html = HTML_TEMPLATE.format(lang=lang, title=title, css=PAGE_CSS,
                                            body="\n".join(chapters))
                html_file = tmp / f"_seg{seg_idx}.html"
                html_file.write_text(html, encoding="utf-8")
                render_pdf(html_file, fp, title=title)
                seg_pdfs.append(fp)

        if len(seg_pdfs) == 1:
            import shutil
            shutil.copy2(str(seg_pdfs[0]), str(pdf_path))
        else:
            print("  Merging segments …")
            merge_pdfs(seg_pdfs, pdf_path)

    print(f"\nDone → {pdf_path}")


if __name__ == "__main__":
    main()
