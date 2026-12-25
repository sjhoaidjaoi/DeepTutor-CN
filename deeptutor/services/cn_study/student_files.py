"""In-memory study document conversions. No remote loads or persistent uploads."""
import asyncio
import base64
from io import BytesIO
import os
import re
import shutil
import subprocess

MAX_BYTES = 16 * 1024**2


async def windows_text(data):
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    from winrt.windows.graphics.imaging import BitmapDecoder
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(data)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        raise ValueError("未安装系统 OCR 语言包")
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def ocr(data):
    from PIL import Image
    with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP", "BMP")) as im:
        if im.width * im.height > 12_000_000:
            raise ValueError("图片过大")
        im.thumbnail((3000, 3000))
        out = BytesIO()
        im.convert("RGB").save(out, format="PNG")
    if os.name == "nt":
        return asyncio.run(windows_text(out.getvalue()))
    elif shutil.which("tesseract"):
        cmd = ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng"]
        data = out.getvalue()
    else:
        raise ValueError("未安装本地 OCR")
    result = subprocess.run(cmd, input=data, capture_output=True, timeout=25, check=True)
    return result.stdout.decode("utf-8-sig").strip()


def extract(raw):
    if raw.startswith(b"%PDF-"):
        import pymupdf
        with pymupdf.open(stream=raw, filetype="pdf") as pdf:
            if pdf.needs_pass or not 1 <= len(pdf) <= 120:
                raise ValueError
            text = []
            scans = 0
            for page in pdf:
                line = page.get_text().strip()
                if not line:
                    scans += 1
                    if scans > 4 or page.rect.get_area() > 2_000_000:
                        raise ValueError
                    line = ocr(page.get_pixmap(dpi=120).tobytes("png"))
                text.append(line)
                if sum(map(len, text)) > 500_000:
                    raise ValueError
            return "\n\n".join(text)
    if raw.startswith((b"\x89PNG", b"\xff\xd8", b"RIFF", b"BM")):
        return ocr(raw)
    return raw.decode("utf-8-sig")


def pdf_bundle(files, ranges):
    import pymupdf
    with pymupdf.open() as out:
        for raw in files:
            if not raw.startswith(b"%PDF-"):
                raise ValueError
            with pymupdf.open(stream=raw, filetype="pdf") as doc:
                if doc.needs_pass or not 1 <= len(doc) <= 250:
                    raise ValueError
                for token in (ranges or f"1-{len(doc)}").split(","):
                    if not re.fullmatch(r"\d{1,3}(-\d{1,3})?", token.strip()):
                        raise ValueError
                    ends = list(map(int, token.split("-")))
                    i, j = ends[0], ends[-1]
                    if not 1 <= i <= j <= len(doc) or len(out) + j - i + 1 > 250:
                        raise ValueError
                    out.insert_pdf(doc, from_page=i-1, to_page=j-1, links=False, annots=False, widgets=False)
        return out.tobytes(garbage=3)


def document(source, paper):
    from docx import Document
    from docx.shared import Mm
    from docx.oxml.ns import qn
    from markdown_it import MarkdownIt

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    sec = doc.sections[0]
    sec.page_width, sec.page_height = (Mm(297), Mm(420)) if paper == "A3" else (Mm(210), Mm(297))
    tokens = MarkdownIt("commonmark", {"html": False}).enable("table").parse(source)
    if len(tokens) > 12000:
        raise ValueError
    strong = em = False
    table = row = None
    bullets = []
    for token in tokens:
        t = token.type
        if t == "table_open":
            table = doc.add_table(rows=0, cols=0)
            table.style = "Table Grid"
        elif t == "table_close":
            table = row = None
        elif t == "tr_open":
            row, col = table.add_row(), 0
        elif t in ("th_open", "td_open"):
            if col >= len(table.columns):
                if col > 24:
                    raise ValueError
                table.add_column(Mm(25))
            cell = row.cells[col]
            col += 1
        elif t in ("bullet_list_open", "ordered_list_open"):
            bullets.append("List Number" if t.startswith("ordered") else "List Bullet")
        elif t in ("bullet_list_close", "ordered_list_close"):
            bullets.pop()
        elif t == "heading_open":
            para = doc.add_heading(level=int(token.tag[1:]))
        elif t == "paragraph_open":
            para = doc.add_paragraph(style=bullets[-1] if bullets else None)
        elif t in ("fence", "code_block"):
            doc.add_paragraph().add_run(token.content).font.name = "Consolas"
        elif t == "hr":
            doc.add_page_break()
        elif t == "inline":
            if table is not None:
                para = cell.paragraphs[0]
            for item in token.children or ():
                typ = item.type
                if typ.startswith("strong_"):
                    strong = typ.endswith("open")
                elif typ.startswith("em_"):
                    em = typ.endswith("open")
                elif typ == "image":
                    match = re.fullmatch(r"data:image/(?:png|jpeg);base64,([A-Za-z0-9+/=]+)", item.attrGet("src") or "")
                    if match and len(match[1]) < 2500000:
                        para.add_run().add_picture(BytesIO(base64.b64decode(match[1])), width=Mm(95))
                    else:
                        para.add_run("[" + (item.content or "图片") + "]")
                elif typ in ("softbreak", "hardbreak"):
                    para.add_run().add_break()
                elif typ in ("text", "code_inline"):
                    run = para.add_run(item.content)
                    if strong:
                        run.bold = True
                    if em:
                        run.italic = True
                    if typ == "code_inline":
                        run.font.name = "Consolas"
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def slides():
    from pptx import Presentation
    deck = Presentation()
    for title, bullets in [
        ("课程项目答辩", "项目名称\n成员与分工 · 指导教师 · 日期"),
        ("问题与目标", "使用场景与痛点\n可复验的目标\n研究范围"),
        ("设计与实现", "核心方法与流程图\n关键取舍\n演示步骤"),
        ("实验结果", "样本来源与指标\n对照结果图表\n失败示例与局限"),
        ("总结与展望", "个人贡献\n下一步计划\n参考文献与致谢"),
    ]:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = bullets
    buf = BytesIO()
    deck.save(buf)
    return buf.getvalue()


def make_pdf(files, images):
    import pymupdf
    with pymupdf.open() as doc:
        if images:
            from PIL import Image, ImageOps
            for raw in files:
                with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as im:
                    if im.width * im.height > 12_000_000:
                        raise ValueError("图片过大")
                    im.thumbnail((2200, 2200))
                    rgb = ImageOps.exif_transpose(im).convert("RGBA")
                    canvas = Image.new("RGB", rgb.size, "white")
                    canvas.paste(rgb, mask=rgb.getchannel("A"))
                    stream = BytesIO()
                    canvas.save(stream, format="JPEG", quality=92)
                    w, h = (842, 595) if canvas.width > canvas.height else (595, 842)
                    page = doc.new_page(width=w, height=h)
                    page.insert_image(pymupdf.Rect(24, 24, w-24, h-24), stream=stream.getvalue())
        else:
            import textwrap
            text = files[0].decode("utf-8-sig")
            if not text.strip() or len(text) > 60000 or text.count("\n") > 4000:
                raise ValueError("文本过长或为空")
            lines = [line for para in text.splitlines()
                     for line in (textwrap.wrap(para, 41, replace_whitespace=False) or [""])]
            for i in range(0, len(lines), 36):
                page = doc.new_page(width=595, height=842)
                page.insert_text((48, 60), "\n".join(lines[i:i+36]), fontname="china-s",
                                 fontsize=12, lineheight=1.7)
        return doc.tobytes(deflate=True)
