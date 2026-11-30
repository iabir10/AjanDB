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
    import pytest
    text = next(i for i in items if i["kind"] == "text" and i["text"] == "Mocked OCR line")
    assert text["box"] == pytest.approx([0.0, 0.0, 0.5, 0.25], abs=0.001)  # w // 2 of an odd width
    handwriting = next(i for i in items if i["kind"] == "handwriting")
    assert handwriting["box"] == pytest.approx([0.0, 0.25, 0.5, 0.5], abs=0.001)
    draft = next(i for i in items if i["kind"] == "text" and i["text"].startswith("(draft transcription)"))
    assert draft["box"] == handwriting["box"]


def test_vision_items_carry_the_models_unsure_words(sample_pdf_path, monkeypatch):
    from pipeline.main_vision import build_doc_items_vision

    def fake(png_bytes, model=None, provider=None, api_key=None):
        return [{"type": "text", "text": "ตาชั่งชีวิต เป็นหนึ่งในสามเรื่อง", "confidence": 90,
                 "unsure": ["ตาชั่งชีวิต"], "bbox_px": (0, 0, 10, 10)}]

    monkeypatch.setattr(main_vision.vision_ocr, "extract_page_with_vision", fake)
    items, _ = build_doc_items_vision(sample_pdf_path)
    text = next(i for i in items if i["kind"] == "text" and i["text"].startswith("ตาชั่ง"))
    assert text["unsure"] == ["ตาชั่งชีวิต"]


def test_build_doc_items_vision_calls_progress_once_per_page(sample_pdf_path, monkeypatch):
    from pipeline.main_vision import build_doc_items_vision

    monkeypatch.setattr(
        main_vision.vision_ocr, "extract_page_with_vision",
        _fake_extract_page_with_vision,
    )
    seen = []
    build_doc_items_vision(sample_pdf_path, progress=lambda p, t: seen.append((p, t)))

    assert seen == [(0, 3), (1, 3), (2, 3)]
