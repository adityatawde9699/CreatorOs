"""Documents built in code, so each parser behaviour has a fixture with a known answer."""

import io
from pathlib import Path

import docx
from PIL import Image
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

BODY, BOLD = "Helvetica", "Helvetica-Bold"
WIDTH, HEIGHT = LETTER
LEFT, RIGHT = (72.0, 294.0), (318.0, 540.0)  # two columns with a 24pt gutter
LEADING = 12.0


def _wrap(text: str, width: float, size: float = 10, font: str = BODY) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if stringWidth(trial, font, size) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return [*lines, line] if line else lines


class _Writer:
    def __init__(self, canvas: Canvas) -> None:
        self.c = canvas

    def lines(
        self, lines: list[str], x: float, y: float, size: float = 10, font: str = BODY
    ) -> float:
        for line in lines:
            self.c.setFont(font, size)
            self.c.drawString(x, y, line)
            y -= LEADING
        return y

    def para(self, text: str, col: tuple[float, float], y: float) -> float:
        return self.lines(_wrap(text, col[1] - col[0]), col[0], y) - LEADING / 2

    def heading(self, text: str, col: tuple[float, float], y: float, size: float = 11) -> float:
        self.c.setFont(BOLD, size)
        self.c.drawString(col[0], y, text)
        return y - LEADING - 3

    def furniture(self, page: int) -> None:
        self.c.setFont(BODY, 8)
        self.c.drawString(LEFT[0], HEIGHT - 30, "Journal of Reproducible Tests, Vol. 7")
        self.c.drawCentredString(WIDTH / 2, 30, str(page))


def two_column_pdf() -> bytes:
    """Title, abstract, two columns, hyphenation, a cross-column sentence, a ruled table."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=LETTER)
    c.setTitle("Urban Heat and Night-time Temperatures")
    w = _Writer(c)
    w.furniture(1)
    c.setFont(BOLD, 18)
    c.drawCentredString(WIDTH / 2, 700, "Urban Heat and Night-time Temperatures")
    c.setFont(BOLD, 11)
    c.drawCentredString(WIDTH / 2, 670, "Abstract")
    y = w.para(
        "We measured night-time temperatures in three cities. Dense districts were 2.4 degrees "
        "warmer than parks on average. Tree cover reduced the difference by half.",
        (LEFT[0], RIGHT[1]),
        652,
    )
    top = y - 10
    y = w.heading("1 Introduction", LEFT, top)
    y = (
        w.lines(
            [
                "Cities trap heat in stone and asphalt, and",
                "release it slowly after sunset. Earlier measure-",
                "ments were taken only at airports, far from",
                "the dense districts where most people live.",
            ],
            LEFT[0],
            y,
        )
        - LEADING / 2
    )
    y = w.para(
        "This study places sensors on streets instead of airfields. Each sensor recorded the air "
        "temperature every ten minutes for one full summer.",
        LEFT,
        y,
    )
    y = w.heading("1.1 Study area", LEFT, y)
    y = w.lines(["The survey covered 1,200 households across three"], LEFT[0], y)
    # The sentence continues at the top of the right column.
    y = w.lines(["cities in the northern region of the country."], RIGHT[0], top) - LEADING / 2
    y = w.heading("2 Results", RIGHT, y)
    y = w.para(
        "Dense districts were 2.4 degrees warmer than parks at night. The gap was largest after "
        "heatwaves, when it reached 4.1 degrees.",
        RIGHT,
        y,
    )
    rows = [["District", "Mean night temperature"], ["Dense", "24.9"], ["Park", "22.5"]]
    x0, row_h, widths = RIGHT[0], 16.0, [80.0, 140.0]
    table_top = y - 4
    for r, row in enumerate(rows):
        x = x0
        for col, cell in enumerate(row):
            c.rect(x, table_top - (r + 1) * row_h, widths[col], row_h)
            c.setFont(BODY, 9)
            c.drawString(x + 3, table_top - (r + 1) * row_h + 4, cell)
            x += widths[col]
    c.showPage()
    w.furniture(2)
    y = w.heading("3 Discussion", LEFT, 720)
    y = w.para(
        "Tree cover reduced the night-time difference by half. Planting trees on the densest "
        "streets is the cheapest measure we found.",
        LEFT,
        y,
    )
    y = w.heading("3.1 Limitations", RIGHT, 720)
    y = w.para(
        "We studied one summer only. Results may differ in wet years, e.g. when soil moisture is "
        "high, and Fig. 2 shows only the driest month.",
        RIGHT,
        y,
    )
    # Figure labels (no words) and an unruled row of results (data), each on its own.
    for label in ("T T ... T", "1 2 N", "Sensor 24.9 22.5 2.4"):
        y = w.lines([label], RIGHT[0], y - 30)
    c.showPage()
    c.save()
    return buf.getvalue()


def scanned_pdf() -> bytes:
    """A page that is only an image: no text layer."""
    image = Image.new("RGB", (850, 1100), "white")
    for x in range(100, 750, 5):
        for y in range(150, 900, 40):
            image.putpixel((x, y), (0, 0, 0))
    raw = io.BytesIO()
    image.save(raw, format="PNG")
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=LETTER)
    c.drawImage(ImageReader(io.BytesIO(raw.getvalue())), 0, 0, WIDTH, HEIGHT)
    c.showPage()
    c.save()
    return buf.getvalue()


def encrypted_pdf() -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=LETTER, encrypt="open-sesame")
    c.drawString(72, 700, "Secret text")
    c.showPage()
    c.save()
    return buf.getvalue()


def sample_docx() -> bytes:
    document = docx.Document()
    document.core_properties.title = "Field Guide to Soil Moisture"
    document.add_heading("Field Guide to Soil Moisture", 0)
    document.add_paragraph("A short guide for volunteers.")
    document.add_heading("Measuring", 1)
    document.add_paragraph("Insert the probe ten centimetres deep. Read the value after a minute.")
    document.add_heading("Calibration", 2)
    custom = document.styles.add_style("Fancy Heading", docx.enum.style.WD_STYLE_TYPE.PARAGRAPH)
    custom.base_style = document.styles["Heading 2"]
    document.add_paragraph("Calibrate each probe weekly.")
    document.add_paragraph("Storage", style="Fancy Heading")
    document.add_paragraph("Keep probes dry.")
    table = document.add_table(rows=2, cols=2)
    for r, row in enumerate([["Soil", "Moisture %"], ["Clay", "38"]]):
        for col, value in enumerate(row):
            table.cell(r, col).text = value
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def write(tmp: Path, name: str, data: bytes) -> str:
    path = tmp / name
    path.write_bytes(data)
    return str(path)
