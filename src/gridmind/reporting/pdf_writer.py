"""Zero-dependency deterministic PDF 1.4 engineering report writer.

Produces valid, multi-page PDF 1.4 documents using only the Python standard
library: a single catalog, page tree, Helvetica / Helvetica-Bold Type1 fonts,
per-page content streams, a byte-accurate ``xref`` table and ``%%EOF``
trailer.  Tables paginate automatically and text wraps to column widths.
"""

from __future__ import annotations

from collections.abc import Sequence

PAGE_WIDTH = 612.0
PAGE_HEIGHT = 792.0
MARGIN = 48.0
_AVAILABLE_WIDTH = PAGE_WIDTH - 2.0 * MARGIN

_REPLACEMENTS: dict[str, str] = {
    "\u2014": "-",
    "\u2013": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2022": "*",
    "\u2026": "...",
    "\u2265": ">=",
    "\u2264": "<=",
    "\u2192": "->",
    "\u00b0": " deg",
    "\u00d7": "x",
}


def _pdf_text(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    for source, target in _REPLACEMENTS.items():
        normalized = normalized.replace(source, target)
    normalized = normalized.replace("\t", "    ")
    try:
        normalized = normalized.encode("latin-1", errors="replace").decode("latin-1")
    except UnicodeError:
        normalized = normalized.encode("ascii", errors="replace").decode("ascii")
    return (
        normalized.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def _text_width(text: str, font_size: float, *, bold: bool = False) -> float:
    factor = 0.56 if bold else 0.50
    return len(text) * font_size * factor


def _wrap_text(
    text: str, max_width: float, font_size: float, *, bold: bool = False
) -> list[str]:
    lines: list[str] = []
    paragraphs = text.split("\n") if text else [""]
    for paragraph in paragraphs:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if _text_width(candidate, font_size, bold=bold) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines or [""]


class PDFWriter:
    """Imperative multi-page PDF 1.4 document builder."""

    def __init__(self, *, title: str = "GRIDMIND Report") -> None:
        self._title = title
        self._pages: list[list[str]] = []
        self._y = PAGE_HEIGHT - MARGIN
        self._new_page()

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def _new_page(self) -> None:
        self._pages.append([])
        self._y = PAGE_HEIGHT - MARGIN

    @property
    def _commands(self) -> list[str]:
        return self._pages[-1]

    def _ensure(self, height: float) -> None:
        if self._y - height < MARGIN:
            self._new_page()

    def _draw_text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        font_size: float,
        bold: bool = False,
        rgb: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        font = "F2" if bold else "F1"
        red, green, blue = rgb
        self._commands.append(
            f"{red:.3f} {green:.3f} {blue:.3f} rg "
            f"BT /{font} {font_size:.2f} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm "
            f"({_pdf_text(text)}) Tj ET 0 0 0 rg"
        )

    def add_title(self, text: str) -> None:
        self._ensure(30.0)
        self._draw_text(
            MARGIN,
            self._y,
            text,
            font_size=18.0,
            bold=True,
            rgb=(0.06, 0.16, 0.32),
        )
        self._y -= 24.0
        self._commands.append(
            f"0.55 0.65 0.80 RG 1.2 w {MARGIN:.2f} {self._y:.2f} m "
            f"{PAGE_WIDTH - MARGIN:.2f} {self._y:.2f} l S"
        )
        self._y -= 14.0

    def add_heading(self, text: str, *, level: int = 1) -> None:
        font_size = 13.0 if level == 1 else 11.0
        self._ensure(font_size + 16.0)
        self._y -= 4.0
        self._draw_text(
            MARGIN,
            self._y,
            text,
            font_size=font_size,
            bold=True,
            rgb=(0.10, 0.24, 0.45),
        )
        self._y -= font_size + 7.0

    def add_paragraph(
        self,
        text: str,
        *,
        font_size: float = 9.5,
        bold: bool = False,
        max_width: float | None = None,
    ) -> None:
        width = max_width if max_width is not None else _AVAILABLE_WIDTH
        lines = _wrap_text(text, width, font_size, bold=bold)
        line_height = font_size * 1.35
        for line in lines:
            self._ensure(line_height)
            self._draw_text(
                MARGIN, self._y, line, font_size=font_size, bold=bold
            )
            self._y -= line_height
        self._y -= 4.0

    def add_spacer(self, height: float = 6.0) -> None:
        if height > 0.0:
            self._ensure(min(height, 20.0))
            self._y -= height

    def _draw_table_header(
        self,
        headers: Sequence[str],
        widths: Sequence[float],
        *,
        font_size: float,
    ) -> None:
        header_height = 18.0
        self._commands.append(
            f"0.90 0.93 0.97 rg {MARGIN:.2f} {self._y - header_height:.2f} "
            f"{_AVAILABLE_WIDTH:.2f} {header_height:.2f} re f 0 0 0 rg"
        )
        x = MARGIN
        for header, width in zip(headers, widths, strict=True):
            text = header
            while text and _text_width(text, font_size, bold=True) > width - 6.0:
                text = text[:-1]
            self._draw_text(
                x + 3.0,
                self._y - 12.0,
                text,
                font_size=font_size,
                bold=True,
            )
            x += width
        self._y -= header_height

    def add_table(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
        *,
        font_size: float = 8.5,
        column_widths: Sequence[float] | None = None,
    ) -> None:
        if not headers:
            return
        if column_widths is None or len(column_widths) != len(headers):
            equal = _AVAILABLE_WIDTH / len(headers)
            widths = [equal for _ in headers]
        else:
            total = sum(float(value) for value in column_widths)
            widths = [
                _AVAILABLE_WIDTH * float(value) / total for value in column_widths
            ]
        header_height = 18.0
        self._ensure(header_height + 16.0)
        self._draw_table_header(headers, widths, font_size=font_size)
        line_height = font_size * 1.25
        for row_index, row in enumerate(rows):
            cells = [str(cell) for cell in row]
            if len(cells) < len(headers):
                cells.extend([""] * (len(headers) - len(cells)))
            cells = cells[: len(headers)]
            wrapped = [
                _wrap_text(cell, width - 6.0, font_size)
                for cell, width in zip(cells, widths, strict=True)
            ]
            line_counts = max(len(lines) for lines in wrapped)
            row_height = max(14.0, line_counts * line_height + 4.0)
            if self._y - row_height < MARGIN:
                self._new_page()
                self._draw_table_header(headers, widths, font_size=font_size)
            if row_index % 2 == 1:
                self._commands.append(
                    f"0.97 0.98 0.99 rg {MARGIN:.2f} {self._y - row_height:.2f} "
                    f"{_AVAILABLE_WIDTH:.2f} {row_height:.2f} re f 0 0 0 rg"
                )
            x = MARGIN
            for lines, width in zip(wrapped, widths, strict=True):
                line_y = self._y - font_size - 1.0
                for line in lines:
                    self._draw_text(
                        x + 3.0, line_y, line, font_size=font_size
                    )
                    line_y -= line_height
                x += width
            self._y -= row_height
            self._commands.append(
                f"0.80 0.84 0.89 RG 0.4 w {MARGIN:.2f} {self._y:.2f} m "
                f"{PAGE_WIDTH - MARGIN:.2f} {self._y:.2f} l S"
            )
        self._y -= 8.0

    def _finalize_pages(self) -> list[list[str]]:
        total = len(self._pages)
        finalized: list[list[str]] = []
        for index, commands in enumerate(self._pages, start=1):
            page_commands = list(commands)
            footer = f"{self._title}  |  Page {index} of {total}"
            page_commands.append(
                f"0.45 0.50 0.58 rg BT /F1 7.5 Tf 1 0 0 1 "
                f"{MARGIN:.2f} 24.00 Tm ({_pdf_text(footer)}) Tj ET 0 0 0 rg"
            )
            finalized.append(page_commands)
        return finalized

    def build(self) -> bytes:
        """Serialize the document into valid PDF 1.4 bytes."""
        pages = self._finalize_pages()
        page_count = len(pages)
        content_ids = [5 + 2 * index for index in range(page_count)]
        page_ids = [6 + 2 * index for index in range(page_count)]
        objects: dict[int, bytes] = {}
        objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        kids = " ".join(f"{obj_id} 0 R" for obj_id in page_ids)
        objects[2] = (
            f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode("ascii")
        )
        objects[3] = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"
        )
        objects[4] = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
            b"/Encoding /WinAnsiEncoding >>"
        )
        for commands, content_id, page_id in zip(
            pages, content_ids, page_ids, strict=True
        ):
            content = "\n".join(commands).encode("latin-1", errors="replace")
            objects[content_id] = (
                f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
                + content
                + b"\nendstream"
            )
            objects[page_id] = (
                f"<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {PAGE_WIDTH:.0f} {PAGE_HEIGHT:.0f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        max_id = max(objects)
        buffer = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: dict[int, int] = {}
        for obj_id in range(1, max_id + 1):
            payload = objects[obj_id]
            offsets[obj_id] = len(buffer)
            buffer.extend(f"{obj_id} 0 obj\n".encode("ascii"))
            buffer.extend(payload)
            buffer.extend(b"\nendobj\n")
        xref_offset = len(buffer)
        buffer.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
        buffer.extend(b"0000000000 65535 f \n")
        for obj_id in range(1, max_id + 1):
            buffer.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
        buffer.extend(
            (
                f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF"
            ).encode("ascii")
        )
        return bytes(buffer)
