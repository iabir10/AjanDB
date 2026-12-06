import os

import cv2
import numpy as np
import pytest

from backend import convert


def _real_png_bytes(color=(0, 0, 255)):
    """A tiny real, decodable image - fake placeholder bytes like b"fake"
    no longer work now that convert.py actually decodes/re-encodes images
    (cv2.imdecode legitimately rejects garbage input, unlike the old
    base64-wrap-anything approach)."""
    img = np.full((4, 4, 3), color, dtype="uint8")
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_text_to_markdown_returns_single_chunk_for_short_file(tmp_path):
    p = tmp_path / "note.txt"
    p.write_text("hello world")
    chunks = convert.text_to_markdown(str(p))
    assert len(chunks) == 1
    assert chunks[0] == {"page_number": 1, "markdown": "hello world", "confidence": None,
                          "needs_review": False, "flagged_snippets": [], "confidence_spans": []}


def test_text_to_markdown_splits_long_file_into_multiple_chunks(tmp_path):
    p = tmp_path / "note.txt"
    paragraphs = [f"Paragraph {i} " + ("word " * 200) for i in range(10)]
    p.write_text("\n\n".join(paragraphs))
    chunks = convert.text_to_markdown(str(p))
    assert len(chunks) > 1
    assert [c["page_number"] for c in chunks] == list(range(1, len(chunks) + 1))
    assert all(c["confidence"] is None and c["needs_review"] is False for c in chunks)


def test_convert_to_markdown_dispatches_txt_and_md(tmp_path):
    p = tmp_path / "note.md"
    p.write_text("# Title")
    chunks = convert.convert_to_markdown(str(p), "note.md")
    assert chunks == [{"page_number": 1, "markdown": "# Title", "confidence": None,
                        "needs_review": False, "flagged_snippets": [], "confidence_spans": []}]


def test_convert_to_markdown_raises_on_unsupported_extension(tmp_path):
    p = tmp_path / "note.xyz"
    p.write_text("data")
    with pytest.raises(ValueError):
        convert.convert_to_markdown(str(p), "note.xyz")


def test_convert_to_markdown_rejects_unknown_engine_for_pdf(tmp_path):
    p = tmp_path / "note.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    with pytest.raises(ValueError):
        convert.convert_to_markdown(str(p), "note.pdf", engine="bogus")


def test_convert_to_markdown_rejects_out_of_range_dpi_for_vision_engine(tmp_path):
    p = tmp_path / "note.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    with pytest.raises(ValueError):
        convert.convert_to_markdown(str(p), "note.pdf", engine="vision", dpi=99)
    with pytest.raises(ValueError):
        convert.convert_to_markdown(str(p), "note.pdf", engine="vision", dpi=601)


def test_convert_to_markdown_passes_dpi_through_to_vision_conversion(tmp_path, monkeypatch):
    captured = []

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None,
                                     dpi=convert.VISION_DPI_DEFAULT, progress=None):
        captured.append(dpi)
        return []

    monkeypatch.setattr(convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)
    p = tmp_path / "note.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    convert.convert_to_markdown(str(p), "note.pdf", engine="vision", dpi=400)
    assert captured == [400]


def test_convert_to_markdown_dpi_out_of_range_does_not_apply_to_classical_engine(tmp_path, monkeypatch):
    # dpi validation is vision-only - a classical-engine upload shouldn't
    # care what (irrelevant) dpi value happens to be sitting in the form.
    monkeypatch.setattr(convert, "pdf_to_markdown", lambda pdf_path, langs=None, progress=None: [])
    p = tmp_path / "note.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    convert.convert_to_markdown(str(p), "note.pdf", engine="classical", dpi=99)


def test_items_to_chunks_strips_control_characters():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Bad\x00Char\x07Here", "confidence": 100.0},
    ]
    chunks = convert.items_to_chunks(items)
    assert "\x00" not in chunks[0]["markdown"]
    assert "\x07" not in chunks[0]["markdown"]
    assert "BadCharHere" in chunks[0]["markdown"]


def test_items_to_chunks_one_chunk_per_page_with_averaged_confidence():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Hello", "confidence": 90.0},
        {"kind": "text", "lang": "en", "text": "world", "confidence": 80.0},
        {"kind": "heading", "page": 1},
        {"kind": "text", "lang": "en", "text": "Second page", "confidence": 100.0},
    ]
    chunks = convert.items_to_chunks(items)
    assert len(chunks) == 2
    assert chunks[0]["page_number"] == 1
    assert "Hello" in chunks[0]["markdown"] and "world" in chunks[0]["markdown"]
    assert chunks[0]["confidence"] == 85.0
    assert chunks[0]["needs_review"] is False
    assert chunks[1]["page_number"] == 2
    assert chunks[1]["confidence"] == 100.0


def test_items_to_chunks_flags_low_confidence_page_for_review():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "garbled", "confidence": 50.0},
    ]
    chunks = convert.items_to_chunks(items)
    assert chunks[0]["needs_review"] is True


def test_items_to_chunks_flags_handwriting_and_uncertain_regardless_of_confidence():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Clean high-confidence text", "confidence": 99.0},
        {"kind": "handwriting", "image_bytes": _real_png_bytes()},
    ]
    chunks = convert.items_to_chunks(items)
    assert chunks[0]["needs_review"] is True
    assert "![handwriting](/images/" in chunks[0]["markdown"]
    assert chunks[0]["markdown"].endswith(".jpg)")
    assert chunks[0]["flagged_snippets"]  # the embedded image itself is flagged


def test_items_to_chunks_plain_image_does_not_trigger_review():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Clean text", "confidence": 100.0},
        {"kind": "image", "image_bytes": _real_png_bytes()},
    ]
    chunks = convert.items_to_chunks(items)
    assert chunks[0]["needs_review"] is False
    assert "![image](/images/" in chunks[0]["markdown"]
    assert chunks[0]["flagged_snippets"] == []  # a plain photo isn't flagged for review


def test_items_to_chunks_completely_blank_page_gets_placeholder():
    items = [{"kind": "heading", "page": 0}]
    chunks = convert.items_to_chunks(items)
    assert "No extractable text" in chunks[0]["markdown"]
    assert chunks[0]["confidence"] is None


def test_items_to_chunks_page_with_only_an_image_reports_it_not_a_placeholder():
    items = [{"kind": "heading", "page": 0}, {"kind": "image", "image_bytes": _real_png_bytes()}]
    chunks = convert.items_to_chunks(items)
    assert "![image](/images/" in chunks[0]["markdown"]
    assert "No extractable text" not in chunks[0]["markdown"]


def test_items_to_chunks_writes_a_real_jpg_file_that_reuses_on_same_bytes():
    image_bytes = _real_png_bytes()
    items = [{"kind": "heading", "page": 0}, {"kind": "image", "image_bytes": image_bytes}]

    chunks = convert.items_to_chunks(items)
    filename = chunks[0]["markdown"].split("(/images/")[1].rstrip(")")
    path = os.path.join(convert.IMAGES_DIR, filename)
    assert os.path.exists(path)
    assert filename.endswith(".jpg")
    mtime_first = os.path.getmtime(path)

    # a second page with the exact same image bytes should reuse the file,
    # not write a duplicate
    chunks2 = convert.items_to_chunks(items)
    filename2 = chunks2[0]["markdown"].split("(/images/")[1].rstrip(")")
    assert filename2 == filename
    assert os.path.getmtime(path) == mtime_first


def test_items_to_chunks_skips_embedding_when_image_bytes_undecodable():
    # Defensive case: if a doc_item's bytes genuinely aren't a real image,
    # don't emit a broken image reference - just drop it, still counted
    # for needs_review.
    items = [{"kind": "heading", "page": 0}, {"kind": "handwriting", "image_bytes": b"not an image"}]
    chunks = convert.items_to_chunks(items)
    assert "![" not in chunks[0]["markdown"]
    assert chunks[0]["needs_review"] is True


def test_items_to_chunks_skips_embedding_when_image_bytes_missing():
    items = [{"kind": "heading", "page": 0}, {"kind": "handwriting", "image_bytes": b""}]
    chunks = convert.items_to_chunks(items)
    assert "![" not in chunks[0]["markdown"]
    assert chunks[0]["needs_review"] is True


def test_items_to_chunks_flags_lines_with_confidence_below_100():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Perfect native text", "confidence": 100.0},
        {"kind": "text", "lang": "en", "text": "guessed ocr line", "confidence": 92.0},
    ]
    chunks = convert.items_to_chunks(items)
    assert chunks[0]["flagged_snippets"] == ["guessed ocr line"]
    # every flagged snippet must be an exact substring of the chunk's own
    # markdown, so the frontend can find and highlight it there
    assert chunks[0]["flagged_snippets"][0] in chunks[0]["markdown"]


def _docx_with(tmp_path, paragraphs=(), table_rows=()):
    from docx import Document
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r, row in enumerate(table_rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
    path = str(tmp_path / "file.docx")
    doc.save(path)
    return path


def test_docx_tables_are_imported_as_markdown_tables(tmp_path):
    """Regression: only Document.paragraphs was read, so a Word file whose
    content sat in a table imported as '*[Empty file]*'."""
    path = _docx_with(tmp_path, table_rows=[["Topic", "Page"], ["Patience", "12"], ["Pipe | char", "3"]])
    md = convert.docx_to_markdown(path)[0]["markdown"]
    assert "*[Empty file]*" not in md
    assert "| Topic | Page |" in md
    assert "| --- | --- |" in md
    assert "| Patience | 12 |" in md
    assert "Pipe \\| char" in md


def test_docx_paragraphs_and_tables_keep_document_order(tmp_path):
    from docx import Document
    doc = Document()
    doc.add_paragraph("Before the table")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Inside"
    doc.add_paragraph("After the table")
    path = str(tmp_path / "ordered.docx")
    doc.save(path)
    md = convert.docx_to_markdown(path)[0]["markdown"]
    assert md.index("Before the table") < md.index("| Inside |") < md.index("After the table")


def test_items_to_chunks_reports_each_spans_own_confidence():
    """The review UI colours the weak *parts* of a page from these, instead
    of only showing one average for the whole page."""
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Perfect native text", "confidence": 100.0},
        {"kind": "text", "lang": "th", "text": "shaky ocr line", "confidence": 41.3},
        {"kind": "text", "lang": "en", "text": "model wrote a string", "confidence": "88"},
        {"kind": "text", "lang": "en", "text": "model answered a fraction", "confidence": 0.7},
        {"kind": "text", "lang": "en", "text": "model answered nonsense", "confidence": "high"},
        {"kind": "text", "lang": "en", "text": "out of range", "confidence": 140},
    ]
    chunk = convert.items_to_chunks(items)[0]
    assert [(s["text"], s["confidence"], s["kind"]) for s in chunk["confidence_spans"]] == [
        ("shaky ocr line", 41.3, "text"),
        ("model wrote a string", 88.0, "text"),
        ("model answered a fraction", 70.0, "text"),
    ]
    assert all(s["text"] in chunk["markdown"] for s in chunk["confidence_spans"])
    assert "out of range" in chunk["markdown"] and "model answered nonsense" in chunk["markdown"]
    assert chunk["flagged_snippets"] == [s["text"] for s in chunk["confidence_spans"]]


def test_unreadable_regions_are_spans_too_with_their_place_on_the_page():
    """Handwriting and sub-40% regions are kept as images for a human to
    transcribe - the parts that most need a reviewer, so they're reported as
    spans (score None, kind says why) with their page-fraction box, same as
    a scored line is."""
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "readable", "confidence": 90.0, "box": [0.1, 0.1, 0.9, 0.15]},
        {"kind": "handwriting", "image_bytes": _real_png_bytes((0, 0, 255)), "box": [0.1, 0.2, 0.5, 0.3]},
        {"kind": "uncertain", "image_bytes": _real_png_bytes((0, 255, 0)), "box": [0.1, 0.4, 0.5, 0.45]},
        {"kind": "image", "image_bytes": _real_png_bytes((255, 0, 0)), "box": [0.1, 0.5, 0.5, 0.9]},
    ]
    chunk = convert.items_to_chunks(items)[0]
    spans = chunk["confidence_spans"]
    assert [(s["kind"], s["confidence"], s["box"]) for s in spans] == [
        ("text", 90.0, [0.1, 0.1, 0.9, 0.15]),
        ("handwriting", None, [0.1, 0.2, 0.5, 0.3]),
        ("uncertain", None, [0.1, 0.4, 0.5, 0.45]),
    ]  # a plain photo isn't a review item
    assert all(s["text"] in chunk["markdown"] for s in spans)
    assert spans[1]["text"].startswith("![handwriting](/images/")
    assert spans[2]["text"].startswith("![low-confidence region](/images/")


def test_paragraph_rebuilt_from_ocr_lines_keeps_each_lines_own_score():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "First line of a paragraph second line ends here.",
         "confidence": 70.0, "box": [0.1, 0.1, 0.9, 0.2],
         "lines": [{"text": "First line of a paragraph", "confidence": 95.0, "box": [0.1, 0.1, 0.9, 0.15]},
                   {"text": "second line ends here.", "confidence": 45.0, "box": [0.1, 0.15, 0.5, 0.2]}]},
    ]
    chunk = convert.items_to_chunks(items)[0]
    assert chunk["markdown"] == "First line of a paragraph second line ends here."  # one paragraph
    assert [(s["text"], s["confidence"], s["box"]) for s in chunk["confidence_spans"]] == [
        ("First line of a paragraph", 95.0, [0.1, 0.1, 0.9, 0.15]),
        ("second line ends here.", 45.0, [0.1, 0.15, 0.5, 0.2]),
    ]
    assert chunk["confidence"] == 70.0  # the page average still counts every line


def test_the_models_unsure_words_are_marked_instead_of_the_whole_paragraph():
    """Regression (user's screenshot): a whole paragraph scored as one block
    said nothing about *where* the misreadings were - the model now names
    the words it isn't sure of, and only those are marked."""
    paragraph = "“ตาชั่งชีวิต” เป็นหนึ่งในสามเรื่องของธรรมเทศนา ปีการศึกษา ๒๕๔๑"
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "th", "text": paragraph, "confidence": 80, "box": [0.1, 0.4, 0.9, 0.6],
         "unsure": ["“ตาชั่งชีวิต”", "ศึกษา ๒๕๔๑", "not in the text", 7, "", "ศึกษา ๒๕๔๑"]},
    ]
    chunk = convert.items_to_chunks(items)[0]
    assert [(s["text"], s["confidence"], s["kind"]) for s in chunk["confidence_spans"]] == [
        ("“ตาชั่งชีวิต”", 50.0, "unsure"), ("ศึกษา ๒๕๔๑", 50.0, "unsure"),
    ]
    assert all(s["box"] == [0.1, 0.4, 0.9, 0.6] for s in chunk["confidence_spans"])
    assert chunk["needs_review"] is True


def test_unsure_words_count_even_when_the_block_claims_full_confidence():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "th", "text": "เมตตาจัดอบรม ๒๕๔๑", "confidence": 100, "unsure": ["๒๕๔๑"]},
        {"kind": "text", "lang": "th", "text": "no score given", "unsure": ["score"]},
    ]
    chunk = convert.items_to_chunks(items)[0]
    assert [(s["text"], s["confidence"]) for s in chunk["confidence_spans"]] == [("๒๕๔๑", 50.0), ("score", 50.0)]
    assert chunk["needs_review"] is True
    assert "๒๕๔๑" in chunk["flagged_snippets"]


def test_plain_text_chunks_have_no_confidence_spans(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("nothing was guessed here", encoding="utf-8")
    assert convert.text_to_markdown(str(path))[0]["confidence_spans"] == []


def test_items_to_chunks_no_flagged_snippets_when_everything_is_confident():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Native text", "confidence": 100.0},
    ]
    chunks = convert.items_to_chunks(items)
    assert chunks[0]["flagged_snippets"] == []


def test_items_to_chunks_embeds_images_in_reading_order_between_text():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": "Before the image", "confidence": 100.0},
        {"kind": "image", "image_bytes": _real_png_bytes()},
        {"kind": "text", "lang": "en", "text": "After the image", "confidence": 100.0},
    ]
    chunks = convert.items_to_chunks(items)
    markdown = chunks[0]["markdown"]
    assert markdown.index("Before the image") < markdown.index("![image]") < markdown.index("After the image")


def test_pdf_to_markdown_extracts_text_as_per_page_chunks(tmp_path):
    # reuses the synthetic fixture generator from pdf_to_docx_pipeline,
    # reachable because convert.py adds that package to sys.path.
    import make_test_pdf

    pdf_path = make_test_pdf.build(str(tmp_path / "sample.pdf"))
    chunks = convert.pdf_to_markdown(pdf_path, langs="eng+tha")

    assert len(chunks) == 3
    assert chunks[0]["page_number"] == 1
    assert "Field Visit Notes" in chunks[0]["markdown"]
    assert chunks[0]["confidence"] == 100.0  # born-digital text, not OCR
    assert chunks[0]["needs_review"] is False
    assert chunks[0]["flagged_snippets"] == []  # nothing guessed on this page

    page3 = chunks[2]
    # page 3 has a real embedded photo (kind="image", not flagged) and the
    # simulated handwritten note (kind="handwriting", flagged) - both must
    # be embedded as actual images rather than a placeholder note.
    assert page3["markdown"].count("![") == 2
    assert "![image](/images/" in page3["markdown"]
    assert "![handwriting](/images/" in page3["markdown"]
    assert page3["needs_review"] is True
    assert any(s.startswith("![handwriting]") for s in page3["flagged_snippets"])
    assert not any(s.startswith("![image]") for s in page3["flagged_snippets"])


def test_pdf_to_markdown_reports_progress_per_page(tmp_path):
    import make_test_pdf

    pdf_path = make_test_pdf.build(str(tmp_path / "sample.pdf"))
    seen = []
    convert.pdf_to_markdown(pdf_path, langs="eng+tha", progress=lambda p, t: seen.append((p, t)))
    assert seen == [(0, 3), (1, 3), (2, 3)]


def test_get_pdf_page_count(tmp_path):
    import make_test_pdf

    pdf_path = make_test_pdf.build(str(tmp_path / "sample.pdf"))
    assert convert.get_pdf_page_count(pdf_path) == 3


def test_extract_single_page_pdf_produces_a_one_page_file_with_matching_content(tmp_path):
    import make_test_pdf

    pdf_path = make_test_pdf.build(str(tmp_path / "sample.pdf"))
    single_page_path = convert.extract_single_page_pdf(pdf_path, 0)
    try:
        assert convert.get_pdf_page_count(single_page_path) == 1
        chunks = convert.pdf_to_markdown(single_page_path, langs="eng+tha")
        assert len(chunks) == 1
        assert "Field Visit Notes" in chunks[0]["markdown"]
    finally:
        os.unlink(single_page_path)


def test_render_page_preview_returns_png_bytes(tmp_path):
    import make_test_pdf

    pdf_path = make_test_pdf.build(str(tmp_path / "sample.pdf"))
    png_bytes = convert.render_page_preview(pdf_path, 0)
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


def test_handwriting_the_vision_model_read_is_kept_as_plain_text():
    """A tester's report: every handwritten block came out as a crop of the
    handwriting plus its reading labelled "(draft transcription)" - two
    lines to delete by hand, and a picture plus a label in the Word file.
    The reading is kept as plain text; a crop only where nothing was read.
    The page is still flagged for review, as for any handwriting."""
    block = [0.1, 0.1, 0.9, 0.4]
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "handwriting", "image_bytes": _real_png_bytes(), "box": block},
        {"kind": "text", "lang": "th", "text": "(draft transcription) กราบนมัสการพระอาจารย์",
         "confidence": 90, "box": block, "unsure": ["นมัสการ"]},
        {"kind": "handwriting", "image_bytes": _real_png_bytes(), "box": [0.1, 0.5, 0.9, 0.7]},  # nothing read
    ]
    [chunk] = convert.items_to_chunks(items)
    blocks = chunk["markdown"].split("\n\n")
    assert blocks[0] == "กราบนมัสการพระอาจารย์"
    assert blocks[1].startswith("![handwriting](/images/") and len(blocks) == 2
    assert "(draft transcription)" not in chunk["markdown"]
    assert chunk["needs_review"] is True
    assert [(s["kind"], s["text"]) for s in chunk["confidence_spans"]] == [
        ("unsure", "นมัสการ"), ("handwriting", blocks[1])]


def test_handwriting_read_with_confidence_still_flags_the_page():
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "handwriting", "image_bytes": _real_png_bytes(), "box": None},
        {"kind": "text", "lang": "th", "text": "(draft transcription) ขอบพระคุณครับ", "confidence": 97, "box": None},
    ]
    [chunk] = convert.items_to_chunks(items)
    assert chunk["markdown"] == "ขอบพระคุณครับ"
    assert chunk["needs_review"] is True, "handwriting is still worth a human look, however sure the model was"
    # ...and it's one part to check against the scan, so settling it in the
    # review clears that flag (the review UI's "check" level).
    assert chunk["confidence_spans"] == [
        {"text": "ขอบพระคุณครับ", "confidence": 97.0, "kind": "handwriting-read", "box": None}]


def test_exports_drop_the_crops_and_labels_older_pages_carry():
    old = ("Intro\n\n"
           "![handwriting](/images/0123456789abcdef01234567.jpg)\n\n"
           "(draft transcription) กราบนมัสการ\nบรรทัดที่สอง\n\n"
           "![handwriting](/images/89abcdef0123456789abcdef.jpg)\n\n"
           "![image](/images/fedcba9876543210fedcba98.jpg)\n\n"
           "A line that mentions (draft transcription) in passing")
    assert convert.without_review_clutter(old) == (
        "Intro\n\n"
        "กราบนมัสการ\nบรรทัดที่สอง\n\n"
        "![handwriting](/images/89abcdef0123456789abcdef.jpg)\n\n"  # never typed in: kept, not lost
        "![image](/images/fedcba9876543210fedcba98.jpg)\n\n"        # a photo is content
        "A line that mentions (draft transcription) in passing")
    assert convert.without_review_clutter("Plain page") == "Plain page"
    assert convert.without_review_clutter("") == ""


def test_a_doubtful_word_is_outlined_on_its_own_line_not_the_whole_paragraph():
    """A book paragraph's box is most of the page: a word the model doubts is
    outlined on the line(s) it falls on (found on the scan - see
    pipeline/text_lines.py), placed by where it comes in the text."""
    lines = [[0.1, 0.20, 0.9, 0.24], [0.1, 0.26, 0.9, 0.30], [0.1, 0.32, 0.9, 0.36], [0.1, 0.38, 0.5, 0.42]]
    text = "alpha bravo charlie delta " + "echo foxtrot golf hotel " + "india juliet TV radio kilo " + "lima mike end"
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": text, "confidence": 88, "box": [0.1, 0.2, 0.9, 0.42],
         "line_boxes": lines, "unsure": ["foxtrot golf", "TV radio"]},
        {"kind": "text", "lang": "en", "text": "No lines known", "confidence": 88, "box": [0.1, 0.5, 0.9, 0.6],
         "unsure": ["lines"]},
    ]
    spans = {s["text"]: s["box"] for s in convert.items_to_chunks(items)[0]["confidence_spans"]}
    assert spans["foxtrot golf"] == lines[1]
    assert spans["TV radio"] == lines[2]
    assert spans["lines"] == [0.1, 0.5, 0.9, 0.6]  # no lines found: the block's own box


def test_a_doubtful_phrase_placed_letter_by_letter_keeps_an_outline_per_line():
    """Where the pipeline placed a phrase exactly (pipeline/word_boxes.py),
    its outline is just its words: one box per line it runs over, and the
    box around those for whatever needs one. Anything malformed falls back
    to the line it's on."""
    lines = [[0.1, 0.20, 0.9, 0.24], [0.1, 0.26, 0.9, 0.30]]
    text = "alpha bravo charlie delta echo foxtrot golf hotel"
    ends, starts = [0.62, 0.195, 0.9, 0.245], [0.1, 0.255, 0.31, 0.305]
    items = [
        {"kind": "heading", "page": 0},
        {"kind": "text", "lang": "en", "text": text, "confidence": 88, "box": [0.1, 0.2, 0.9, 0.3],
         "line_boxes": lines, "unsure": ["delta echo foxtrot", "bravo", "hotel"],
         "unsure_boxes": {"delta echo foxtrot": [ends, starts], "bravo": [[0.2, 0.2, 0.1, 0.24]],
                          "hotel": "nonsense"}},
    ]
    spans = {s["text"]: s for s in convert.items_to_chunks(items)[0]["confidence_spans"]}
    assert spans["delta echo foxtrot"]["boxes"] == [ends, starts]
    assert spans["delta echo foxtrot"]["box"] == [0.1, 0.195, 0.9, 0.305]
    assert "boxes" not in spans["bravo"] and spans["bravo"]["box"] == lines[0]  # back to front: the line
    assert "boxes" not in spans["hotel"] and spans["hotel"]["box"] == lines[1]
