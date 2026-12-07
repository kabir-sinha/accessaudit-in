"""Regenerate the three demo PDFs (needs dev extras: reportlab, pikepdf, Pillow).

untagged.pdf  text, no tags, no language, no title         -> DOC-TAGGED, DOC-LANG, DOC-TITLE(advisory)
scanned.pdf   image only (simulates a scanned form)         -> DOC-TEXT, DOC-TAGGED, DOC-LANG
tagged.pdf    text + StructTreeRoot + MarkInfo + Lang + Title -> nothing flagged
              (minimal structure for testing detection; NOT an example of good tagging)

The files carry no creation or modification date and a fixed file ID (ReportLab's invariant mode, then the date
fields removed), so regenerating them gives the same bytes and no file records when or where it was made.
"""
from pathlib import Path

import pikepdf
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

out = Path(__file__).resolve().parents[1] / "accessaudit" / "demo_site" / "docs"
out.mkdir(parents=True, exist_ok=True)


def text_pdf(path: Path, title: str | None):
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    if title:
        c.setTitle(title)
    c.drawString(72, 770, "Demo Bank - Account opening form")
    c.drawString(72, 750, "Name: ______________________   PAN: __________")
    c.save()


text_pdf(out / "untagged.pdf", None)

img = Image.new("RGB", (800, 300), (255, 255, 255))
ImageDraw.Draw(img).text((20, 20), "KYC DECLARATION (scanned)", fill=(0, 0, 0))
img_path = out / "_scan.png"
img.save(img_path)
c = canvas.Canvas(str(out / "scanned.pdf"), pagesize=A4, invariant=1)
c.drawImage(str(img_path), 50, 500, width=500, height=190)
c.save()
img_path.unlink()

text_pdf(out / "_tmp.pdf", "Account opening form")
with pikepdf.open(out / "_tmp.pdf") as pdf:
    pdf.Root.MarkInfo = pikepdf.Dictionary(Marked=True)
    pdf.Root.Lang = pikepdf.String("en-IN")
    pdf.Root.StructTreeRoot = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.StructTreeRoot))
    pdf.save(out / "tagged.pdf")
(out / "_tmp.pdf").unlink()
for name in ("untagged.pdf", "scanned.pdf", "tagged.pdf"):
    with pikepdf.open(out / name, allow_overwriting_input=True) as pdf:
        for key in ("/CreationDate", "/ModDate"):
            if key in pdf.docinfo:
                del pdf.docinfo[key]
        pdf.save(out / name, deterministic_id=True)
print("wrote", sorted(p.name for p in out.glob("*.pdf")))
