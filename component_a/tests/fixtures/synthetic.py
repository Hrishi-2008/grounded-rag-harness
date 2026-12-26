"""Synthetic test files, built in code so every machine gets identical bytes. No real documents.

Each builder returns the bytes of one file. Requests are signed the way the trusted upstream service
would sign them, so tests can also break the signature on purpose.
"""
import io
import zipfile

from docx import Document
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.config import Settings
from app.ingestion.receiver import sign_context
from app.schemas.input import IngestionRequest

TEST_KEY = "test-signing-key-not-for-production"
ACCESS = {"supplied_by": "hr-portal", "visibility": "internal", "allowed_groups": ["all-employees"]}
SOURCE_ID = "hr-portal"
SOURCE_REF = "hr-portal://documents/4821"


def settings(**overrides) -> Settings:
    values = {"context_signing_key": TEST_KEY, "tracker_db_path": ":memory:"} | overrides
    return Settings(_env_file=None, **values)


def request(filename: str = "handbook.pdf", tenant_id: str | None = "TENANT_ACME",
            source_ref: str = SOURCE_REF, access_context: dict | None = None, sign: bool = True,
            declared_mime_type: str | None = None, key: str = TEST_KEY) -> IngestionRequest:
    access = dict(ACCESS) if access_context is None else access_context
    signature = sign_context(key.encode(), tenant_id, SOURCE_ID, source_ref, access) if sign else None
    return IngestionRequest(filename=filename, source_id=SOURCE_ID, source_ref=source_ref,
                            tenant_id=tenant_id, access_context=access, context_signature=signature,
                            declared_mime_type=declared_mime_type)


# --- PDF --------------------------------------------------------------------------------------
def text_pdf(pages: list[str]) -> bytes:
    """A digital PDF with one line of real text per page (Helvetica, 12 pt)."""
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")}))
    for line in pages:
        page = writer.add_blank_page(width=612, height=792)
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def encrypted_pdf(user_password: str = "open-sesame", owner_password: str = "owner-pw") -> bytes:
    """user_password "" means anyone can open it; only editing is restricted."""
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Paid leave is 20 days per year."])))
    writer.encrypt(user_password=user_password, owner_password=owner_password, algorithm="AES-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def corrupt_pdf() -> bytes:
    """Starts like a PDF, then nothing a PDF reader can use."""
    return b"%PDF-1.7\n" + bytes(range(256)) * 8


def truncated_pdf() -> bytes:
    data = text_pdf(["Page one", "Page two"])
    return data[: len(data) // 3]


# --- DOCX -------------------------------------------------------------------------------------
def docx_bytes(paragraphs: list[str] | None = None) -> bytes:
    document = Document()
    document.add_heading("4 Employee Benefits", level=1)
    for text in paragraphs or ["Paid leave is 20 days per year."]:
        document.add_paragraph(text)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def corrupt_docx() -> bytes:
    """A real DOCX cut short: the ZIP directory at the end is missing."""
    data = docx_bytes()
    return data[: len(data) // 2]


def encrypted_docx() -> bytes:
    """The outline of a password-protected Word file: an OLE container holding an EncryptedPackage stream.

    Synthetic bytes, not a real encrypted file; enough for detection, which looks at exactly these markers.
    """
    return (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504
            + "EncryptedPackage".encode("utf-16-le") + b"\x00" * 512)


def legacy_doc() -> bytes:
    """The start of an old binary .doc file (OLE container, no encryption marker)."""
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 1024


def zip_not_docx() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("notes.txt", "not a Word document")
    return out.getvalue()


# --- Other formats ----------------------------------------------------------------------------
def png_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(out, format="PNG")
    return out.getvalue()


TXT = "Leave policy\n\nPaid leave is 20 days per year.\nTemperature limit: 25 °C.\n".encode()
CSV = 'Employee level,Annual leave,Note\nIntern,10 days,"Pro-rated, from joining"\nAssociate,20 days,None\n'.encode()
HTML = b"<!DOCTYPE html><html><head><script>alert(1)</script></head><body><h1>Leave</h1><p>20 days</p></body></html>"


# --- Phase 3: richer files for extraction ------------------------------------------------------
def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def layout_pdf(pages: list[list[tuple]], title: str | None = None) -> bytes:
    """A digital PDF laid out from simple items, top to bottom:
    ("h", text, size) a heading line; ("p", text) a body line at 11 pt; ("gap",) extra space;
    ("table", headers, rows) a ruled table, the kind pdfplumber finds from its lines.
    """
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")}))
    for items in pages:
        ops, y = [], 740
        for item in items:
            if item[0] == "h":
                y -= item[2] + 10
                ops.append(f"BT /F1 {item[2]} Tf 72 {y} Td ({_esc(item[1])}) Tj ET")
                y -= 8
            elif item[0] == "p":
                y -= 14
                ops.append(f"BT /F1 11 Tf 72 {y} Td ({_esc(item[1])}) Tj ET")
            elif item[0] == "gap":
                y -= 12
            elif item[0] == "table":
                headers, rows = item[1], item[2]
                grid = [headers] + rows
                width, height, x0 = 160, 20, 72
                y -= 16
                top = y
                for r, row in enumerate(grid):
                    for c, cell in enumerate(row):
                        ops.append(f"BT /F1 10 Tf {x0 + c * width + 4} {top - (r + 1) * height + 6} Td "
                                   f"({_esc(cell)}) Tj ET")
                bottom, right = top - len(grid) * height, x0 + len(headers) * width
                for r in range(len(grid) + 1):
                    ops.append(f"{x0} {top - r * height} m {right} {top - r * height} l S")
                for c in range(len(headers) + 1):
                    ops.append(f"{x0 + c * width} {top} m {x0 + c * width} {bottom} l S")
                y = bottom - 10
        page = writer.add_blank_page(width=612, height=792)
        stream = DecodedStreamObject()
        stream.set_data(("0.5 w\n" + "\n".join(ops)).encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    if title:
        writer.add_metadata({"/Title": title})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def image_only_pdf() -> bytes:
    """One page that is only a white picture, with no text layer: a blank scan."""
    out = io.BytesIO()
    Image.new("RGB", (850, 1100), "white").save(out, format="PDF", resolution=100)
    return out.getvalue()


def join_pdfs(*parts: bytes) -> bytes:
    writer = PdfWriter()
    for part in parts:
        writer.append(io.BytesIO(part))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


LEAVE_HEADERS = ["Employee level", "Annual leave"]
LEAVE_ROWS = [["Intern", "10 days"], ["Associate", "20 days"]]


def handbook_pdf() -> bytes:
    """Two pages: headings at 20, 16 and 14 pt, body at 11 pt, and a ruled leave table on page 2."""
    return layout_pdf([
        [("h", "Employee Handbook", 20), ("p", "This handbook applies to all employees."),
         ("gap",), ("h", "4 Employee Benefits", 16), ("p", "Benefits start on the first day.")],
        [("h", "4.2 Leave Policy", 14), ("p", "Paid leave is 20 days per year."),
         ("p", "Unused leave carries over to the next year."), ("gap",),
         ("table", LEAVE_HEADERS, LEAVE_ROWS)],
    ], title="Employee Handbook 2026")


def handbook_docx(external_link: bool = False) -> bytes:
    document = Document()
    document.add_paragraph("This handbook applies to all employees.")
    document.add_heading("4 Employee Benefits", level=1)
    document.add_heading("4.2 Leave Policy", level=2)
    document.add_paragraph("Paid leave is 20 days per year.")
    document.add_paragraph("Apply through the HR portal", style="List Bullet")
    document.add_paragraph("Give two weeks notice", style="List Bullet")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = LEAVE_HEADERS
    for level, days in LEAVE_ROWS:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = level, days
    document.add_heading("5 Conduct", level=1)
    document.add_paragraph("Treat colleagues with respect.")
    if external_link:
        document.part.relate_to("https://intranet.example.com/conduct",
                                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
                                is_external=True)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


HANDBOOK_HTML = b"""<!DOCTYPE html>
<html><head><title>Employee Handbook</title><script>steal("SCRIPT-CANARY-1")</script>
<style>p { color: red }</style></head>
<body onload="track('SCRIPT-CANARY-2')">
<p>This handbook applies to all employees.</p>
<h1 id="benefits">4 Employee Benefits</h1>
<h2 id="leave-policy">4.2 Leave Policy</h2>
<p onclick="alert('SCRIPT-CANARY-3')">Paid leave is 20 days per year.</p>
<ul><li>Apply through the HR portal</li><li>Give two weeks notice</li></ul>
<table><tr><th>Employee level</th><th>Annual leave</th></tr>
<tr><td>Intern</td><td>10 days</td></tr><tr><td>Associate</td><td>20 days</td></tr></table>
<iframe src="https://ads.example.com/frame">SCRIPT-CANARY-4</iframe>
<script>document.write("SCRIPT-CANARY-5")</script>
<h1>5 Conduct</h1>
<div>Treat colleagues with respect.</div>
<p>See <a href="https://intranet.example.com/conduct">the conduct guide</a>.</p>
</body></html>"""

UNICODE_TXT = (
    "# Pay and leave\n"
    "\n"
    "Salary band: \u20b950,000 to \u20b980,000 per month.\n"
    "Cold-room limit: \u221210\u00b0C; notice period 10\u201315 days.\n"
    "\n"
    "## Section 4.2\n"
    "\n"
    "Water (H\u2082O) and caf\u00e9 rules: cafe\u0301 spelt with a combining accent.\n"
    "\n"
    "- Apply through the HR portal\n"
    "- Give two weeks notice\n"
).encode()

QUOTED_CSV = (
    "Employee level,Annual leave,Note\n"
    'Intern,10 days,"Pro-rated, from joining"\n'
    'Associate,20 days,"Two lines:\nfirst, second"\n'
    "Manager,25 days,\u2014\n"
).encode()


def pdf_with_link(url: str = "https://intranet.example.com/guide") -> bytes:
    from pypdf.annotations import Link
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["See the guide."])))
    writer.add_annotation(page_number=0, annotation=Link(rect=(72, 700, 300, 730), url=url))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def blank_pdf(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_with_broken_xml() -> bytes:
    """A ZIP with the right part names whose main document is not valid XML."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types")
        z.writestr("word/document.xml", "<w:document><unclosed>")
    return out.getvalue()


# --- Phase 4: risky files and canary values -------------------------------------------------------
def _write(writer: PdfWriter) -> bytes:
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def pdf_with_javascript() -> bytes:
    from pypdf.generic import TextStringObject
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Paid leave is 20 days per year."])))
    action = DictionaryObject({NameObject("/S"): NameObject("/JavaScript"),
                               NameObject("/JS"): TextStringObject("app.alert('hi');")})
    writer._root_object[NameObject("/OpenAction")] = writer._add_object(action)
    return _write(writer)


def pdf_with_launch_action() -> bytes:
    from pypdf.generic import TextStringObject
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Paid leave is 20 days per year."])))
    action = DictionaryObject({NameObject("/S"): NameObject("/Launch"), NameObject("/F"): TextStringObject("calc.exe")})
    writer._root_object[NameObject("/OpenAction")] = writer._add_object(action)
    return _write(writer)


def pdf_with_attachment() -> bytes:
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Paid leave is 20 days per year."])))
    writer.add_attachment("notes.txt", b"attached file")
    return _write(writer)


def pdf_opening_at_page_one() -> bytes:
    """A plain page-view OpenAction: no code, so it is allowed."""
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Paid leave is 20 days per year."])))
    writer.open_destination = writer.pages[0]
    return _write(writer)


def oversized_page_pdf(width_pt: int = 3000, height_pt: int = 3000) -> bytes:
    """One page far larger than A4; at 300 dpi it would render to about 156 million pixels."""
    writer = PdfWriter()
    writer.add_blank_page(width=width_pt, height=height_pt)
    return _write(writer)


def docx_with_extra_parts(parts: dict[str, bytes]) -> bytes:
    """A real DOCX with extra package parts added, such as a macro project or an embedded object."""
    source = zipfile.ZipFile(io.BytesIO(handbook_docx()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            target.writestr(info, source.read(info.filename))
        for name, content in parts.items():
            target.writestr(name, content)
    return out.getvalue()


def docx_with_macro() -> bytes:
    return docx_with_extra_parts({"word/vbaProject.bin": b"Attribute VB_Name = \"Module1\""})


def docx_with_embedded_object() -> bytes:
    return docx_with_extra_parts({"word/embeddings/oleObject1.bin": b"embedded"})


def docx_zip_bomb() -> bytes:
    """Two megabytes of zeros that pack into a few kilobytes."""
    return docx_with_extra_parts({"word/media/filler.xml": b"0" * (2 * 1024 * 1024)})


ANTIVIRUS_TEST_MARKER = b"...EICAR-STANDARD-ANTIVIRUS-TEST-FILE..."
EXE_INSIDE = b"MZ\x90\x00" + b"\x00" * 60 + b"This program cannot be run in DOS mode."


def _verhoeff_digit(number: str) -> str:
    d = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
         [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
         [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
         [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
    p = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
         [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
         [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]
    inv = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = d[c][p[(i + 1) % 8][int(ch)]]
    return str(inv[c])


AADHAAR = "23456789012" + _verhoeff_digit("23456789012")     # a made-up number with a valid check digit
FAKE_AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"                     # AWS's documented example key
FAKE_GITHUB_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
CANARIES = {                                                  # value -> where it is planted
    "Priya Raman": "a paragraph, the title and a heading",
    "priya.raman@example.com": "a paragraph",
    "+91 98765 43210": "a paragraph",
    "Rahul Sharma": "a table cell",
    "+91 91234 56789": "a table cell",
    "ABCPE1234F": "a paragraph (PAN)",
    AADHAAR: "a paragraph (Aadhaar)",
    "hunter2xyz": "a paragraph (password)",
    "Pa55word!": "a paragraph (password in a URL)",
    FAKE_AWS_KEY: "a paragraph (access key)",
    FAKE_GITHUB_TOKEN: "a table cell (token)",
}


def canary_docx() -> bytes:
    """Every canary planted somewhere B could read: title, heading, paragraphs and table cells."""
    document = Document()
    document.core_properties.title = "Notes by Priya Raman"
    document.add_heading("Contacts for Priya Raman", level=1)
    document.add_paragraph("Contact Priya Raman at priya.raman@example.com or +91 98765 43210.")
    document.add_paragraph(f"Her PAN card number is ABCPE1234F and her Aadhaar number is "
                           f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}.")
    document.add_paragraph(f"Login password: hunter2xyz. Database postgres://app:Pa55word!@db.internal/hr. "
                           f"Key {FAKE_AWS_KEY}.")
    document.add_paragraph("Paid leave is 20 days per year.")
    table = document.add_table(rows=1, cols=3)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text, table.rows[0].cells[2].text = "Name", "Phone", "Token"
    cells = table.add_row().cells
    cells[0].text, cells[1].text, cells[2].text = "Rahul Sharma", "+91 91234 56789", FAKE_GITHUB_TOKEN
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


# --- Scanned and mixed pages (Phase 5) --------------------------------------------------------
# Text is drawn with Pillow's built-in font, so every machine draws exactly the same picture.
SCANNED_SENTENCE = "Paid leave is 20 days per year."
IMAGE_SENTENCE = "Remote work needs manager approval."


def _picture(lines: list[str], size: tuple[int, int], top: int, font_size: int):
    image = Image.new("L", size, 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=font_size)
    for i, line in enumerate(lines):
        draw.text((80, top + int(font_size * 1.75) * i), line, fill=0, font=font)
    return image


def _picture_pdf(image, resolution: int) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PDF", resolution=resolution)
    return out.getvalue()


def scanned_pdf(lines: list[str] | None = None) -> bytes:
    """One scanned page: the lines are part of the picture, and there is no text layer."""
    return _picture_pdf(_picture(lines or [SCANNED_SENTENCE], (1275, 600), 80, 40), resolution=150)


def unreadable_scan_pdf() -> bytes:
    """A scanned page with ink but no readable words, like a badly damaged scan."""
    image = Image.new("L", (1275, 600), 255)
    draw = ImageDraw.Draw(image)
    for i in range(6):
        draw.rectangle((100 + i * 180, 200, 220 + i * 180, 450), fill=0)
    return _picture_pdf(image, resolution=150)


def mixed_pdf(native: str = SCANNED_SENTENCE, in_image: str = IMAGE_SENTENCE) -> bytes:
    """One page with a sentence in its text layer and a different sentence inside a picture (scenario 03)."""
    picture = _picture_pdf(_picture([in_image], (850, 1100), 500, 30), resolution=100)   # a 612 x 792 pt page
    writer = PdfWriter(clone_from=io.BytesIO(picture))
    writer.pages[0].merge_page(PdfReader(io.BytesIO(text_pdf([native]))).pages[0])
    return _write(writer)


def pdf_with_hidden_program() -> bytes:
    """A normal PDF carrying a Windows program in an unused object: only the YARA-X rules can see it."""
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Paid leave is 20 days per year."])))
    payload = DecodedStreamObject()
    payload.set_data(EXE_INSIDE)
    writer.root_object[NameObject("/Payload")] = writer._add_object(payload)
    return _write(writer)


def failed_page_pdf() -> bytes:
    """Three pages; the middle one is a scan OCR cannot read (scenario 18)."""
    return join_pdfs(text_pdf(["Page one is readable."]), unreadable_scan_pdf(), text_pdf(["Page three is readable."]))


# --- Integration handoff: coordinates -----------------------------------------------------------
def labelled_pdf() -> bytes:
    """Three pages whose own labels are i, 1, 2: a front page, then the body numbered from 1."""
    writer = PdfWriter(clone_from=io.BytesIO(text_pdf(["Front matter.", "Body one.", "Body two."])))
    writer.set_page_label(0, 0, style="/r")
    writer.set_page_label(1, 2, style="/D", start=1)
    return _write(writer)


def merged_cell_pdf() -> bytes:
    """A ruled table whose first data row spans the first two columns (no line between them)."""
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")}))
    x0, top, width, height = 72, 700, 160, 20
    grid = [["Level", "Leave", "Note"], ["All staff alike", None, "Fixed"], ["Intern", "10 days", "Pro-rated"]]
    ops = [f"BT /F1 10 Tf {x0 + c * width + 4} {top - (r + 1) * height + 6} Td ({_esc(cell)}) Tj ET"
           for r, row in enumerate(grid) for c, cell in enumerate(row) if cell]
    right = x0 + 3 * width
    ops += [f"{x0} {top - r * height} m {right} {top - r * height} l S" for r in range(4)]
    ops += [f"{x0 + c * width} {top - r * height} m {x0 + c * width} {top - (r + 1) * height} l S"
            for c in range(4) for r in range(3) if not (c == 1 and r == 1)]
    page = writer.add_blank_page(width=612, height=792)
    stream = DecodedStreamObject()
    stream.set_data(("0.5 w\n" + "\n".join(ops)).encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    return _write(writer)


def merged_cell_docx() -> bytes:
    """A table whose header cell spans two columns and whose last column has a cell spanning two rows."""
    document = Document()
    table = document.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(1, 2).merge(table.cell(2, 2))
    for (r, c), text in {(0, 0): "Leave", (0, 2): "Note", (1, 0): "Intern", (1, 1): "10 days",
                         (1, 2): "Applies to both", (2, 0): "Associate", (2, 1): "20 days"}.items():
        table.cell(r, c).text = text
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


SPANNED_HTML = (b"<!DOCTYPE html><html><body><h1>Leave</h1><table>"
                b"<tr><th colspan='2'>Leave</th><th>Note</th></tr>"
                b"<tr><td>Intern</td><td>10 days</td><td>Pro-rated</td></tr></table></body></html>")

CSV_WITH_BLANK_ROWS = (
    "\n"                                    # record 1: blank, before the header
    "Employee level,Annual leave,Note\n"    # record 2: header
    "Intern,10 days,\n"                     # record 3: a blank cell
    ",,\n"                                  # record 4: a blank row inside the data
    'Associate,20 days,"Two lines:\nfirst, second"\n'   # record 5: one record on two lines
    "Manager,25 days,\u2014\n"              # record 6
    ",,\n"                                  # record 7: blank, after the data
).encode()
