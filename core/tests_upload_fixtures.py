"""Echte magic-byte upload-fixtures voor tests.

Sinds B4 (#9) valideren de upload-deuren de werkelijke bestandsinhoud (magic bytes
+ Pillow), niet de extensie. Tests die een geldige upload simuleren moeten dus echte
bytes meesturen; deze helper levert die op één plek (geen `b"binair"` meer).
"""

from __future__ import annotations

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from PIL import Image


def _image_bytes(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(buf, format=fmt)
    return buf.getvalue()


PNG_BYTES = _image_bytes("PNG")
JPEG_BYTES = _image_bytes("JPEG")
PDF_BYTES = b"%PDF-1.4\n%minimal\n"


def _xlsx_bytes() -> bytes:
    output = io.BytesIO()
    workbook = Workbook()
    workbook.active["A1"] = "Synthetisch recept"
    workbook.save(output)
    workbook.close()
    return output.getvalue()


XLSX_BYTES = _xlsx_bytes()


def upload_jpeg(name: str = "foto.jpg") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, JPEG_BYTES, content_type="image/jpeg")


def upload_png(name: str = "foto.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, PNG_BYTES, content_type="image/png")


def upload_pdf(name: str = "document.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, PDF_BYTES, content_type="application/pdf")


def upload_xlsx(name: str = "recept.xlsx") -> SimpleUploadedFile:
    return SimpleUploadedFile(
        name,
        XLSX_BYTES,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
