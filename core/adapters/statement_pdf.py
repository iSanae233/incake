"""Read text and ruled cells from local statements without rendering the pages.

Keep text in content-stream order. Reordering into newspaper-style columns can
separate a debit from its date. Coordinates exposed to statement readers start
at the upper left, in PDF points. All parsed data is local to one document.
"""
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar, LTFigure, LTLine, LTRect
from pdfminer.pdfdocument import PDFDocument, PDFPasswordIncorrect
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser


class StatementPDFError(ValueError):
    """Do not return the parser's source, embedded content or password."""


def _items(layout):
    for item in layout:
        if isinstance(item, LTFigure):
            yield from _items(item)
        else:
            yield item


def _bounds(glyphs, height):
    return (min(g.x0 for g in glyphs), height - max(g.y1 for g in glyphs),
            max(g.x1 for g in glyphs), height - min(g.y0 for g in glyphs))


def _lines(chars):
    """Split runs at baseline jumps or wide positioning gaps between cells."""
    line = []
    for char in chars:
        if line:
            prior = line[-1]
            size = max(1, min(prior.height, char.height))
            delta = char.x0 - prior.x1
            if (abs(char.matrix[5] - prior.matrix[5]) > size * .32
                    or not -size * .55 < delta < size * .80):
                yield line
                line = []
            elif (delta > size * .15 and not prior.get_text().isspace()
                  and not char.get_text().isspace()):
                line.append(None)  # a gap in a positioned text run
        line.append(char)
    if line:
        yield line


def _text(line):
    return "".join(" " if item is None else item.get_text() for item in line)


def _blocks(lines):
    """One visual text row can contain several independently positioned fields."""
    block = []
    for line in lines:
        if block and abs(line[0].matrix[5] - block[0][0].matrix[5]) > .32 * line[0].height:
            yield block
            block = []
        block.append(line)
    if block:
        yield block


def _words(line):
    word = []
    for item in line:
        if item is None or item.get_text().isspace():
            if word:
                yield word
                word = []
        else:
            word.append(item)
    if word:
        yield word


_MONEY = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\.[0-9]{2}")
_NUMERIC = re.compile(r"[0-9.,]+")


def cash_columns(row, left, limits, *, align_right=False):
    """Read unsigned cash columns without accepting a suffix of a split number.

    The statement reader supplies its column boundaries and alignment. A gap
    between glyph runs is only joined for an incomplete amount on the same
    baseline. Duplicate and ambiguous fields must never overwrite each other.
    """
    other = []
    values = [None, None, None]
    i = 0
    while i < len(row):
        x0, y0, x1, y1, text, *_ = row[i]
        i += 1
        if x0 < left or not _NUMERIC.fullmatch(text):
            if x0 >= left and (text in {"+", "-", "−"} or re.search(r"[0-9]", text)):
                raise StatementPDFError("金额列含有无法核实的字符。")
            other.append(row[i - 1])
            continue
        while not _MONEY.fullmatch(text):
            if i >= len(row):
                raise StatementPDFError("金额不完整。")
            nx0, ny0, nx1, ny1, part, *_ = row[i]
            size = min(y1 - y0, ny1 - ny0)
            if (not _NUMERIC.fullmatch(part) or abs(ny0 - y0) > .25 * size
                    or not -.05 * size <= nx0 - x1 <= .40 * size):
                raise StatementPDFError("金额片段无法核实。")
            text += part
            x1 = nx1
            i += 1
        column = bisect_left(limits, x1) if align_right else bisect_right(limits, x0)
        if values[column] is not None:
            raise StatementPDFError("同一金额列含有多笔数字。")
        values[column] = text.replace(",", "")
    if values[0] is not None and values[1] is not None:
        raise StatementPDFError("同一行同时有存入和取款金额。")
    return other, values


def _cell_text(cell):
    """Sort glyphs inside a ruled cell by visual row and then horizontal position."""
    bands = []
    for g in sorted(cell, key=lambda glyph: -glyph.matrix[5]):
        if not bands or bands[-1][0].matrix[5] - g.matrix[5] > .3 * g.height:
            bands.append([])
        bands[-1].append(g)
    result = []
    for band in bands:
        band.sort(key=lambda glyph: glyph.x0)
        for a, b in zip(band, band[1:]):
            if a.x1 - b.x0 > .5 * min(a.width, b.width) and (
                    a.get_text().isdigit() or b.get_text().isdigit()):
                raise StatementPDFError("表格数字重叠。")
        result.append(" ".join(_text(line) for line in _lines(band)).strip())
    # Removing a newline from stacked numbers would invent a different value.
    if len(bands) > 1 and all(re.fullmatch(r"[-+0-9., ]+", text) for text in result):
        raise StatementPDFError("单元格含有多行数字。")
    return "\n".join(result)


@dataclass
class _Table:
    rows: list

    def extract(self):
        return self.rows


@dataclass
class _Tables:
    tables: list


def _grids(items, height, vertical_lines):
    """Locate contiguous ruled rows sharing column dividers (bank tables)."""
    horizontal, vertical = defaultdict(list), defaultdict(list)
    for item in items:
        if not isinstance(item, (LTLine, LTRect)):
            continue
        x0, x1, top, bottom = (round(v, 1) for v in
                              (item.x0, item.x1, height - item.y1, height - item.y0))
        if isinstance(item, LTRect) or bottom - top < 1:
            for y in {top, bottom}:
                horizontal[y].append((x0, x1))
        if isinstance(item, LTRect) or x1 - x0 < 1:
            for x in {x0, x1}:
                vertical[x].append((top, bottom))
    # Optional user-provided dividers have no physical top and bottom.
    guides = set(vertical_lines or ())
    for x in guides:
        vertical.setdefault(x, [])

    # Ruled tables may be drawn one rectangle per cell, or one line per row.
    # Line endpoints can undershoot the perpendicular border by a fraction
    # of a point. Use the same tolerance when grouping and testing intersections.
    axes = sorted(vertical)

    def snapped(x):
        i = bisect_left(axes, x - .5)
        if i < len(axes) and axes[i] <= x + .5:
            return axes[i]
        return x

    edges = defaultdict(set)
    for y, spans in horizontal.items():
        joined = []
        for left, right in sorted(spans):
            if joined and left <= joined[-1][1] + .5:
                joined[-1][1] = max(joined[-1][1], right)
            else:
                joined.append([left, right])
        for left, right in joined:
            edges[snapped(left), snapped(right)].add(y)
    grids = []
    for (left, right), ys in edges.items():
        ys = sorted(ys)
        for top, bottom in zip(ys, ys[1:]):
            if bottom - top < 1:
                continue
            xs = sorted(x for x, spans in vertical.items() if left - .5 <= x <= right + .5
                        and (x in guides or any(
                            a <= top + .5 and b >= bottom - .5 for a, b in spans)))
            if len(xs) < 3 or abs(xs[0] - left) > .5 or abs(xs[-1] - right) > .5:
                continue
            if grids and grids[-1][0] == xs and grids[-1][1][-1] == top:
                grids[-1][1].append(bottom)
            else:
                grids.append((xs, [top, bottom]))
    for xs, ys in grids:
        # A partial table with a missing outer rule must not pass as a
        # shorter, apparently valid list of transactions.
        for edge, direction in ((ys[0], -1), (ys[-1], 1)):
            beyond = edge + direction * .5
            physical = [x for x in xs if vertical[x]]
            if physical and all(any(top < beyond < bottom and top - .5 <= edge <= bottom + .5
                                    for top, bottom in vertical[x]) for x in physical):
                raise StatementPDFError("表格边界不完整。")
    return sorted(grids, key=lambda grid: grid[1][0])


class _Page:
    def __init__(self, page, resources):
        self._page = page
        self._resources = resources
        self._layout = None

    def _read(self):
        if self._layout is None:
            device = PDFPageAggregator(self._resources, laparams=None)
            try:
                PDFPageInterpreter(self._resources, device).process_page(self._page)
                layout = device.get_result()
                # A clipped field can extend past the page. Ignore glyphs
                # entirely outside the page, keeping partially visible ones.
                self._layout = (layout.height, [
                    g for g in _items(layout)
                    if not isinstance(g, LTChar) or (
                        g.x0 < layout.width and g.x1 > 0 and g.y0 < layout.height and g.y1 > 0)
                ])
            except Exception:
                raise StatementPDFError("无法读取 PDF 页面。") from None
            finally:
                device.close()
        return self._layout

    def get_text(self, mode="text"):
        height, items = self._read()
        lines = _lines(char for char in items if isinstance(char, LTChar))
        if mode == "text":
            return "".join(_text(line) + "\n" for line in lines)
        if mode == "words":
            return [(*_bounds(word, height), _text(word), i, j, k)
                    for i, block in enumerate(_blocks(lines)) for j, line in enumerate(block)
                    for k, word in enumerate(_words(line))]
        if mode == "blocks":
            result = []
            for i, block in enumerate(_blocks(lines)):
                glyphs = [g for line in block for g in line if g is not None]
                text = "".join(_text(line) + "\n" for line in block)
                result.append((*_bounds(glyphs, height), text, i, 0))
            return result
        raise ValueError("不支持的 PDF 提取方式。")

    def find_tables(self, *, vertical_lines=None):
        height, items = self._read()
        tables = []
        for xs, ys in _grids(items, height, vertical_lines):
            cells = [[[] for _ in xs[1:]] for _ in ys[1:]]
            for g in items:
                if not isinstance(g, LTChar):
                    continue
                x = bisect_right(xs, (g.x0 + g.x1) / 2) - 1
                y = bisect_right(ys, height - (g.y0 + g.y1) / 2) - 1
                if 0 <= x < len(xs) - 1 and 0 <= y < len(ys) - 1:
                    cells[y][x].append(g)
            rows = [[_cell_text(cell) for cell in row] for row in cells]
            tables.append(_Table(rows))
        return _Tables(tables)


class _Document:
    def __init__(self, contents):
        self._contents = contents
        self._pages = None
        self.needs_pass = not self.authenticate("")

    @property
    def is_encrypted(self):
        return self._pages is None

    def authenticate(self, password):
        if self._contents is None:
            raise StatementPDFError("PDF 已关闭。")
        # Each attempt owns its stream. An incorrect password cannot leave
        # partly decrypted objects for the next attempt.
        try:
            doc = PDFDocument(PDFParser(BytesIO(self._contents)), password=password)
            resources = PDFResourceManager()
            pages = [_Page(page, resources) for page in PDFPage.create_pages(doc)]
        except PDFPasswordIncorrect:
            return False
        except Exception:
            raise StatementPDFError("无法读取 PDF 文件。") from None
        if not pages:
            raise StatementPDFError("PDF 缺少页面。")
        self._pages = pages
        return True

    def __getitem__(self, index):
        if self._pages is None:
            raise StatementPDFError("PDF 尚未解锁或已关闭。")
        return self._pages[index]

    def __len__(self):
        return len(self._pages or ())

    @property
    def page_count(self):
        return len(self)

    def close(self):
        self._pages = self._contents = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def open(filepath=None, *, stream=None, filetype="pdf"):
    if filetype != "pdf" or (filepath is None) == (stream is None):
        raise StatementPDFError("请选择一份 PDF 文件。")
    contents = bytes(stream) if stream is not None else Path(filepath).read_bytes()
    if b"%PDF-" not in contents[:1024]:
        raise StatementPDFError("无法识别 PDF 文件。")
    return _Document(contents)
