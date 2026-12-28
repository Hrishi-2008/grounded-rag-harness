"""One parser per format, all returning ParseResult. Stage 04 Route picks one by the detected type."""
from app.parsers.base import ParseResult
from app.parsers.csv_parser import parse_csv
from app.parsers.docx_parser import parse_docx
from app.parsers.html_parser import parse_html
from app.parsers.pdf_parser import parse_pdf
from app.parsers.txt_parser import parse_txt

PARSERS = {"pdf": parse_pdf, "docx": parse_docx, "txt": parse_txt, "csv": parse_csv, "html": parse_html}

__all__ = ["PARSERS", "ParseResult"]
