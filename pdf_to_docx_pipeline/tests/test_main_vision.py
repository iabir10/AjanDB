"""End-to-end test of main_vision.py with the vision-LLM call mocked out -
no ANTHROPIC_API_KEY is available in this environment (see ../CONTEXT.md's
known-limitations note), so this exercises everything else: born-digital extraction,
bbox-to-pixel-crop math, and docx assembly for the vision engine."""
from docx import Document

from pipeline import main_vision


def _fake_extract_page_with_vision(png_bytes, model=None, provider=None, api_key=None):
    from PIL import Image
    import io as _io

    img = Image.open(_io.BytesIO(png_bytes))
    w, h = img.size
    return [
        {"type": "text", "language": "en", "text": "Mocked OCR line",
         "bbox_px": (0, 0, w // 2, h // 4)},
        {"type": "photo", "bbox_px": (0, h // 2, w, h)},
        {"type": "handwriting", "text": "draft note",
         "bbox_px": (0, h // 4, w // 2, h // 2)},
    ]


def test_main_vision_run_end_to_end(sample_pdf_path, tmp_path, monkeypatch):
    monkeypatch.setattr(
        main_vision.vision_ocr, "extract_page_with_vision",
        _fake_extract_page_with_vision,
    )
    out = tmp_path / "output.docx"
    stats = main_vision.run(sample_pdf_path, str(out))

    assert out.exists()
    assert stats["pages_sent_to_vision_model"] == 1
    assert stats["vision_text_blocks"] == 1
    assert stats["handwritten_blocks"] == 1
    assert stats["images"] >= 1  # native photo on page 3 + mocked photo block
    assert stats["native_text_blocks"] > 0

    doc = Document(str(out))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Mocked OCR line" in text
    assert "(draft transcription) draft note" in text


def test_vision_items_carry_the_models_box_as_page_fractions(sample_pdf_path, monkeypatch):
    from pipeline.main_vision import build_doc_items_vision

    monkeypatch.setattr(main_vision.vision_ocr, "extract_page_with_vision", _fake_extract_page_with_vision)
    items, _ = build_doc_items_vision(sample_pdf_path)
    text = next(i for i in items if i["kind"] == "text" and i["text"] == "Mocked OCR line")
    # The model's box is only approximate: the block's box and its lines come
    # from the text found on the scan around it (see text_lines), the box
    # just around those lines.
    assert text["line_boxes"]
    assert text["box"] == [min(b[0] for b in text["line_boxes"]), min(b[1] for b in text["line_boxes"]),
                           max(b[2] for b in text["line_boxes"]), max(b[3] for b in text["line_boxes"])]
    assert text["box"][1] < 0.25 + 0.02  # near the model's box (top quarter), not anywhere on the page
    handwriting = next(i for i in items if i["kind"] == "handwriting")
    draft = next(i for i in items if i["kind"] == "text" and i["text"].startswith("(draft transcription)"))
    assert draft["box"] == handwriting["box"] and "line_boxes" in draft


def test_a_block_with_no_text_found_keeps_the_models_box(sample_pdf_path, monkeypatch):
    """Nothing to measure (a blank strip): the model's own box, as fractions."""
    import pytest
    from pipeline.main_vision import build_doc_items_vision

    def blank_area(png_bytes, model=None, provider=None, api_key=None):
        from PIL import Image
        import io as _io
        w, h = Image.open(_io.BytesIO(png_bytes)).size
        return [{"type": "text", "text": "Mocked", "bbox_px": (w // 4, h - h // 40, w // 2, h - 2)}]

    monkeypatch.setattr(main_vision.vision_ocr, "extract_page_with_vision", blank_area)
    items, _ = build_doc_items_vision(sample_pdf_path)
    text = next(i for i in items if i["kind"] == "text" and i["text"] == "Mocked")
    assert text["line_boxes"] == []
    assert text["box"][0] == pytest.approx(0.25, abs=0.002) and text["box"][3] > 0.97


def test_vision_items_carry_the_models_unsure_words(sample_pdf_path, monkeypatch):
    from pipeline.main_vision import build_doc_items_vision

    def fake(png_bytes, model=None, provider=None, api_key=None):
        return [{"type": "text", "text": "ตาชั่งชีวิต เป็นหนึ่งในสามเรื่อง", "confidence": 90,
                 "unsure": ["ตาชั่งชีวิต"], "bbox_px": (0, 0, 10, 10)}]

    monkeypatch.setattr(main_vision.vision_ocr, "extract_page_with_vision", fake)
    items, _ = build_doc_items_vision(sample_pdf_path)
    text = next(i for i in items if i["kind"] == "text" and i["text"].startswith("ตาชั่ง"))
    assert text["unsure"] == ["ตาชั่งชีวิต"]


def test_a_doubtful_phrase_is_placed_on_the_scan_line_by_line(sample_pdf_path, monkeypatch):
    """The sample's scanned page: "...There is no selectable text layer," /
    "so this is the path that needs OCR." A phrase running over the line
    break gets the end of the first line and the start of the second, not
    both lines' full width (see word_boxes)."""
    import pytest
    from pipeline import word_boxes
    from pipeline.main_vision import build_doc_items_vision

    if not word_boxes._tesseract_ready():
        pytest.skip("Tesseract isn't installed")
    paragraph = ("This page was scanned from paper. There is no selectable text layer, "
                 "so this is the path that needs OCR.")

    def fake(png_bytes, model=None, provider=None, api_key=None):
        from PIL import Image
        import io as _io
        w, h = Image.open(_io.BytesIO(png_bytes)).size
        return [{"type": "text", "language": "en", "text": paragraph, "confidence": 90,
                 "unsure": ["text layer, so this", "not on the page"],
                 "bbox_px": (0, int(0.06 * h), w, int(0.11 * h))}]

    monkeypatch.setattr(main_vision.vision_ocr, "extract_page_with_vision", fake)
    items, _ = build_doc_items_vision(sample_pdf_path)
    text = next(i for i in items if i["kind"] == "text" and i["text"] == paragraph)
    first, second = text["unsure_boxes"]["text layer, so this"]
    assert first[0] > 0.5 and second[2] < 0.3  # the end of one line, the start of the next
    assert first[3] <= second[1] + 0.01
    assert "not on the page" not in text["unsure_boxes"]  # left to the whole-line outline


def test_build_doc_items_vision_calls_progress_once_per_page(sample_pdf_path, monkeypatch):
    from pipeline.main_vision import build_doc_items_vision

    monkeypatch.setattr(
        main_vision.vision_ocr, "extract_page_with_vision",
        _fake_extract_page_with_vision,
    )
    seen = []
    build_doc_items_vision(sample_pdf_path, progress=lambda p, t: seen.append((p, t)))

    assert seen == [(0, 3), (1, 3), (2, 3)]
