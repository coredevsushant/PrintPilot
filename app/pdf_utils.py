import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
OFFICE_EXTS = {".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".txt"}
SUPPORTED_EXTS = {".pdf"} | IMAGE_EXTS | OFFICE_EXTS

# A4 dimensions at 150 DPI
A4_PORTRAIT_PX = (1240, 1754)
A4_LANDSCAPE_PX = (1754, 1240)


def fit_image_to_a4_pdf(input_path: Path, output_pdf_path: Path) -> int:
    """
    Applies phone EXIF rotation and fits image cleanly onto an A4 Portrait or Landscape canvas.
    """
    with Image.open(input_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img).convert("RGB")
        canvas_size = A4_LANDSCAPE_PX if img.width > img.height else A4_PORTRAIT_PX
        margin = 60
        max_w = canvas_size[0] - 2 * margin
        max_h = canvas_size[1] - 2 * margin

        img_copy = img.copy()
        img_copy.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)

        canvas = Image.new("RGB", canvas_size, (255, 255, 255))
        x = (canvas_size[0] - img_copy.width) // 2
        y = (canvas_size[1] - img_copy.height) // 2
        canvas.paste(img_copy, (x, y))
        canvas.save(output_pdf_path, "PDF", resolution=150.0)
    return 1


def convert_office_to_pdf(input_path: Path, output_pdf_path: Path) -> int:
    """
    Converts .docx/.doc/.pptx/.ppt/.xlsx/.xls/.txt to PDF using LibreOffice Headless.
    """
    lo_bin = shutil.which("libreoffice") or shutil.which("soffice")
    if not lo_bin:
        raise ValueError(
            f"{input_path.suffix.upper()} requires LibreOffice installed on the server. Please convert to PDF and re-upload."
        )

    with tempfile.TemporaryDirectory(prefix="lo_xerox_") as tmpdir:
        profile_dir = Path(tmpdir) / "profile"
        cmd = [
            lo_bin,
            f"-env:UserInstallation=file://{profile_dir}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            tmpdir,
            str(input_path),
        ]
        env = {**os.environ, "HOME": tmpdir, "TMPDIR": tmpdir}
        subprocess.run(cmd, check=True, timeout=45, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        generated = Path(tmpdir) / f"{input_path.stem}.pdf"
        if not generated.exists():
            raise ValueError(f"Could not convert {input_path.name} to PDF.")
        output_pdf_path.write_bytes(generated.read_bytes())

    reader = PdfReader(str(output_pdf_path))
    return max(1, len(reader.pages))


def normalize_uploaded_file(input_path: Path, output_pdf_path: Path) -> Dict[str, object]:
    """
    Normalizes PDF, Image, or Office file into a print-ready PDF.
    Handles encrypted/password-protected PDFs gracefully without crashing.
    """
    suffix = input_path.suffix.lower()
    if suffix not in SUPPORTED_EXTS:
        raise ValueError(
            f"'{suffix or 'unknown'}' files cannot be printed. Supported: PDF, JPG, PNG, Word, PPT, Excel."
        )

    if suffix == ".pdf":
        if input_path.resolve() != output_pdf_path.resolve():
            output_pdf_path.write_bytes(input_path.read_bytes())
        reader = PdfReader(str(output_pdf_path))
        if reader.is_encrypted:
            return {"page_count": 0, "is_locked": True, "source_type": "pdf"}
        return {"page_count": max(1, len(reader.pages)), "is_locked": False, "source_type": "pdf"}

    if suffix in IMAGE_EXTS:
        pages = fit_image_to_a4_pdf(input_path, output_pdf_path)
        return {"page_count": pages, "is_locked": False, "source_type": "image"}

    pages = convert_office_to_pdf(input_path, output_pdf_path)
    return {"page_count": pages, "is_locked": False, "source_type": "office"}


def unlock_pdf_file(pdf_path: Path, password: str) -> int:
    """
    Decrypts a password-protected PDF in place (never stores password) and returns page count.
    """
    reader = PdfReader(str(pdf_path))
    if not reader.is_encrypted:
        return max(1, len(reader.pages))

    result = reader.decrypt(password)
    if result == 0:
        raise ValueError("Incorrect PDF password. Please check and try again.")

    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    tmp_out = pdf_path.with_suffix(".unlocked.pdf")
    with open(tmp_out, "wb") as f:
        writer.write(f)
    tmp_out.replace(pdf_path)
    return max(1, len(writer.pages))


def combine_two_pdfs_to_id_card(pdf_a: Path, pdf_b: Path, output_pdf: Path) -> int:
    """
    Combines page 1 of two single-page files (e.g. Aadhaar Front + Back) onto ONE A4 sheet.
    Uses pypdfium2 if available for crisp raster composition, or falls back to side-by-side PDF merge.
    """
    try:
        import pypdfium2 as pdfium

        def render_p1(p: Path) -> Image.Image:
            doc = pdfium.PdfDocument(str(p))
            img = doc[0].render(scale=2.0).to_pil().convert("RGB")
            doc.close()
            return img

        img1 = render_p1(pdf_a)
        img2 = render_p1(pdf_b)
        canvas = Image.new("RGB", A4_PORTRAIT_PX, (255, 255, 255))
        box_w, box_h = A4_PORTRAIT_PX[0] - 120, (A4_PORTRAIT_PX[1] - 180) // 2

        for idx, im in enumerate((img1, img2)):
            im.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
            x = (A4_PORTRAIT_PX[0] - im.width) // 2
            y = 60 + idx * (box_h + 60) + (box_h - im.height) // 2
            canvas.paste(im, (x, y))

        canvas.save(output_pdf, "PDF", resolution=150.0)
        return 1
    except Exception:
        # Lightweight pure-pypdf fallback: stack page 1 of both onto a single A4 page
        from pypdf import Transformation

        r1 = PdfReader(str(pdf_a))
        r2 = PdfReader(str(pdf_b))
        writer = PdfWriter()
        dest = writer.add_blank_page(width=595, height=842)
        p1 = r1.pages[0]
        p2 = r2.pages[0]
        s1 = min(540 / float(p1.mediabox.width), 390 / float(p1.mediabox.height))
        s2 = min(540 / float(p2.mediabox.width), 390 / float(p2.mediabox.height))
        dest.merge_transformed_page(p1, Transformation().scale(s1, s1).translate(27, 430))
        dest.merge_transformed_page(p2, Transformation().scale(s2, s2).translate(27, 25))
        with open(output_pdf, "wb") as f:
            writer.write(f)
        return 1


def parse_selected_pages(spec: str, total_pages: int) -> List[int]:
    clean = (spec or "ALL").strip().upper()
    if clean == "ALL" or not clean:
        return list(range(1, total_pages + 1))

    pages = set()
    for part in clean.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            start = max(1, int(bounds[0].strip()))
            end = min(total_pages, int(bounds[1].strip()))
            for p in range(start, end + 1):
                pages.add(p)
        else:
            p = int(part)
            if 1 <= p <= total_pages:
                pages.add(p)

    return sorted(pages) if pages else list(range(1, total_pages + 1))


def extract_subset_pdf(
    source_pdf: Path, target_pdf: Path, page_spec: str, rotation_deg: int = 0
) -> Tuple[int, List[int]]:
    """
    Writes a new PDF containing only the selected pages with optional 90/180/270 rotation applied.
    """
    reader = PdfReader(str(source_pdf))
    total = len(reader.pages)
    selected = parse_selected_pages(page_spec, total)

    writer = PdfWriter()
    rot = int(rotation_deg or 0) % 360
    for page_num in selected:
        page = reader.pages[page_num - 1]
        if rot:
            page.rotate(rot)
        writer.add_page(page)

    with open(target_pdf, "wb") as f:
        writer.write(f)

    return len(selected), selected
