"""
Converts an uploaded "unstructured file" into markdown *chunks* for storage,
each no bigger than roughly one page.

PDFs are routed through the existing pdf_to_docx_pipeline (born-digital text
extraction, local OCR or vision-LLM, handwriting detection) - this module
renders that pipeline's content items as one chunk per PDF page instead of
a .docx, carrying an OCR confidence score and a human-review flag per chunk.
Plain text/markdown and .docx files have no OCR step, so they're chunked by
a rough character budget instead, with confidence left unset (nothing was
guessed) and needs_review always False.

Every chunk is a dict: {"page_number", "markdown", "confidence", "needs_review",
"flagged_snippets"}. `confidence` is 0-100 or None (not applicable - native
text, no OCR involved). `flagged_snippets` is the list of exact substrings
within `markdown` that dragged `confidence` below 100 (or represent content
that wasn't transcribed at all) - the review UI highlights them so a human
knows exactly what to double-check instead of re-reading the whole page.
Always [] for plain text/markdown/.docx, which have nothing to guess.

Images, handwriting, and low-confidence OCR regions are never sent through
text extraction - each is saved as a real .jpg file under data/images/ and
referenced from the markdown as `![alt](/images/<hash>.jpg)`, in reading
order, so the actual picture is right there to look at (in any read-only
view, and as a short link rather than a wall of text in the editable
review textarea) instead of a "see the original document" placeholder
note. Saved once per distinct image (named by a hash of its original
bytes) - re-encountering the same image, e.g. from a re-upload, reuses the
existing file rather than writing a duplicate."""
import hashlib
import os
import re
import sys
import tempfile

import cv2
import numpy as np
import pymupdf as fitz

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PIPELINE_DIR = os.path.join(_REPO_ROOT, "pdf_to_docx_pipeline")
if _PIPELINE_DIR not in sys.path:
    sys.path.insert(0, _PIPELINE_DIR)

from pipeline import extract as pdf_extract  # noqa: E402
from pipeline import ocr as pdf_ocr  # noqa: E402
from pipeline import text_lines  # noqa: E402
from pipeline.main import build_doc_items  # noqa: E402
from pipeline.main_vision import build_doc_items_vision  # noqa: E402

SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".txt", ".md")

# A chunk's average OCR/transcription confidence below this triggers
# needs_review, on top of any handwriting/uncertain region flagged outright.
CONFIDENCE_REVIEW_THRESHOLD = 75.0

# Rough per-chunk size cap for non-paginated sources (.txt/.md/.docx), where
# "one page" isn't a concept the file format gives us - chosen to read like
# a page of prose, not to hit any hard limit.
PLAIN_TEXT_CHUNK_CHARS = 3000

# Valid range for the vision engine's `dpi` option (see pdf_to_markdown_vision)
# - below 100 renders text too small to be worth sending to the model at
# all; above 600 balloons the per-page image payload (and token cost) for
# a resolution no current vision-LLM meaningfully benefits from.
VISION_DPI_MIN = 100
VISION_DPI_MAX = 600
VISION_DPI_DEFAULT = 200

# Same class of artifact pipeline.assemble strips before writing .docx (stray
# control characters, e.g. from a font missing a glyph during PDF text
# extraction) - needs stripping here too since this is a second consumer of
# the same extracted text blocks.
_CONTROL_CHARS_RE = re.compile(
    "[" + "".join(chr(c) for c in range(0x00, 0x20) if c not in (0x09, 0x0A, 0x0D)) + "]"
)


def _clean(text: str) -> str:
    return _CONTROL_CHARS_RE.sub("", text)


_IMAGE_ALT_TEXT = {
    "image": "image",
    "handwriting": "handwriting",
    "uncertain": "low-confidence region",
}
_FLAGGED_KINDS = ("image", "handwriting", "uncertain")
# Of the flagged kinds, only these represent content that genuinely couldn't
# be transcribed reliably - a plain photo isn't itself a review-worthy
# accuracy problem or worth flagging for extra scrutiny, just worth showing.
_REVIEW_TRIGGER_KINDS = ("handwriting", "uncertain")

# Where extracted images are saved as real .jpg files, and the URL path
# main.py serves them at (see its `/images` StaticFiles mount). A plain
# module attribute, not baked into the function below, so tests can point
# it at a throwaway directory via monkeypatch instead of writing into the
# real data/ directory.
IMAGES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "images"
)
IMAGES_URL_PREFIX = "/images"


def _save_image_as_jpg(image_bytes: bytes) -> str:
    """Decodes arbitrary image bytes (a PNG crop, a natively-embedded JPEG
    or PNG from the PDF's own objects, ...) - format is sniffed from the
    bytes themselves, no extension needed - and saves a JPEG copy under
    IMAGES_DIR, named by a hash of the original bytes so re-encountering
    the same image (e.g. re-uploading the same book) reuses the existing
    file instead of writing a duplicate. Returns the URL path to reference
    it from markdown. Raises ValueError if the bytes aren't a decodable
    image."""
    digest = hashlib.sha256(image_bytes).hexdigest()[:24]
    filename = f"{digest}.jpg"
    os.makedirs(IMAGES_DIR, exist_ok=True)
    path = os.path.join(IMAGES_DIR, filename)
    if not os.path.exists(path):
        img = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Could not decode image bytes")
        cv2.imwrite(path, img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return f"{IMAGES_URL_PREFIX}/{filename}"


# The score given to a word the vision model listed as "unsure" (capped at
# its block's own score): low enough to be marked red for review.
UNSURE_CONFIDENCE = 50.0


def _unsure_phrases(value, text: str) -> list[str]:
    """The vision model's "unsure" list for a block (see vision_ocr.PROMPT),
    kept only where each entry really is a piece of the block's text - the
    review UI finds and marks them by exact match. Order kept, duplicates
    dropped; anything that isn't a non-empty string is ignored."""
    phrases = []
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, str):
            continue
        phrase = _clean(entry).strip()
        if phrase and phrase in text and phrase not in phrases:
            phrases.append(phrase)
    return phrases


def _phrase_box(text: str, phrase: str, line_boxes, block_box):
    """Where on the scan a doubtful `phrase` of a block's `text` sits: the
    box around the line(s) it falls on (see pipeline/text_lines.py), placed
    by where the phrase comes in the text - not the whole paragraph, which
    on a book page is most of the page. The block's box when its lines
    aren't known."""
    boxes = [b for b in (line_boxes or []) if b and len(b) == 4]
    start = text.find(phrase)
    if not boxes or start < 0 or not text:
        return block_box
    covering = text_lines.line_for_span(boxes, start / len(text), (start + len(phrase)) / len(text))
    return [min(b[0] for b in covering), min(b[1] for b in covering),
            max(b[2] for b in covering), max(b[3] for b in covering)]


def _exact_boxes(value) -> list[list[float]]:
    """The boxes a doubtful phrase was placed at, letter by letter (see
    pipeline/word_boxes.py): page fractions, one per line it runs over. []
    for anything else, which leaves the phrase to _phrase_box."""
    boxes = []
    for box in value if isinstance(value, list) else []:
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            return []
        try:
            box = [float(v) for v in box]
        except (TypeError, ValueError):
            return []
        if not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
            return []
        boxes.append(box)
    return boxes


def _as_confidence(value) -> float | None:
    """A per-span score as a number in 0-100, or None. The vision engine's
    score is whatever the model wrote into its JSON, so a string, a 0-1
    fraction, or an out-of-range number must not break a page."""
    if value is None or isinstance(value, bool):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if score != score:  # NaN
        return None
    if 0 < score <= 1:
        score *= 100  # a model that answered as a fraction
    return round(min(100.0, max(0.0, score)), 1)


# How the vision engine labels its reading of handwriting (pipeline/main_vision.py).
_DRAFT_LABEL = "(draft transcription)"


def _merge_transcribed_handwriting(doc_items: list[dict]) -> list[dict]:
    """The vision engine gives handwriting it could read as two items: the
    crop of the handwriting, then its reading labelled "(draft
    transcription)". The reviewer checks the reading against the scan right
    beside it, so the crop and the label were only clutter - two lines per
    block to delete by hand, and a picture plus a label in every Word export
    (a tester's report). Only the reading is kept, as plain text; a crop
    stays where nothing could be read. The page is still flagged for review,
    as for any handwriting (the "handwriting_read" marker counts as one)."""
    merged = []
    for item in doc_items:
        previous = merged[-1] if merged else None
        text = item.get("text") if item["kind"] == "text" else None
        if (previous is not None and previous["kind"] == "handwriting"
                and isinstance(text, str) and text.startswith(_DRAFT_LABEL)):
            merged[-1] = {"kind": "handwriting_read"}
            merged.append({**item, "text": text[len(_DRAFT_LABEL):].strip(), "handwritten": True})
        else:
            merged.append(item)
    return merged


# A crop of handwriting (see _IMAGE_ALT_TEXT), on a block of its own. Only
# handwriting: the vision engine never follows a low-confidence region with
# a "(draft transcription)", so such a region before one is a different,
# never-typed-in part of the page and must stay.
_UNREAD_IMAGE_BLOCK_RE = re.compile(r"^!\[handwriting\]\(/images/[^)\s]+\)$")
_DRAFT_LABEL_RE = re.compile(r"^\(draft transcription\)[ \t]*", re.MULTILINE)


def without_review_clutter(markdown: str) -> str:
    """A stored page as it should leave the app (the Markdown and Word
    exports). Pages converted before _merge_transcribed_handwriting still
    carry each handwriting crop with its "(draft transcription)" below it:
    the crop goes where its reading follows, and the label goes. A crop with
    no reading after it stays - that part was never typed in, and dropping
    it would lose it silently."""
    blocks = (markdown or "").split("\n\n")
    kept = []
    for index, block in enumerate(blocks):
        following = next((b.strip() for b in blocks[index + 1:] if b.strip()), "")
        if _UNREAD_IMAGE_BLOCK_RE.match(block.strip()) and following.startswith(_DRAFT_LABEL):
            continue
        kept.append(_DRAFT_LABEL_RE.sub("", block))
    return "\n\n".join(kept)


def items_to_chunks(doc_items: list[dict]) -> list[dict]:
    """Turns one PDF's ordered content items into one chunk per page. Images,
    handwriting, and low-confidence OCR regions are embedded as real images
    (see module docstring) rather than transcribed or merely counted, each
    in its original reading-order position - except handwriting the vision
    engine did read, which is kept as its text (see
    _merge_transcribed_handwriting)."""
    doc_items = _merge_transcribed_handwriting(doc_items)
    chunks = []

    def fresh_state(page):
        return {"page": page, "lines": [], "confidences": [], "flagged_snippets": [],
                "confidence_spans": [], "has_unsure": False,
                "counts": {k: 0 for k in _FLAGGED_KINDS}}

    state = fresh_state(None)

    def flush():
        if state["page"] is None:
            return
        markdown = "\n\n".join(state["lines"]).strip() or "*[No extractable text on this page]*"
        confidences = state["confidences"]
        avg_confidence = round(sum(confidences) / len(confidences), 1) if confidences else None
        counts = state["counts"]
        needs_review = (
            any(counts[k] for k in _REVIEW_TRIGGER_KINDS)
            or (avg_confidence is not None and avg_confidence < CONFIDENCE_REVIEW_THRESHOLD)
            # the model itself named words it isn't sure it read correctly
            or state["has_unsure"]
        )
        chunks.append({
            "page_number": state["page"] + 1,
            "markdown": markdown,
            "confidence": avg_confidence,
            "needs_review": needs_review,
            "flagged_snippets": list(state["flagged_snippets"]),
            # Every OCR'd/transcribed span with the engine's own score for it
            # (0-100), plus the regions it couldn't read at all (score None,
            # kind "handwriting"/"uncertain"), each with `box` - where on the
            # page it sits, as fractions, or None - so the review UI can
            # colour the *weak parts* of a page and outline them on the scan,
            # rather than only report one average for the whole page. Text
            # lifted straight from the PDF's text layer (score 100) is left
            # out - there's nothing to doubt about it.
            "confidence_spans": list(state["confidence_spans"]),
        })

    for item in doc_items:
        kind = item["kind"]
        if kind == "heading":
            flush()
            state = fresh_state(item["page"])
        elif kind == "text":
            text = _clean(item["text"]).strip()
            confidence = _as_confidence(item.get("confidence"))
            line_parts = item.get("lines") or []
            if text:
                state["lines"].append(text)
                if line_parts:
                    # A paragraph rebuilt from OCR'd lines (pipeline/main.py):
                    # each line keeps its own score and place, so a reviewer
                    # still sees which line of the paragraph was the guess.
                    for part in line_parts:
                        part_text = _clean(part.get("text") or "").strip()
                        part_confidence = _as_confidence(part.get("confidence"))
                        if part_confidence is not None:
                            state["confidences"].append(part_confidence)
                        if part_text and part_text in text and part_confidence is not None \
                                and part_confidence < 100:
                            state["flagged_snippets"].append(part_text)
                            state["confidence_spans"].append(
                                {"text": part_text, "confidence": part_confidence, "kind": "text",
                                 "box": part.get("box")})
                else:
                    # confidence < 100 means it was OCR'd/guessed rather than
                    # lifted straight from the PDF's own text layer (which is
                    # always tagged 100 - see pipeline/main.py's build_doc_items)
                    # - exactly the text worth a human double-checking first.
                    guessed = confidence is not None and confidence < 100
                    if guessed:
                        state["flagged_snippets"].append(text)
                    unsure = _unsure_phrases(item.get("unsure"), text)
                    if unsure:
                        # The model named the exact words it isn't sure of
                        # (vision engine): mark just those, not the whole
                        # paragraph - one score for a paragraph says nothing
                        # about *where* to look. Counted whatever the block's
                        # own score says.
                        state["has_unsure"] = True
                        cap = confidence if confidence is not None else 100.0
                        located = item.get("unsure_boxes") if isinstance(item.get("unsure_boxes"), dict) else {}
                        for phrase in unsure:
                            if not guessed:
                                state["flagged_snippets"].append(phrase)
                            span = {"text": phrase, "confidence": min(cap, UNSURE_CONFIDENCE), "kind": "unsure"}
                            # Placed letter by letter on the scan (pipeline/
                            # word_boxes.py): one outline per line the phrase
                            # runs over. Else the line(s) it falls on.
                            boxes = _exact_boxes(located.get(phrase))
                            if boxes:
                                span["box"] = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                                               max(b[2] for b in boxes), max(b[3] for b in boxes)]
                                span["boxes"] = boxes
                            else:
                                span["box"] = _phrase_box(text, phrase, item.get("line_boxes"), item.get("box"))
                            state["confidence_spans"].append(span)
                    elif item.get("handwritten"):
                        # A handwriting reading with no doubtful words is still
                        # one part for the reviewer to compare with the scan
                        # (the review UI's "check" level, or low/mid on a weak
                        # score) - so the navigator stops on it, and settling it
                        # clears the page's review tick as the crop's part did.
                        state["confidence_spans"].append(
                            {"text": text, "confidence": confidence, "kind": "handwriting-read",
                             "box": item.get("box")})
                    elif guessed:
                        state["confidence_spans"].append(
                            {"text": text, "confidence": confidence, "kind": "text", "box": item.get("box")})
            if confidence is not None and not line_parts:
                state["confidences"].append(confidence)
        elif kind == "handwriting_read":
            state["counts"]["handwriting"] += 1  # read as text, but still worth a human check
        elif kind in _FLAGGED_KINDS:
            state["counts"][kind] += 1
            image_bytes = item.get("image_bytes")
            if image_bytes:
                try:
                    image_url = _save_image_as_jpg(image_bytes)
                except ValueError:
                    continue  # genuinely undecodable bytes - skip rather than break the page
                image_line = f"![{_IMAGE_ALT_TEXT[kind]}]({image_url})"
                state["lines"].append(image_line)
                if kind in _REVIEW_TRIGGER_KINDS:
                    state["flagged_snippets"].append(image_line)
                    # Couldn't be read at all - the image stands in for the
                    # text, and a human transcribes it. No score; `kind` says
                    # why, and the review UI marks it as unreadable.
                    state["confidence_spans"].append(
                        {"text": image_line, "confidence": None, "kind": kind, "box": item.get("box")})
    flush()
    return chunks


def _chunk_plain_text(text: str, max_chars: int = PLAIN_TEXT_CHUNK_CHARS) -> list[dict]:
    """Packs paragraphs into ~page-sized pieces for formats with no OCR step
    and no page concept of their own. Confidence is left unset (nothing was
    guessed - it's exactly what was in the file) and nothing is ever flagged
    for review."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    packed: list[str] = []
    current: list[str] = []
    current_len = 0
    for p in paragraphs:
        if current and current_len + len(p) > max_chars:
            packed.append("\n\n".join(current))
            current, current_len = [], 0
        current.append(p)
        current_len += len(p)
    if current:
        packed.append("\n\n".join(current))
    if not packed:
        packed = [text.strip() or "*[Empty file]*"]
    return [
        {"page_number": i + 1, "markdown": chunk, "confidence": None, "needs_review": False,
         "flagged_snippets": [], "confidence_spans": []}
        for i, chunk in enumerate(packed)
    ]


def get_pdf_page_count(pdf_path: str) -> int:
    doc = fitz.open(pdf_path)
    try:
        return doc.page_count
    finally:
        doc.close()


def extract_single_page_pdf(pdf_path: str, page_index: int) -> str:
    """Writes just `page_index` (0-indexed) of `pdf_path` out to a new temp
    single-page PDF and returns its path - caller deletes it when done.
    Lets the page-by-page review flow (backend/review.py) reuse the normal
    whole-PDF conversion functions above against exactly one page, instead
    of duplicating their OCR/extraction logic for a single-page case."""
    src = fitz.open(pdf_path)
    sub = fitz.open()
    sub.insert_pdf(src, from_page=page_index, to_page=page_index)
    fd, tmp_path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    sub.save(tmp_path)
    sub.close()
    src.close()
    return tmp_path


def render_page_preview(pdf_path: str, page_index: int, dpi: int = 150) -> bytes:
    """Renders one page as PNG bytes for on-screen display in the review UI -
    independent of, and lower-resolution than, whatever DPI the OCR engine
    itself uses internally for scanned pages."""
    return pdf_extract.render_page_for_ocr(pdf_path, page_index, dpi=dpi)


def _lines_kept(chunks: list[dict], doc_items: list[dict]) -> list[dict]:
    """Marks the scanned pages - read by OCR or a vision model since they keep
    the page's printed lines (2026-12-09): the book's outputs join those lines
    back into paragraphs (page_text.py). A page from before - one paragraph a
    line already - a text file, or a page whose text came straight from the
    PDF's own text layer (its rows kept as they are, line-end spaces already
    stripped by extract_pdf) keeps its line breaks as they are.

    A scanned page's text items carry the `box` they were read from on the
    scan (pipeline/main.py, main_vision.py); text-layer items never do."""
    scanned, page = set(), None
    for item in doc_items:
        if item["kind"] == "heading":
            page = item["page"]
        elif item["kind"] == "text" and "box" in item and page is not None:
            scanned.add(page + 1)
    for chunk in chunks:
        chunk["lines_kept"] = chunk["page_number"] in scanned
    return chunks


def pdf_to_markdown(pdf_path: str, langs: str = None, progress=None) -> list[dict]:
    """`progress`, if given, is called as progress(page_number, total_pages)
    (0-indexed) as each page starts processing - see
    pipeline.main.build_doc_items.

    A scanned paragraph keeps the page's own line breaks, so a reviewer can
    check the text beside the scan line by line (the vision models are asked
    for the same - see pipeline/vision_ocr.PROMPT). The book's outputs join
    the lines back into paragraphs - see page_text.py."""
    doc_items, _ = build_doc_items(pdf_path, langs=langs or pdf_ocr.DEFAULT_LANGS, progress=progress,
                                   keep_lines=True)
    return _lines_kept(items_to_chunks(doc_items), doc_items)


def pdf_to_markdown_vision(pdf_path: str, provider: str = None, model: str = None,
                            api_key: str = None, dpi: int = VISION_DPI_DEFAULT, progress=None) -> list[dict]:
    """Same as pdf_to_markdown, but scanned pages go through a vision-LLM
    (Claude, GPT or Grok, see pipeline/vision_ocr.py) instead of local
    Tesseract - better at messy real-world scans and non-Latin scripts, at
    the cost of a per-page API call. Needs an API key matching `provider`,
    either passed as `api_key` (e.g. typed into the frontend, browser-side
    only) or via ANTHROPIC_API_KEY/OPENAI_API_KEY in the backend's
    environment. Confidence per chunk is the model's own self-reported
    estimate, not a calibrated metric like Tesseract's - treat it as a rough
    signal. `dpi` controls the resolution of the page image actually sent to
    the model (independent of render_page_preview's fixed 150 DPI on-screen
    preview) - denser/smaller handwriting can benefit from a higher value
    than the 200 default at the cost of a larger image payload per call.
    `progress`, if given, is called as progress(page_number,
    total_pages) (0-indexed) as each page starts processing."""
    doc_items, _ = build_doc_items_vision(
        pdf_path, provider=provider, model=model, api_key=api_key, dpi=dpi, progress=progress)
    return _lines_kept(items_to_chunks(doc_items), doc_items)


def docx_to_markdown(docx_path: str) -> list[dict]:
    from docx import Document

    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(docx_path)
    # Walks the body in document order rather than `doc.paragraphs`, which
    # skips tables entirely - a file whose content was all in a table used
    # to import as "*[Empty file]*".
    parts: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            text = Paragraph(child, doc).text.strip()
            if text:
                parts.append(text)
        elif child.tag.endswith("}tbl"):
            table_md = _docx_table_to_markdown(Table(child, doc))
            if table_md:
                parts.append(table_md)
    pictures = len(doc.inline_shapes)
    if pictures:
        # Not extracted (yet) - said outright instead of silently dropped.
        parts.append(f"*[{pictures} embedded image(s) in the original file were not imported]*")
    return _chunk_plain_text("\n\n".join(parts))


def _docx_table_to_markdown(table) -> str:
    """A Word table as a markdown pipe table (first row as the header).
    A merged cell repeats in python-docx's row.cells; consecutive repeats
    are collapsed so its text appears once."""
    rows = []
    for row in table.rows:
        cells, previous = [], None
        for cell in row.cells:
            if previous is not None and cell._tc is previous:
                continue
            previous = cell._tc
            cells.append(" ".join(cell.text.split()).replace("|", "\\|"))
        rows.append(cells)
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(r) + " |" for r in rows]
    lines.insert(1, "| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def text_to_markdown(text_path: str) -> list[dict]:
    with open(text_path, "r", encoding="utf-8", errors="replace") as f:
        return _chunk_plain_text(f.read())


def convert_to_markdown(file_path: str, filename: str, engine: str = "classical",
                         provider: str = None, model: str = None, api_key: str = None,
                         dpi: int = VISION_DPI_DEFAULT, progress=None) -> list[dict]:
    """`engine`: "classical" (default, free, local Tesseract) or "vision"
    (per-page LLM call via `provider`/`model`/`api_key` - see
    pdf_to_markdown_vision). `dpi` only applies to the vision engine -
    see pdf_to_markdown_vision - and must fall within
    [VISION_DPI_MIN, VISION_DPI_MAX]. Only affects PDFs; other file types
    have nothing to digitise. `progress`, if given, is called as
    progress(page_number, total_pages) per PDF page (ignored for other file
    types, which have no per-page OCR step to report on). Returns a list of
    chunk dicts, each no bigger than roughly one page."""
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".pdf":
        if engine == "vision":
            if not (VISION_DPI_MIN <= dpi <= VISION_DPI_MAX):
                raise ValueError(f"dpi must be between {VISION_DPI_MIN} and {VISION_DPI_MAX}, got {dpi}")
            return pdf_to_markdown_vision(
                file_path, provider=provider, model=model, api_key=api_key, dpi=dpi, progress=progress)
        if engine != "classical":
            raise ValueError(f"Unknown conversion engine {engine!r} - expected 'classical' or 'vision'")
        return pdf_to_markdown(file_path, progress=progress)
    if ext == ".docx":
        return docx_to_markdown(file_path)
    if ext in (".txt", ".md"):
        return text_to_markdown(file_path)
    raise ValueError(f"Unsupported file type: {ext or '(none)'}")
