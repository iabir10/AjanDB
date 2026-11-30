from docx import Document

from pipeline import main


def test_run_end_to_end_stats(sample_pdf_path, tmp_path):
    out = tmp_path / "output.docx"
    stats = main.run(sample_pdf_path, str(out), langs="eng+tha")

    assert out.exists()
    # page 1 and page 3 are born-digital -> zero OCR; only page 2 needs OCR
    assert stats["ocr_pages"] == 1
    assert stats["native_text_blocks"] > 0
    assert stats["ocr_lines"] > 0
    # the simulated handwritten note on page 3 must be caught
    assert stats["handwritten_lines"] >= 1
    # the synthetic "photo" on page 3 must be kept as an image, not OCR'd
    assert stats["images"] >= 1


def test_run_output_is_valid_docx_with_expected_pages(sample_pdf_path, tmp_path):
    out = tmp_path / "output.docx"
    main.run(sample_pdf_path, str(out), langs="eng+tha")

    doc = Document(str(out))
    headings = [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert "Page 1" in headings
    assert "Page 2" in headings
    assert "Page 3" in headings


def test_run_never_ocrs_born_digital_pages(sample_pdf_path, tmp_path, monkeypatch):
    """Regression guard for the pipeline's core cost claim: born-digital
    pages must never be rasterized/OCR'd."""
    from pipeline import extract as extract_module

    calls = []
    original = extract_module.render_page_for_ocr

    def spy(pdf_path, page_number, dpi=300):
        calls.append(page_number)
        return original(pdf_path, page_number, dpi=dpi)

    monkeypatch.setattr(extract_module, "render_page_for_ocr", spy)

    out = tmp_path / "output.docx"
    main.run(sample_pdf_path, str(out), langs="eng+tha")

    assert calls == [1]  # only the scanned page (index 1) was rasterized


def test_scanned_page_items_carry_their_place_on_the_page(sample_pdf_path):
    """Every OCR'd line, handwritten line and unreadable region from a
    scanned page reports `box` - where it sits, as fractions of the page -
    so the review UI can outline it on the scan."""
    from pipeline.main import build_doc_items

    items, _ = build_doc_items(sample_pdf_path, langs="eng+tha")
    page_of, placed = None, []
    for item in items:
        if item["kind"] == "heading":
            page_of = item["page"]
        elif page_of == 1 and item["kind"] in ("text", "handwriting", "uncertain"):  # the scanned page
            placed.append(item)
    assert placed
    for item in placed:
        x0, y0, x1, y1 = item["box"]
        assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1, item["box"]


def test_scanned_lines_come_out_as_paragraphs_not_one_per_line(sample_pdf_path):
    """Regression: every OCR'd line used to be its own paragraph. The
    fixture's scanned page has a two-line English paragraph - it must come
    out as one text item, with each line's own score kept inside it."""
    from pipeline.main import build_doc_items

    items, stats = build_doc_items(sample_pdf_path, langs="eng+tha")
    page, scanned_text = None, []
    for item in items:
        if item["kind"] == "heading":
            page = item["page"]
        elif page == 1 and item["kind"] == "text":
            scanned_text.append(item)

    paragraph = next(i for i in scanned_text if "selectable text layer" in i["text"])
    assert "path that needs ocr" in paragraph["text"].lower()  # the next line, same paragraph
    assert len(paragraph["lines"]) == 2
    for line in paragraph["lines"]:
        assert line["text"] and line["text"] in paragraph["text"]
        assert 0 <= line["confidence"] <= 100
    assert len(scanned_text) < stats["ocr_lines"]  # fewer paragraphs than lines


def test_normalized_box_clamps_and_rejects_degenerate_boxes():
    from pipeline import extract

    assert extract.normalized_box((10, 20, 110, 70), 200, 400) == [0.025, 0.1, 0.275, 0.35]
    assert extract.normalized_box((-5, 0, 500, 250), 200, 400) == [0.0, 0.0, 1.0, 1.0]
    assert extract.normalized_box((50, 50, 50, 80), 200, 400) is None  # zero width
    assert extract.normalized_box(None, 200, 400) is None
    assert extract.normalized_box((1, 2, 3, 4), 0, 0) is None


def test_build_doc_items_calls_progress_once_per_page(sample_pdf_path):
    from pipeline.main import build_doc_items

    seen = []
    build_doc_items(sample_pdf_path, langs="eng+tha", progress=lambda p, t: seen.append((p, t)))

    assert seen == [(0, 3), (1, 3), (2, 3)]
