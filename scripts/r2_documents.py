"""Synthetic byte-valid fixtures for offline tests only."""
from io import BytesIO


def document(marker: str, ext: str) -> bytes:
    if ext == "pdf":
        import pymupdf
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50, 70), marker + " private study")
            return doc.tobytes()
    output = BytesIO()
    if ext == "docx":
        from docx import Document
        doc = Document()
        doc.add_paragraph(marker + " private study")
        doc.save(output)
    elif ext == "png":
        from PIL import Image, ImageDraw, PngImagePlugin
        image = Image.new("RGB", (480, 90), "white")
        ImageDraw.Draw(image).text((10, 10), marker, fill="black", font_size=24)
        info = PngImagePlugin.PngInfo()
        info.add_text("marker", marker)
        image.save(output, "PNG", pnginfo=info)
    else:
        raise ValueError(ext)
    return output.getvalue()
