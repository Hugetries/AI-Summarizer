"""
document_reader.py – reads the TEXT out of lecture slides and documents
=========================================================================
  .pptx  PowerPoint slides  -> one group of lines per slide  ("Slide 12")
  .pdf   PDF files          -> one group of lines per page   ("Page 3")
  .docx  Word documents     -> one group per heading/part    ("Part 4")

The result looks just like a Whisper transcript: a list of (number, text)
pairs. So the same summary, topics and flashcards code works on it – the
"time" is simply the slide / page / part number instead of seconds.

No AI here either: the files already contain the text, we just take it out.
Old formats (.ppt, .doc) must first be saved as .pptx/.docx (or PDF) in
PowerPoint/Word, because they are a closed binary format.
"""

import re
from pathlib import Path

DOCUMENT_TYPES = {".pptx": "Slide", ".pdf": "Page", ".docx": "Part"}
OLD_TYPES = {".ppt": "PowerPoint", ".doc": "Word"}


class DocumentProblem(Exception):
    """A clear message for you, e.g. 'this PDF is a scan'."""


def is_document(file_name):
    suffix = Path(file_name).suffix.lower()
    return suffix in DOCUMENT_TYPES or suffix in OLD_TYPES


def read_document(path):
    """Returns (unit, pieces) – unit is "Slide"/"Page"/"Part", pieces is [(number, line)]."""
    suffix = Path(path).suffix.lower()
    if suffix in OLD_TYPES:
        raise DocumentProblem(f"Old {OLD_TYPES[suffix]} files ({suffix}) can't be read. Open it in "
                              f"{OLD_TYPES[suffix]} and use Save As → {suffix}x (or PDF), then upload that.")
    if suffix == ".pptx":
        pieces = read_slides(path)
    elif suffix == ".pdf":
        pieces = read_pdf(path)
    elif suffix == ".docx":
        pieces = read_word(path)
    else:
        raise DocumentProblem("Only .pptx, .pdf and .docx files can be read.")

    pieces = join_titles([(number, text.strip()) for number, text in pieces if useful_line(text)])
    pieces = [(number, finish_line(text)) for number, text in pieces]
    if not pieces:
        raise DocumentProblem("No text found in this file. If it's a scanned PDF (pictures of pages), "
                              "there's no text inside it to read.")
    return DOCUMENT_TYPES[suffix], pieces


# ---- PowerPoint ---------------------------------------------------------------

def read_slides(path):
    from pptx import Presentation
    pieces = []
    for number, slide in enumerate(Presentation(str(path)).slides, start=1):
        title, lines = "", []
        for shape in slide.shapes:
            if not shape.has_text_frame:
                if getattr(shape, "has_table", False) and shape.has_table:
                    for row in shape.table.rows:            # tables: one line per row
                        cells = [c.text.strip() for c in row.cells if c.text.strip()]
                        if cells:
                            lines.append(" – ".join(cells))
                continue
            text_lines = [p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip()]
            if shape == slide.shapes.title and text_lines:
                title = " ".join(text_lines)
            else:
                lines += text_lines
        # The lecturer's speaker notes are often the best explanation
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            lines += [line.strip() for line in notes.split("\n") if line.strip()]
        pieces += slide_lines(number, title, lines)
    return pieces


def slide_lines(number, title, lines):
    return ([(number, title)] if title else []) + [(number, line) for line in lines]


def join_titles(pieces):
    """
    Slides often look like:   Program
                              • A group of related projects managed together
    The definition only makes sense with the title, so that line becomes
    "Program: A group of related projects..." – which becomes a flashcard.
    Works for slides, PDF pages and Word headings (the title is the first line).
    """
    result = []
    for i, (number, text) in enumerate(pieces):
        if i > 0:
            previous_number, previous = pieces[i - 1]
            is_title = (previous_number == number and (i == 1 or pieces[i - 2][0] != number)
                        and len(previous.split()) <= 4 and not previous.endswith((".", ":")))
            clean = re.sub(r"^([•▪●◦\-–*]|\d+[.)])\s*", "", text)
            if is_title and re.match(r"(a|an|is|are|refers to|means)\b", clean, re.IGNORECASE):
                text = f"{previous}: {clean}"
        result.append((number, text))
    return result


# ---- PDF ----------------------------------------------------------------------

def read_pdf(path):
    from pypdf import PdfReader
    pieces = []
    for number, page in enumerate(PdfReader(str(path)).pages, start=1):
        text = page.extract_text() or ""
        # PDFs break lines at the edge of the page. Join lines that continue a
        # sentence; keep lines that look like bullets/headings separate.
        lines, current = [], ""
        for raw in text.split("\n"):
            line = raw.strip()
            if not line:
                continue
            starts_new = re.match(r"([•▪●◦\-–*]|\d+[.)])\s", line) or line[0].isupper() and current.endswith((".", ":", "?", "!"))
            if current and not starts_new and not current.endswith((".", "?", "!")) and len(current.split()) < 60:
                current += " " + line
            else:
                if current:
                    lines.append(current)
                current = line
        if current:
            lines.append(current)
        pieces += [(number, line) for line in lines]
    return pieces


# ---- Word -----------------------------------------------------------------------

def read_word(path):
    """Word has no fixed pages, so a new 'Part' starts at each heading (or every 12 paragraphs)."""
    import docx
    document = docx.Document(str(path))
    pieces, part, since_heading = [], 1, 0
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        is_heading = paragraph.style is not None and paragraph.style.name.lower().startswith(("heading", "title"))
        if (is_heading and pieces) or since_heading >= 12:
            part += 1
            since_heading = 0
        pieces.append((part, text))
        since_heading += 1
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                pieces.append((part, " – ".join(cells)))
    return pieces


# ---- Clean-up -------------------------------------------------------------------

def useful_line(text):
    """Skip page numbers, '© 2017 Cengage', lone symbols..."""
    text = text.strip()
    if len(text) < 3 or re.fullmatch(r"[\d\s./|–-]+", text):
        return False
    if re.match(r"(©|copyright\b|page \d+|slide \d+)", text, re.IGNORECASE):
        return False
    return True


def finish_line(text):
    """Remove bullet symbols and end each line with a full stop, so every bullet
    counts as its own sentence (otherwise bullets would be glued together)."""
    text = re.sub(r"^([•▪●◦\-–*]|\d+[.)])\s*", "", text.strip())
    text = re.sub(r"\s+", " ", text)
    return text if text[-1:] in ".!?:" else text + "."
