"""Document (PDF) accessibility checks.

SEBI's July 2025 circular expects accessible investor documents (e.g. tagged
PDFs with logical structure and alt text). Many Indian financial sites publish
key documents (KYC forms, scheme documents, annual reports) only as PDFs.

What we can check automatically (pypdf, no OCR):
  DOC-TAGGED   PDF has a structure tree (StructTreeRoot) and MarkInfo/Marked = true
               -> without tags a screen reader cannot know reading order,
                  headings or tables (WCAG 1.3.1).
  DOC-TEXT     PDF contains extractable text. A scanned image-only PDF is
               completely silent for a screen reader (WCAG 1.1.1).
  DOC-LANG     Document language set (/Lang) (WCAG 3.1.1).
  DOC-TITLE    Document title in metadata (WCAG 2.4.2).

What we cannot check automatically: whether tags are *correct*, alt text
quality, reading order. These are reported as limitations, never as passes.
"""
from __future__ import annotations

import io
import re

from . import config, pagejs
from .models import Finding


_PLACEHOLDER_TITLES = re.compile(
    r"^(untitled|title|document\d*|new document|microsoft word - .*|.*\.(docx?|xlsx?|pptx?|pdf|odt|rtf))$",
    re.IGNORECASE)


def _placeholder_title(t: str) -> bool:
    """Auto-generated titles ("untitled", "Microsoft Word - form.docx") are as bad as none."""
    return not t or bool(_PLACEHOLDER_TITLES.match(t.strip()))


def analyse_pdf(data: bytes) -> dict:
    """Pure function: PDF bytes -> facts. Never raises on a bad PDF."""
    from pypdf import PdfReader
    facts = {"ok": True, "error": "", "pages": 0, "tagged": False, "marked": False,
             "has_text": False, "lang": "", "title": "", "encrypted": False,
             "text_pages_checked": 0, "text_errors": 0}   # errors: pages whose text extraction raised
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        facts["encrypted"] = bool(reader.is_encrypted)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                facts.update(ok=False, error="encrypted")
                return facts
        root = reader.trailer["/Root"]
        facts["pages"] = len(reader.pages)
        facts["tagged"] = "/StructTreeRoot" in root
        mi = root.get("/MarkInfo")
        if mi is not None:
            mi = mi.get_object()
            facts["marked"] = bool(mi.get("/Marked", False))
        lang = root.get("/Lang")
        facts["lang"] = str(lang) if lang else ""
        meta = reader.metadata
        title = str(meta.title).strip() if meta and meta.title else ""
        facts["title"] = "" if _placeholder_title(title) else title
        for p in reader.pages[:config.PDF_TEXT_PAGES]:
            facts["text_pages_checked"] += 1
            try:
                if (p.extract_text() or "").strip():
                    facts["has_text"] = True
                    break
            except Exception:
                facts["text_errors"] += 1   # our reader failed: not evidence that the page is a scan
                continue
    except Exception as e:
        facts.update(ok=False, error=f"{type(e).__name__}: {e}"[:200])
    return facts


def findings_for_pdf(facts: dict, pdf_url: str, link_selector: str = "") -> list[Finding]:
    f: list[Finding] = []
    if not facts.get("ok"):
        return f
    snippet = f'<a href="{pdf_url}">PDF, {facts["pages"]} page(s)</a>'
    if not facts["has_text"] and facts.get("text_errors"):
        # extraction failed: we cannot tell a scan from a PDF our reader could not parse, so a human decides
        f.append(Finding("DOC-TEXT", "document", "needs_review", "critical", pdf_url, link_selector, snippet,
                         f"Text could not be read from {facts['text_errors']} of {facts['text_pages_checked']} "
                         "checked pages; check whether this PDF is scanned.",
                         ["1.1.1"], "https://www.w3.org/WAI/WCAG21/Techniques/pdf/PDF7"))
    elif not facts["has_text"]:
        f.append(Finding("DOC-TEXT", "document", "violation", "critical", pdf_url, link_selector, snippet,
                         "PDF has no extractable text (likely a scanned image). A screen reader reads nothing.",
                         ["1.1.1"], "https://www.w3.org/WAI/WCAG21/Techniques/pdf/PDF7"))
    if not (facts["tagged"] and facts["marked"]):
        f.append(Finding("DOC-TAGGED", "document", "violation", "serious", pdf_url, link_selector, snippet,
                         "PDF is not tagged (no structure tree). Headings, lists, tables and reading order are lost for screen-reader users.",
                         ["1.3.1"], "https://www.w3.org/WAI/WCAG21/Techniques/pdf/PDF9"))
    if not facts["lang"]:
        f.append(Finding("DOC-LANG", "document", "violation", "moderate", pdf_url, link_selector, snippet,
                         "PDF does not declare its language, so text may be read with the wrong voice.",
                         ["3.1.1"], "https://www.w3.org/WAI/WCAG21/Techniques/pdf/PDF16"))
    if not facts["title"]:
        f.append(Finding("DOC-TITLE", "document", "advisory", "minor", pdf_url, link_selector, snippet,
                         "PDF has no title in its metadata; screen readers announce the file name instead.",
                         ["2.4.2"], "https://www.w3.org/WAI/WCAG21/Techniques/pdf/PDF18"))
    return f


def pdf_links(page, limit: int = 5) -> list[dict]:
    """Same-site PDF links on the page (first `limit`)."""
    return pagejs.evaluate(
        page,
        """(limit) => Array.from(document.querySelectorAll('a[href]'))
             .map(a => ({href: a.href, text: (a.textContent||'').trim().slice(0,80)}))
             .filter(l => /\\.pdf(\\?|#|$)/i.test(l.href))
             .slice(0, limit)""", limit)
