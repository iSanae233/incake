"""Write synthetic statements only. Coordinates are points from the top left;
y denotes the text baseline. No local fonts or existing PDFs are needed.
"""
import re
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import NameObject, NumberObject
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas


FONT_ASCII = "Helvetica"
# The GB Unicode CMap covers both scripts used in these fixtures. The CNS
# variant does not round-trip the Traditional Chinese AlipayHK heading.
FONT_CJK = "STSong-Light"
pdfmetrics.registerFont(UnicodeCIDFont(FONT_CJK))

# StandardEncoding has an unambiguous bullet (WinAnsi can emit code 127).
_BULLET_FONT = "FixtureHelvetica"
pdfmetrics.registerFont(pdfmetrics.Font(_BULLET_FONT, FONT_ASCII, "StandardEncoding"))


def _default_font(text):
    try:
        text.encode("cp1252")  # Helvetica / WinAnsi, including • and €
    except UnicodeEncodeError:
        return FONT_CJK
    return FONT_ASCII


def text_width(text, fontsize=9, font=None):
    font = font or _default_font(text)
    if font == FONT_CJK:
        return len(text) * fontsize
    return pdfmetrics.stringWidth(text, font, fontsize)


def _fixed_cjk_metrics(writer):
    # In the reference statements every character in a CJK run, even a Latin
    # letter, occupies one em. Remove proportional overrides and keep the
    # same baseline-to-bottom distance (one fifth of the font size).
    for page in writer.pages:
        for ref in page["/Resources"]["/Font"].values():
            font = ref.get_object()
            if font["/BaseFont"] == f"/{FONT_CJK}":
                cid = font["/DescendantFonts"][0].get_object()
                cid.pop("/W", None)
                cid[NameObject("/DW")] = NumberObject(1000)
                cid["/FontDescriptor"][NameObject("/Descent")] = NumberObject(-200)


class Page:
    def __init__(self, canvas, height):
        self._canvas = canvas
        self._height = height

    def text(self, x, y, text, fontsize=9, font=None):
        font = font or _default_font(text)
        run = self._canvas.beginText(x, self._height - y)
        parts = re.split("([•€])", text) if font == FONT_ASCII else [text]
        for part in parts:
            if not part:
                continue
            if part == "€" and font == FONT_ASCII:
                # Base-14 readers may assign zero width to the euro sign.
                # Use the CID glyph scaled to the advance of Helvetica's euro.
                run.setFont(FONT_CJK, fontsize)
                run.setHorizScale(text_width("€", 100))
                run.textOut(part)
                run.setHorizScale(100)
            else:
                run.setFont(_BULLET_FONT if part == "•" else font, fontsize)
                run.textOut(part)
        self._canvas.drawText(run)

    def line(self, start, end, width=0.5):
        self._canvas.setLineWidth(width)
        self._canvas.line(start[0], self._height - start[1], end[0], self._height - end[1])


class Document:
    """Draw pages in order; only the current page is writable."""

    def __init__(self):
        self._buffer = BytesIO()
        # Keep timestamps and trailer IDs stable across repeated fixture builds.
        self._canvas = Canvas(self._buffer, invariant=True, pageCompression=1)
        self._started = False

    def new_page(self, width=595, height=842):
        if self._started:
            self._canvas.showPage()
        self._started = True
        self._canvas.setPageSize((width, height))
        return Page(self._canvas, height)

    def save(self, path, *, password=None, algorithm="AES-256"):
        self._canvas.showPage()
        self._canvas.save()
        # Only adjust the bytes just generated here; never load an input file.
        self._buffer.seek(0)
        writer = PdfWriter(clone_from=self._buffer)
        _fixed_cjk_metrics(writer)
        if password is not None:
            writer.encrypt(password, owner_password=password + "-owner", algorithm=algorithm)
        writer.write(Path(path))


@contextmanager
def write_pdf(path):
    doc = Document()
    yield doc
    doc.save(path)
