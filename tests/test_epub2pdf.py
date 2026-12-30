"""Unit tests for epub2pdf.py — pure functions that don't require Playwright or real EPUBs."""
import pytest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import epub2pdf


# ---------------------------------------------------------------------------
# _clean_title
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("My Book (9781234567890)", "My Book"),
    ("Normal Title", "Normal Title"),
    ("Title (978-0-00-000000-0)", "Title"),
    ("My Book (2024)", "My Book (2024)"),          # short code, kept
    ("Title (ABCD-1234)", "Title (ABCD-1234)"),    # not ISBN-like, kept
    ("  Spaces  (9780000000000)  ", "Spaces"),
])
def test_clean_title(raw, expected):
    assert epub2pdf._clean_title(raw) == expected


# ---------------------------------------------------------------------------
# get_spine_item_image
# ---------------------------------------------------------------------------

def _write_html(path: Path, body: str, head: str = "") -> None:
    path.write_text(
        f"<html><head>{head}</head><body>{body}</body></html>",
        encoding="utf-8",
    )


def test_get_spine_item_image_standard_img(tmp_path):
    img = tmp_path / "cover.jpg"
    img.write_bytes(b"x")
    html = tmp_path / "cover.xhtml"
    _write_html(html, '<img src="cover.jpg"/>')
    assert epub2pdf.get_spine_item_image(html) == img.resolve()


def test_get_spine_item_image_img_in_div(tmp_path):
    """Image wrapped in a div should still be detected."""
    img = tmp_path / "cover.jpg"
    img.write_bytes(b"x")
    html = tmp_path / "cover.xhtml"
    _write_html(html, '<div id="cover"><img src="cover.jpg"/></div>')
    assert epub2pdf.get_spine_item_image(html) == img.resolve()


def test_get_spine_item_image_svg_calibre(tmp_path):
    """Calibre's SVG cover pattern: <svg><image xlink:href="..."/></svg>."""
    img = tmp_path / "cover.jpeg"
    img.write_bytes(b"x")
    html = tmp_path / "titlepage.xhtml"
    _write_html(
        html,
        '<div><svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<image width="398" height="600" xlink:href="cover.jpeg"/>'
        "</svg></div>",
    )
    assert epub2pdf.get_spine_item_image(html) == img.resolve()


def test_get_spine_item_image_with_body_text(tmp_path):
    """Page with real text content → not a fullbleed candidate."""
    img = tmp_path / "img.jpg"
    img.write_bytes(b"x")
    html = tmp_path / "ch.xhtml"
    _write_html(html, '<p>Some text</p><img src="img.jpg"/>')
    assert epub2pdf.get_spine_item_image(html) is None


def test_get_spine_item_image_title_tag_ignored(tmp_path):
    """<title> text in <head> must not be mistaken for body text."""
    img = tmp_path / "cover.jpg"
    img.write_bytes(b"x")
    html = tmp_path / "cover.xhtml"
    _write_html(html, '<img src="cover.jpg"/>', head="<title>Cover</title>")
    assert epub2pdf.get_spine_item_image(html) == img.resolve()


def test_get_spine_item_image_multiple_imgs(tmp_path):
    """Two images → not a fullbleed page."""
    for name in ("a.jpg", "b.jpg"):
        (tmp_path / name).write_bytes(b"x")
    html = tmp_path / "ch.xhtml"
    _write_html(html, '<img src="a.jpg"/><img src="b.jpg"/>')
    assert epub2pdf.get_spine_item_image(html) is None


def test_get_spine_item_image_no_images(tmp_path):
    html = tmp_path / "ch.xhtml"
    _write_html(html, "<p>Text only</p>")
    assert epub2pdf.get_spine_item_image(html) is None


def test_get_spine_item_image_returns_path_even_if_missing(tmp_path):
    """Returns the resolved path even if the image file doesn't exist yet;
    segment_spine is responsible for the .exists() check."""
    html = tmp_path / "cover.xhtml"
    _write_html(html, '<img src="missing.jpg"/>')
    result = epub2pdf.get_spine_item_image(html)
    assert result is not None
    assert result.name == "missing.jpg"


# ---------------------------------------------------------------------------
# segment_spine
# ---------------------------------------------------------------------------

def _content_html(path: Path) -> Path:
    path.write_text("<html><body><p>Text</p></body></html>", encoding="utf-8")
    return path


def _image_html(path: Path, img_path: Path) -> Path:
    path.write_text(
        f'<html><body><img src="{img_path.name}"/></body></html>',
        encoding="utf-8",
    )
    return path


def test_segment_spine_all_content(tmp_path):
    ch1 = _content_html(tmp_path / "ch1.xhtml")
    ch2 = _content_html(tmp_path / "ch2.xhtml")
    segs = epub2pdf.segment_spine([ch1, ch2])
    assert segs == [("content", [ch1, ch2])]


def test_segment_spine_leading_fullbleed(tmp_path):
    img = tmp_path / "cover.jpg"; img.write_bytes(b"x")
    cover = _image_html(tmp_path / "cover.xhtml", img)
    ch = _content_html(tmp_path / "ch.xhtml")
    segs = epub2pdf.segment_spine([cover, ch])
    assert len(segs) == 2
    assert segs[0] == ("fullbleed", [img.resolve()])
    assert segs[1] == ("content", [ch])


def test_segment_spine_multiple_leading_fullbleed(tmp_path):
    img1 = tmp_path / "cover.jpg"; img1.write_bytes(b"x")
    img2 = tmp_path / "title.jpg"; img2.write_bytes(b"x")
    cover = _image_html(tmp_path / "cover.xhtml", img1)
    title = _image_html(tmp_path / "title.xhtml", img2)
    ch = _content_html(tmp_path / "ch.xhtml")
    segs = epub2pdf.segment_spine([cover, title, ch])
    assert segs[0] == ("fullbleed", [img1.resolve(), img2.resolve()])
    assert segs[1] == ("content", [ch])


def test_segment_spine_mid_book_fullbleed(tmp_path):
    """Image-only page in the middle splits into three segments."""
    img = tmp_path / "map.jpg"; img.write_bytes(b"x")
    ch1 = _content_html(tmp_path / "ch1.xhtml")
    map_page = _image_html(tmp_path / "map.xhtml", img)
    ch2 = _content_html(tmp_path / "ch2.xhtml")
    segs = epub2pdf.segment_spine([ch1, map_page, ch2])
    assert len(segs) == 3
    assert segs[0] == ("content", [ch1])
    assert segs[1] == ("fullbleed", [img.resolve()])
    assert segs[2] == ("content", [ch2])


def test_segment_spine_all_fullbleed(tmp_path):
    img1 = tmp_path / "a.jpg"; img1.write_bytes(b"x")
    img2 = tmp_path / "b.jpg"; img2.write_bytes(b"x")
    p1 = _image_html(tmp_path / "p1.xhtml", img1)
    p2 = _image_html(tmp_path / "p2.xhtml", img2)
    segs = epub2pdf.segment_spine([p1, p2])
    assert segs == [("fullbleed", [img1.resolve(), img2.resolve()])]


def test_segment_spine_image_not_on_disk(tmp_path):
    """If image file doesn't exist, the page is treated as content (safe fallback)."""
    html = tmp_path / "cover.xhtml"
    _write_html(html, '<img src="missing.jpg"/>')
    segs = epub2pdf.segment_spine([html])
    assert segs == [("content", [html])]


# ---------------------------------------------------------------------------
# extract_epub, find_opf, parse_opf
# ---------------------------------------------------------------------------

def test_extract_epub_and_find_opf(tmp_path):
    import zipfile

    epub_file = tmp_path / "sample.epub"
    container_xml = """<?xml version="1.0"?>
    <container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
      <rootfiles>
        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
      </rootfiles>
    </container>"""
    with zipfile.ZipFile(epub_file, "w") as zf:
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", "<package/>")

    dest = tmp_path / "extracted"
    dest.mkdir()
    epub2pdf.extract_epub(epub_file, dest)

    opf = epub2pdf.find_opf(dest)
    assert opf == dest / "OEBPS" / "content.opf"
    assert opf.exists()


def test_parse_opf_metadata_spine_and_css(tmp_path):
    oebps = tmp_path / "OEBPS"
    oebps.mkdir()
    ch1 = oebps / "ch1.xhtml"
    ch2 = oebps / "ch%202.xhtml"  # actual filename on disk is unquoted: "ch 2.xhtml"
    ch2_disk = oebps / "ch 2.xhtml"
    style = oebps / "styles.css"

    ch1.write_text("<html/>", encoding="utf-8")
    ch2_disk.write_text("<html/>", encoding="utf-8")
    style.write_text("body {}", encoding="utf-8")

    opf_xml = """<?xml version="1.0" encoding="utf-8"?>
    <package xmlns="http://www.idpf.org/2007/opf" version="2.0">
      <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
        <dc:title>  The Great Book  </dc:title>
        <dc:creator>Jane Doe</dc:creator>
        <dc:language>en-US</dc:language>
      </metadata>
      <manifest>
        <item id="css1" href="styles.css" media-type="text/css"/>
        <item id="css_missing" href="missing.css" media-type="text/css"/>
        <item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
        <item id="c2" href="ch%202.xhtml" media-type="text/html"/>
        <item id="c_missing" href="missing.xhtml" media-type="application/xhtml+xml"/>
      </manifest>
      <spine>
        <itemref idref="c2"/>
        <itemref idref="c1"/>
        <itemref idref="c_missing"/>
        <itemref idref="unknown_id"/>
      </spine>
    </package>"""
    opf_path = oebps / "content.opf"
    opf_path.write_text(opf_xml, encoding="utf-8")

    meta, spine, css_paths = epub2pdf.parse_opf(opf_path)
    assert meta == {
        "title": "The Great Book",
        "creator": "Jane Doe",
        "language": "en-US",
    }
    # Spine preserves itemref order and filters out missing/unknown items
    assert spine == [ch2_disk, ch1]
    assert css_paths == [style]


# ---------------------------------------------------------------------------
# build_heading_class_map
# ---------------------------------------------------------------------------

def test_build_heading_class_map(tmp_path):
    css1 = tmp_path / "a.css"
    css1.write_text("""
        .chapter-title { font-size: 1.5em; font-weight: bold; }
        .section_head { font-size: 1.15em; }
        .sub-heading-2 { font-size: 1.05em; } /* too small (< 1.1em) */
        .dropcap { font-size: 3.0em; }        /* large, but not a semantic heading name */
        .big-text { font-size: 2.0em; }       /* not a heading name */
        .heading_1 { font-size: 1.3em; }
    """, encoding="utf-8")

    css2 = tmp_path / "b.css"
    css2.write_text("""
        /* Override section_head with a larger size in second stylesheet */
        .section_head { font-size: 1.4em; }
        .part-title { font-size: 1.2em; }
    """, encoding="utf-8")

    result = epub2pdf.build_heading_class_map([css1, css2, tmp_path / "nonexistent.css"])
    assert result == {
        "chapter-title": "h1",
        "heading_1": "h1",
        "section_head": "h1",  # took max(1.15, 1.4) -> 1.4 >= 1.3 -> h1
        "part-title": "h2",    # 1.2 >= 1.1 -> h2
    }
    assert "dropcap" not in result
    assert "big-text" not in result
    assert "sub-heading-2" not in result


# ---------------------------------------------------------------------------
# has_chapter_heading
# ---------------------------------------------------------------------------

def test_has_chapter_heading_direct_h1(tmp_path):
    html = tmp_path / "ch.xhtml"
    _write_html(html, '<div class="wrap"><h1>Chapter 1</h1><p>Hello</p></div>')
    assert epub2pdf.has_chapter_heading(html) is True


def test_has_chapter_heading_after_chapter_num_p(tmp_path):
    """A short <p> (e.g. chapter label) before <h1> within first 3 elements still counts."""
    html = tmp_path / "ch.xhtml"
    _write_html(html, "<p>CHAPTER ONE</p><h1>The Beginning</h1><p>Body</p>")
    assert epub2pdf.has_chapter_heading(html) is True


def test_has_chapter_heading_too_deep_h1(tmp_path):
    """An <h1> appearing after 3+ non-empty paragraphs is not an opening chapter heading."""
    html = tmp_path / "ch.xhtml"
    _write_html(html, "<p>One</p><p>Two</p><p>Three</p><h1>Late Heading</h1>")
    assert epub2pdf.has_chapter_heading(html) is False


def test_has_chapter_heading_via_heading_map(tmp_path):
    html = tmp_path / "ch.xhtml"
    _write_html(html, '<p class="calibre-title">Chapter 1</p><p>Body text.</p>')
    assert epub2pdf.has_chapter_heading(html, heading_map={"calibre-title": "h1"}) is True
    assert epub2pdf.has_chapter_heading(html, heading_map={"calibre-title": "h2"}) is False
    assert epub2pdf.has_chapter_heading(html, heading_map=None) is False


def test_has_chapter_heading_skips_empty_elements(tmp_path):
    html = tmp_path / "ch.xhtml"
    _write_html(html, "<p>   </p><h1>   </h1><p>Intro</p><h1>Real Title</h1>")
    assert epub2pdf.has_chapter_heading(html) is True


# ---------------------------------------------------------------------------
# chapter_body
# ---------------------------------------------------------------------------

def test_chapter_body_strips_styles_and_resolves_uris(tmp_path):
    img = tmp_path / "fig1.png"
    img.write_bytes(b"x")
    html = tmp_path / "ch1.xhtml"
    _write_html(
        html,
        '<style>body { color: red; }</style>'
        '<p style="font-size:99px" color="blue">Hello <img src="fig1.png" width="500" height="400"/></p>'
        '<table width="100%"><tr height="20"><td style="border:1px">Cell</td></tr></table>',
        head='<link rel="stylesheet" href="epub.css"/>',
    )

    out = epub2pdf.chapter_body(html, new_chapter=True)
    assert out.startswith('<div class="chapter chapter-start">')
    assert "<style" not in out
    assert "<link" not in out
    assert 'style="font-size:99px"' not in out
    assert 'color="blue"' not in out
    assert 'width=' not in out
    assert 'height=' not in out
    assert img.resolve().as_uri() in out


def test_chapter_body_remaps_headings_and_promotes_figures(tmp_path):
    img = tmp_path / "diagram.png"
    img.write_bytes(b"x")
    inline_img = tmp_path / "arrow.png"
    inline_img.write_bytes(b"x")
    html = tmp_path / "ch.xhtml"
    _write_html(
        html,
        '<p class="ch-head">Chapter Title</p>'
        '<p class="sec-head">Section Title</p>'
        '<p><img src="diagram.png"/></p>'
        '<p>Text with inline <img src="arrow.png"/> symbol.</p>',
    )

    cv_sizes = {img.resolve(): "3.250in"}
    heading_map = {"ch-head": "h1", "sec-head": "h2"}
    out = epub2pdf.chapter_body(html, cv_sizes=cv_sizes, new_chapter=False, heading_map=heading_map)

    assert out.startswith('<div class="chapter">')
    assert '<h1 class="ch-head">Chapter Title</h1>' in out
    assert '<h2 class="sec-head">Section Title</h2>' in out
    # Image-only <p> is promoted to <figure>
    assert "<figure><img" in out
    # CV width is applied as inline style
    assert 'style="width: 3.250in; height: auto;"' in out
    # Paragraph with mixed text + image stays a <p>
    assert "<p>Text with inline <img" in out


def test_chapter_body_xhtml_self_closing_em_does_not_leak(tmp_path):
    """Self-closing <em/> in XHTML must not turn following paragraphs italic."""
    from bs4 import BeautifulSoup

    html = tmp_path / "ch.xhtml"
    html.write_bytes(
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<html xmlns="http://www.w3.org/1999/xhtml"><body>'
        b'<p>Before <em/> after</p><p>Second paragraph</p>'
        b'</body></html>'
    )
    out = epub2pdf.chapter_body(html)
    soup = BeautifulSoup(out, "html.parser")
    ps = soup.find_all("p")
    assert len(ps) == 2
    assert ps[1].get_text() == "Second paragraph"


# ---------------------------------------------------------------------------
# collect_image_paths, is_formula_image, upscale_formulas, cv_image_width, run_ocr
# ---------------------------------------------------------------------------

def test_collect_image_paths_deduplicates_and_preserves_order(tmp_path):
    img1 = tmp_path / "img1.png"; img1.write_bytes(b"x")
    img2 = tmp_path / "img2.png"; img2.write_bytes(b"x")
    ch1 = tmp_path / "ch1.xhtml"
    ch2 = tmp_path / "ch2.xhtml"
    _write_html(
        ch1,
        '<img src="img1.png"/>'
        '<img src="https://example.com/remote.png"/>'
        '<img src="data:image/png;base64,AAA"/>'
        '<img src="missing.png"/>'
        '<img src="img2.png"/>',
    )
    _write_html(ch2, '<img src="img1.png"/><img src="img2.png"/>')

    paths = epub2pdf.collect_image_paths([ch1, ch2])
    assert paths == [img1.resolve(), img2.resolve()]


def test_is_formula_image():
    from PIL import Image

    # Small grayscale image -> True
    formula = Image.new("RGB", (120, 40), color=(255, 255, 255))
    for x in range(10, 50):
        formula.putpixel((x, 20), (10, 10, 10))
    assert epub2pdf.is_formula_image(formula) is True

    # Too tall (> SR_MAX_HEIGHT_PX = 250) -> False
    tall = Image.new("RGB", (120, 300), color=(255, 255, 255))
    assert epub2pdf.is_formula_image(tall) is False

    # Colorful small image -> high saturation std -> False
    colorful = Image.new("RGB", (100, 50), color=(255, 255, 255))
    for x in range(50):
        for y in range(50):
            colorful.putpixel((x, y), (255, 0, 0))
    assert epub2pdf.is_formula_image(colorful) is False

    # Dark grayscale image (< 55% white background) -> False
    dark_gray = Image.new("RGB", (100, 40), color=(60, 60, 60))
    assert epub2pdf.is_formula_image(dark_gray) is False

    # Tightly-cropped inline symbol (~68% white background, like 20x17 M_a) -> True
    tight_sym = Image.new("RGB", (20, 17), color=(255, 255, 255))
    for x in range(4, 15):
        for y in range(4, 13):
            tight_sym.putpixel((x, y), (30, 30, 30))
    assert epub2pdf.is_formula_image(tight_sym) is True


def test_upscale_formulas(tmp_path):
    from PIL import Image

    f_path = tmp_path / "eq.png"
    Image.new("RGB", (60, 30), color=(240, 240, 240)).save(f_path)

    photo_path = tmp_path / "photo.png"
    Image.new("RGB", (200, 400), color=(100, 150, 200)).save(photo_path)

    originals = epub2pdf.upscale_formulas([f_path, photo_path])
    assert originals == {f_path: (60, 30)}

    upscaled = Image.open(f_path)
    assert upscaled.size == (60 * epub2pdf.SR_SCALE, 30 * epub2pdf.SR_SCALE)
    assert Image.open(photo_path).size == (200, 400)


def test_cv_image_width_with_mocked_ocr(tmp_path, monkeypatch):
    from PIL import Image
    import pytesseract

    img_path = tmp_path / "chart.png"
    Image.new("RGB", (600, 300), color=(255, 255, 255)).save(img_path)

    # Case 1: OCR detects text labels with median height 20px
    def fake_ocr_with_text(img, output_type=None):
        return {
            "height": [15, 20, 25, 100, 3],
            "conf":   [90, 85, 80,  40, 95],  # conf=40 and h=3 filtered out -> [15, 20, 25], median=20
            "text":   ["a", "b", "c", "noise", "tiny"],
        }

    monkeypatch.setattr(pytesseract, "image_to_data", fake_ocr_with_text)
    w_str = epub2pdf.cv_image_width(img_path)
    # target_w = (600 / 20) * (8.0 / 72) = 30 * 0.1111 = 3.333in (within clamp limits)
    assert w_str == "3.333in"

    # Case 2: No text detected -> falls back to 150 DPI native sizing capped at 2.5in height
    def fake_ocr_empty(img, output_type=None):
        return {"height": [], "conf": [], "text": []}

    monkeypatch.setattr(pytesseract, "image_to_data", fake_ocr_empty)
    w_str_fallback = epub2pdf.cv_image_width(img_path)
    # 600/150 = 4.0in wide, 300/150 = 2.0in tall (<= 2.5in) -> 4.000in
    assert w_str_fallback == "4.000in"


def test_run_ocr_uses_formula_dpi_for_formulas(tmp_path, monkeypatch):
    f_path = tmp_path / "formula.png"
    f_path.write_bytes(b"x")
    chart_path = tmp_path / "chart.png"
    chart_path.write_bytes(b"x")

    monkeypatch.setattr(epub2pdf, "cv_image_width", lambda p: "2.500in")

    sizes = epub2pdf.run_ocr([f_path, chart_path], formula_originals={f_path: (200, 50)})
    # Formula: orig_w=200, orig_h=50 at 200 DPI -> w=1.0in, h=0.25in (within [0.15, 0.8])
    assert sizes[f_path] == "1.000in"
    assert sizes[chart_path] == "2.500in"


def test_merge_pdfs(tmp_path):
    from pypdf import PdfWriter, PdfReader

    def _make_blank_pdf(path: Path, num_pages: int) -> Path:
        w = PdfWriter()
        for _ in range(num_pages):
            w.add_blank_page(width=200, height=300)
        with open(path, "wb") as f:
            w.write(f)
        return path

    p1 = _make_blank_pdf(tmp_path / "p1.pdf", 2)
    p2 = _make_blank_pdf(tmp_path / "p2.pdf", 3)
    out = tmp_path / "merged.pdf"

    epub2pdf.merge_pdfs([p1, p2], out)
    reader = PdfReader(str(out))
    assert len(reader.pages) == 5


# ---------------------------------------------------------------------------
# cv_image_width clamping & error fallback, check_deps, end-to-end main()
# ---------------------------------------------------------------------------

def test_cv_image_width_clamps_tall_and_wide_images(tmp_path, monkeypatch):
    from PIL import Image
    import pytesseract

    # Very tall image (200x1000) with no text -> capped at 2.5in height (width = 2.5 * 200/1000 = 0.5in)
    tall_path = tmp_path / "tall.png"
    Image.new("RGB", (200, 1000), color=(255, 255, 255)).save(tall_path)
    monkeypatch.setattr(pytesseract, "image_to_data", lambda img, output_type=None: {"height": [], "conf": [], "text": []})
    assert epub2pdf.cv_image_width(tall_path) == "0.500in"

    # OCR detects tiny text (6px) on a square image (600x600) -> wants huge width, clamped so h_in <= 3.0in (w=3.0in)
    sq_path = tmp_path / "square.png"
    Image.new("RGB", (600, 600), color=(255, 255, 255)).save(sq_path)
    monkeypatch.setattr(
        pytesseract,
        "image_to_data",
        lambda img, output_type=None: {"height": [6], "conf": [95], "text": ["label"]},
    )
    assert epub2pdf.cv_image_width(sq_path) == "3.000in"

    # Unreadable/corrupt file -> returns None gracefully
    bad_path = tmp_path / "corrupt.png"
    bad_path.write_bytes(b"not an image")
    assert epub2pdf.cv_image_width(bad_path) is None


def test_check_deps():
    cv_ok, sr_ok = epub2pdf.check_deps(use_cv=False, use_sr=False)
    assert cv_ok is False
    assert sr_ok is False


def test_main_end_to_end_mocked_playwright(tmp_path, monkeypatch):
    """End-to-end pipeline test (EPUB -> extract -> OPF -> segment -> HTML -> merge)
    with render_fullbleed_pdf and render_pdf stubbed to produce valid blank PDFs."""
    import zipfile
    from pypdf import PdfWriter, PdfReader

    epub_file = tmp_path / "book.epub"
    out_pdf = tmp_path / "book.pdf"

    container_xml = """<?xml version="1.0"?>
    <container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
      <rootfiles>
        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
      </rootfiles>
    </container>"""

    opf_xml = """<?xml version="1.0" encoding="utf-8"?>
    <package xmlns="http://www.idpf.org/2007/opf" version="2.0">
      <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
        <dc:title>Test Book (9781234567890)</dc:title>
        <dc:creator>Test Author</dc:creator>
        <dc:language>en</dc:language>
      </metadata>
      <manifest>
        <item id="cov" href="cover.xhtml" media-type="application/xhtml+xml"/>
        <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
        <item id="css" href="style.css" media-type="text/css"/>
      </manifest>
      <spine>
        <itemref idref="cov"/>
        <itemref idref="ch1"/>
      </spine>
    </package>"""

    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (100, 150), color=(200, 100, 50)).save(buf, format="JPEG")

    with zipfile.ZipFile(epub_file, "w") as zf:
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", opf_xml)
        zf.writestr("OEBPS/cover.jpg", buf.getvalue())
        zf.writestr("OEBPS/cover.xhtml", '<html><body><img src="cover.jpg"/></body></html>')
        zf.writestr("OEBPS/style.css", ".chapter-head { font-size: 1.5em; }")
        zf.writestr(
            "OEBPS/ch1.xhtml",
            '<html><body><p class="chapter-head">Chapter 1</p><p>Opening paragraph.</p></body></html>',
        )

    def _fake_pdf(dest: Path) -> None:
        w = PdfWriter()
        w.add_blank_page(width=200, height=300)
        with open(dest, "wb") as f:
            w.write(f)

    monkeypatch.setattr(epub2pdf, "render_fullbleed_pdf", lambda img, pdf_path: _fake_pdf(pdf_path))
    monkeypatch.setattr(epub2pdf, "render_pdf", lambda html_path, pdf_path, title="": _fake_pdf(pdf_path))
    monkeypatch.setattr(
        sys, "argv",
        ["epub2pdf.py", str(epub_file), str(out_pdf), "--device", "ipad", "--no-cv", "--no-sr"],
    )

    epub2pdf.main()

    assert out_pdf.exists()
    reader = PdfReader(str(out_pdf))
    # 1 fullbleed cover page + 1 content segment page = 2 pages
    assert len(reader.pages) == 2
    assert epub2pdf.PAGE_WIDTH == "6.14in"


# ---------------------------------------------------------------------------
# Regression tests for front-matter headings, ornaments, captions, and CSS layout
# ---------------------------------------------------------------------------

def test_build_heading_class_map_top_margin_and_subtitles(tmp_path):
    """Front-matter headings (.fm_title) with 1em font-size + large top margin become h1;
    subtitles (.subtitle) with >=1.1em font-size become h2 (never h1);
    non-heading classes (.toc_chap, .tab_title, .copy) are excluded."""
    css = tmp_path / "stylesheet.css"
    css.write_text("""
        .title { font-size: 1.62963em; margin: 5em 0 0; }
        .subtitle { font-size: 1.25926em; margin: 0.8em 0 1em; }
        .half_title { font-size: 1.25926em; margin: 6em 0 1em; }
        .fm_title { font-size: 1em; margin: 4em 0 1em; }
        .chap_num { font-size: 1em; margin: 5em 0 1em; }
        .chap_title { font-size: 1.62963em; margin: 0.2em 0 0.5em; }
        .sec { font-size: 1em; margin: 1.5em 0 1em; }
        .tab_title { font-size: 0.88889em; margin: 1em 0 0.5em; }
        .toc_chap { font-size: 0.88889em; margin: 1.2em 0 0; }
    """, encoding="utf-8")

    hmap = epub2pdf.build_heading_class_map([css])
    assert hmap["title"] == "h1"
    assert hmap["subtitle"] == "h2"
    assert hmap["half_title"] == "h1"
    assert hmap["fm_title"] == "h1"
    assert hmap["chap_title"] == "h1"
    assert hmap["chap_num"] == "h2"
    assert hmap["sec"] == "h2"
    assert "tab_title" not in hmap
    assert "toc_chap" not in hmap


def test_has_chapter_heading_front_matter_sections(tmp_path):
    """Copyright, dedication, half-title, and .fm_title spine items start a new page."""
    copy_html = tmp_path / "copy.xhtml"
    _write_html(copy_html, '<p class="copyt">Copyright © 2015</p><p class="copy">All Rights Reserved</p>')
    assert epub2pdf.has_chapter_heading(copy_html) is True

    dedi_html = tmp_path / "dedi.xhtml"
    _write_html(dedi_html, '<p class="dedication">To Ruth</p>')
    assert epub2pdf.has_chapter_heading(dedi_html) is True

    fm_html = tmp_path / "contents.xhtml"
    _write_html(fm_html, '<p class="fm_title"><b>CONTENTS</b></p><p class="toca">Introduction xi</p>')
    assert epub2pdf.has_chapter_heading(fm_html, heading_map={"fm_title": "h1"}) is True


def test_chapter_body_title_page_and_ornaments(tmp_path):
    """Title page with .title + .subtitle + decorative ornament image does not
    turn the subtitle into a figure caption or drop-cap, and marks the ornament."""
    from PIL import Image
    from bs4 import BeautifulSoup

    orn = tmp_path / "00005.jpeg"
    Image.new("RGB", (286, 12), color=(200, 200, 200)).save(orn)

    html = tmp_path / "part0001.html"
    _write_html(
        html,
        '<p class="title"><b>Mastering ’Metrics</b></p>'
        '<p class="subtitle"><b>The Path from Cause to Effect</b></p>'
        '<p class="image"><img src="00005.jpeg"/></p>'
        '<p class="author"><b>Joshua D. Angrist</b></p>',
    )

    hmap = {"title": "h1", "subtitle": "h2"}
    smap = {"author": "text-align: center; text-indent: 0; margin-top: 2.00em;"}
    cv_sizes = {orn.resolve(): "2.500in"}

    out = epub2pdf.chapter_body(html, cv_sizes=cv_sizes, new_chapter=True,
                                heading_map=hmap, style_map=smap)
    soup = BeautifulSoup(out, "html.parser")

    # Title is h1, subtitle is h2 (so h1 + p drop-cap never fires on subtitle)
    assert soup.find("h1").get_text() == "Mastering ’Metrics"
    assert soup.find("h2").get_text() == "The Path from Cause to Effect"

    # Ornament image wrapper is promoted to <figure class="... ornament"> and CV width is skipped
    fig = soup.find("figure")
    assert fig is not None
    assert "ornament" in fig.get("class", [])
    assert fig.find("img").get("style") is None


def test_chapter_body_captions_vs_prose_before_figure(tmp_path):
    """Only genuine figure/table captions get .fig-caption; normal prose before an
    equation or illustration image stays normal prose."""
    img1 = tmp_path / "eq.png"; img1.write_bytes(b"x")
    img2 = tmp_path / "chart.png"; img2.write_bytes(b"x")
    html = tmp_path / "ch1.xhtml"
    _write_html(
        html,
        '<p class="indent">Our first line of attack is a randomized trial:</p>'
        '<p class="image"><img src="eq.png"/></p>'
        '<p class="fig_cap">FIGURE 1.1 A standard normal distribution</p>'
        '<p class="image"><img src="chart.png"/></p>'
        '<p class="tsource">Notes: This figure shows the standard normal curve.</p>',
    )

    from bs4 import BeautifulSoup
    out = epub2pdf.chapter_body(html)
    soup = BeautifulSoup(out, "html.parser")
    ps = soup.find_all("p")

    # First <p> is prose before an image -> must NOT have .fig-caption
    assert "fig-caption" not in ps[0].get("class", [])
    # Second <p> is FIGURE 1.1 before an image -> gets .fig-caption
    assert "fig-caption" in ps[1].get("class", [])
    # Third <p> is Notes: after an image -> gets .fig-note
    assert "fig-note" in ps[2].get("class", [])


def test_build_paragraph_style_map_and_epigraph_preservation(tmp_path):
    """EPUB CSS layout properties (center, blockquote indentation, vertical spacing,
    TOC margins, no-dropcap on opening epigraph) are preserved."""
    css = tmp_path / "style.css"
    css.write_text("""
        .copy { font-size: 0.66667em; text-align: center; text-indent: 0; margin: 0.5em 0 0.1em; }
        .blockquote { font-size: 0.88889em; text-align: left; text-indent: 0; margin: 0.5em 0 0 2em; }
        .blockquote3a { font-size: 0.88889em; text-align: left; text-indent: 0; margin: 0.1em 0 1.5em 3em; }
        .toc_chap { font-size: 0.88889em; text-align: left; text-indent: 0; margin: 1.2em 0 0; }
        .toc { font-size: 0.88889em; text-align: left; text-indent: -2em; margin: 0.1em 0 0 3.1em; }
        .noindent { font-size: 0.88889em; text-align: justify; text-indent: 0; margin: 0.1em 0 0; }
        .indent { font-size: 0.88889em; text-align: justify; text-indent: 1em; margin: 0.1em 0 0; }
    """, encoding="utf-8")

    smap = epub2pdf.build_paragraph_style_map([css])
    assert "text-align: center" in smap["copy"]
    assert "text-indent: 0" in smap["copy"]
    assert "margin-left: 2.00em" in smap["blockquote"]
    assert "margin-bottom: 1.50em" in smap["blockquote3a"]
    assert "margin-top: 1.20em" in smap["toc_chap"]
    assert "text-indent: -2.00em" in smap["toc"]
    assert "margin-left: 3.10em" in smap["toc"]
    assert smap["noindent"] == "text-indent: 0;"
    # Generic .indent is skipped so default book typography applies
    assert "indent" not in smap

    # Verify chapter opening with ornament + blockquote gets .no-dropcap on blockquote
    orn = tmp_path / "orn.jpeg"; orn.write_bytes(b"x")
    html = tmp_path / "intro.xhtml"
    _write_html(
        html,
        '<p class="fm_title">INTRODUCTION</p>'
        '<p class="imagech"><img src="orn.jpeg"/></p>'
        '<p class="blockquote">BLIND MASTER PO: Close your eyes.</p>'
        '<p class="blockquote3a"><i>Kung Fu,</i> Pilot</p>'
        '<p class="noindent">Economists’ reputation for dismality is a bad rap.</p>',
    )
    out = epub2pdf.chapter_body(
        html,
        new_chapter=True,
        heading_map={"fm_title": "h1"},
        style_map=smap,
    )
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(out, "html.parser")
    bq = soup.find("p", class_="blockquote")
    assert "no-dropcap" in bq.get("class", [])
    assert "margin-left: 2.00em" in bq.get("style", "")


def test_measure_formula_glyph_px_and_dpi_calibration(tmp_path):
    """Connected-component glyph measurement picks main-line cap/digit height,
    ignores dots and wide horizontal bars, and calibrates book-wide DPI accurately
    even after 4x super-resolution upscaling."""
    from PIL import Image, ImageDraw

    # Create a synthetic low-DPI formula image (180x36) with:
    # - 4 main-line characters of height 11px (y=10..20)
    # - 2 subscript characters of height 6px (y=18..23)
    # - 1 tiny dot of height 2px (ignored: h < 5)
    # - 1 wide underbrace bar of width 40px, height 6px (ignored: w > 2.5*h)
    im = Image.new("L", (180, 36), color=255)
    draw = ImageDraw.Draw(im)
    for idx, x0 in enumerate([15, 35, 70, 95]):
        draw.rectangle([x0, 10, x0 + 6, 20], fill=20)   # 7x11px main-line chars
    for x0 in [25, 80]:
        draw.rectangle([x0, 18, x0 + 4, 23], fill=20)   # 5x6px subscripts
    draw.rectangle([115, 19, 116, 20], fill=20)         # 2x2px dot (ignored)
    draw.rectangle([125, 26, 165, 31], fill=20)         # 41x6px wide bar (ignored)

    glyph_px = epub2pdf.measure_formula_glyph_px(im)
    assert glyph_px is not None
    assert 10.5 <= glyph_px <= 11.5

    # Expected DPI for 11px cap height at FORMULA_TARGET_PT (8.5pt): 11 / (8.5/72) ≈ 93.18 DPI
    dpi = epub2pdf.estimate_formula_dpi([glyph_px])
    expected_dpi = glyph_px / (epub2pdf.FORMULA_TARGET_PT / 72.0)
    assert abs(dpi - expected_dpi) < 0.01

    # Save and run through upscale_formulas + run_ocr to verify end-to-end calibration
    f1 = tmp_path / "eq1.png"
    im.save(f1)
    originals = epub2pdf.upscale_formulas([f1])
    assert originals[f1] == (180, 36)

    sizes = epub2pdf.run_ocr([f1], formula_originals=originals)
    w_in = float(sizes[f1].removesuffix("in"))
    # At ~93.2 DPI, a 180px-wide formula renders at ~1.93in (much larger than the old 200 DPI -> 0.90in)
    assert 1.85 <= w_in <= 2.00


def test_prose_starting_with_table_number_is_not_caption(tmp_path):
    """A prose sentence like 'Table 1.2 summarizes this information.' preceding a table
    must not be styled as .fig-caption."""
    from bs4 import BeautifulSoup

    eq = tmp_path / "eq.png"; eq.write_bytes(b"x")
    html = tmp_path / "ch.xhtml"
    _write_html(
        html,
        '<p class="image"><img src="eq.png"/></p>'
        '<p class="noindent">Table 1.2 summarizes this information.</p>'
        '<div class="cap"><p class="tab_title">TABLE 1.2 Outcomes</p><table><tr><td>1</td></tr></table></div>',
    )
    out = epub2pdf.chapter_body(html)
    soup = BeautifulSoup(out, "html.parser")
    prose_p = soup.find("p", class_="noindent")
    assert "fig-caption" not in prose_p.get("class", [])
    cap_p = soup.find("p", class_="tab_title")
    assert "fig-caption" in cap_p.get("class", [])
    # Wrapper div containing caption + table gets .fig-block to prevent mid-caption page breaks
    cap_div = soup.find("div", class_="cap")
    assert "fig-block" in cap_div.get("class", [])


def test_cv_image_width_text_dense_table_image_not_crushed_to_3in(tmp_path, monkeypatch):
    """A rasterized table image (e.g. 512x506 with >= 10 detected OCR words of height 12px)
    scales to TARGET_TABLE_PT (9pt) and is allowed to exceed the 3.0in diagram height cap."""
    from PIL import Image
    import pytesseract

    tbl_path = tmp_path / "table1_1.png"
    Image.new("RGB", (512, 506), color=(255, 255, 255)).save(tbl_path)

    # Simulate 20 detected table words with median height 12px
    monkeypatch.setattr(
        pytesseract,
        "image_to_data",
        lambda img, output_type=None: {
            "height": [12] * 20,
            "conf":   [92] * 20,
            "text":   ["val"] * 20,
        },
    )
    w_str = epub2pdf.cv_image_width(tbl_path)
    assert w_str is not None
    w_in = float(w_str.removesuffix("in"))
    # (512 / 12) * (9.0 / 72) = 5.333in -> clamped to 0.95 * CONTENT_WIDTH_IN (5.187in on ipad-pro),
    # NOT crushed to 3.036in by the 3.0in diagram cap.
    assert w_in > 4.5


def test_inline_image_in_paragraph_not_scaled_by_cv_width(tmp_path):
    """Inline images embedded inside a text paragraph must not receive block CV width
    styles (which would override CSS max-height: 1.0em and blow them up beyond font height)."""
    from bs4 import BeautifulSoup

    sym = tmp_path / "m_a.jpeg"
    sym.write_bytes(b"x")
    html = tmp_path / "ch4.xhtml"
    _write_html(
        html,
        '<p class="noindent">where <img src="m_a.jpeg"/> is the death rate in month a</p>',
    )
    out = epub2pdf.chapter_body(html, cv_sizes={sym.resolve(): "0.500in"})
    soup = BeautifulSoup(out, "html.parser")
    img = soup.find("img")
    assert img.get("style") is None
    assert "max-height: 1.0em !important" in epub2pdf.PAGE_CSS


def test_build_paragraph_style_map_ignores_mobi_media_and_compound_selectors(tmp_path):
    """Hanging list styles (p.list0) must not have their margin-left clobbered by
    compound selectors (.center.list0) or @media amzn-mobi overrides, and negative
    text-indent never exceeds margin-left."""
    css = tmp_path / "prhStyle.css"
    css.write_text("""
        p.list0 {
            text-indent: -2.25em;
            margin-left: 2.25em;
        }
        p.list1 {
            text-indent: -3.25em;
            margin-left: 3.25em;
        }
        p.hanging {
            text-indent: -2em;
        }
        .center.list0 {
            margin-left: 0;
            text-indent: 0;
        }
        @media amzn-mobi {
            p.list0 { margin: auto; text-indent: -2em; }
            p.list1 { margin: auto; text-indent: -2em; }
        }
    """, encoding="utf-8")

    smap = epub2pdf.build_paragraph_style_map([css])
    assert "text-indent: -2.25em" in smap["list0"]
    assert "margin-left: 2.25em" in smap["list0"]
    assert "text-indent: -2.25em" in smap["list1"]
    assert "margin-left: 3.25em" in smap["list1"]
    # Even when EPUB CSS omits margin-left on a negative text-indent class (.hanging),
    # margin-left is automatically set >= abs(text-indent) to prevent left-edge clipping.
    assert "text-indent: -2.00em" in smap["hanging"]
    assert "margin-left: 2.00em" in smap["hanging"]


def test_duplicate_squeeze_amzn_images_removed(tmp_path):
    """Penguin Random House EPUBs include both <img class='squeeze-epub'> and
    <img class='squeeze-amzn'> for every figure and title page; only one copy must remain."""
    from bs4 import BeautifulSoup

    fig_img = tmp_path / "chart.jpg"
    fig_img.write_bytes(b"x")
    html = tmp_path / "ch3.xhtml"
    _write_html(
        html,
        '<div class="figure_medium">'
        '<div class="squeeze squeeze65">'
        '<img class="squeeze-epub" src="chart.jpg" style="width:100%;"/>'
        '<img class="squeeze-amzn" src="chart.jpg" width="359" height="355"/>'
        '</div>'
        '</div>',
    )

    # Also test that get_spine_item_image treats a title page with duplicate epub/amzn imgs as 1 image
    assert epub2pdf.get_spine_item_image(html) == fig_img.resolve()

    out = epub2pdf.chapter_body(html)
    soup = BeautifulSoup(out, "html.parser")
    imgs = soup.find_all("img")
    assert len(imgs) == 1
    assert "squeeze-amzn" not in imgs[0].get("class", [])

    # Safety check: if a MOBI-converted EPUB has ONLY a lone <img class="squeeze-amzn">
    # (no sibling image), it must NOT be deleted.
    lone_html = tmp_path / "lone.xhtml"
    _write_html(
        lone_html,
        '<div class="figure_medium"><div class="squeeze">'
        '<img class="squeeze-amzn" src="chart.jpg"/>'
        '</div></div>',
    )
    assert epub2pdf.get_spine_item_image(lone_html) == fig_img.resolve()
    lone_out = epub2pdf.chapter_body(lone_html)
    lone_soup = BeautifulSoup(lone_out, "html.parser")
    assert len(lone_soup.find_all("img")) == 1









