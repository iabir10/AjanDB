"""
Same overall pipeline as main.py, but scanned pages go through a vision-LLM
call (vision_ocr.py) instead of local Tesseract. Stage 1 (born-digital text,
zero cost) is unchanged and still runs first - this only replaces the path
for pages that actually need OCR.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    python -m pipeline.main_vision input.pdf output.docx --provider anthropic --model claude-opus-5-5

    # or, with an OpenAI key instead:
    export OPENAI_API_KEY=sk-...
    python -m pipeline.main_vision input.pdf output.docx --provider openai --model gpt-6.2-sol

    # or, with an xAI (Grok) key:
    export XAI_API_KEY=...
    python -m pipeline.main_vision input.pdf output.docx --provider xai --model grok-4.7
"""
import argparse
import cv2
import numpy as np
import pymupdf as fitz

from . import extract, assemble, paragraphs, text_lines, vision_ocr, word_boxes

# Gap between an outline and the letters it frames, as a share of the page width.
_OUTLINE_PAD = 0.005


def _unsure_phrases(block: dict) -> list[str]:
    """The pieces of a block's text the model said it isn't sure of, trimmed,
    each once."""
    phrases = []
    for entry in block.get("unsure") if isinstance(block.get("unsure"), list) else []:
        phrase = entry.strip() if isinstance(entry, str) else ""
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    return phrases


def _crop_png(color_img: np.ndarray, bbox_px: tuple) -> bytes:
    l, t, r, b = bbox_px
    h, w = color_img.shape[:2]
    l, t = max(l, 0), max(t, 0)
    r, b = min(r, w), min(b, h)
    crop = color_img[t:b, l:r]
    ok, buf = cv2.imencode(".png", crop)
    if not ok or crop.size == 0:
        return None
    return buf.tobytes()


def build_doc_items_vision(pdf_path: str, provider: str = None, model: str = None,
                            api_key: str = None, dpi: int = 200, progress=None):
    """Runs the vision-LLM engine (stage 1 native extraction + stage 2 vision
    OCR for scanned pages) and returns the ordered content items plus run
    stats, without assembling a .docx - split out from run() so other
    consumers (e.g. a markdown converter) can reuse the same logic against a
    different output format.

    `progress`, if given, is called as progress(page_number, total_pages)
    (0-indexed page_number) each time processing moves onto a new page - a
    per-page LLM call can take real wall-clock time, so a caller with no
    feedback until the whole document finishes looks hung."""
    total_pages = fitz.open(pdf_path).page_count
    blocks = extract.extract_pdf(pdf_path)

    doc_items = []
    stats = {"native_text_blocks": 0, "vision_text_blocks": 0,
             "handwritten_blocks": 0, "images": 0, "pages_sent_to_vision_model": 0}

    last_page = None
    for block in blocks:
        if block.page_number != last_page:
            doc_items.append({"kind": "heading", "page": block.page_number})
            last_page = block.page_number
            if progress:
                progress(block.page_number, total_pages)

        if block.kind == "text":
            doc_items.append({"kind": "text", "lang": "unknown", "text": block.text, "confidence": 100.0})
            stats["native_text_blocks"] += 1

        elif block.kind == "image":
            doc_items.append({"kind": "image", "image_bytes": block.image_bytes})
            stats["images"] += 1

        elif block.kind == "scanned_page":
            stats["pages_sent_to_vision_model"] += 1
            png_bytes = extract.render_page_for_ocr(pdf_path, block.page_number, dpi=dpi)
            color_img = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            page_h, page_w = color_img.shape[:2]
            gray = cv2.cvtColor(color_img, cv2.COLOR_BGR2GRAY)
            pad = max(2, int(_OUTLINE_PAD * page_w))
            # Where on the page each block sits, as fractions - lets the
            # review UI outline a doubtful block on the scan itself.
            box_of = lambda b: extract.normalized_box(b.get("bbox_px"), page_h, page_w)  # noqa: E731

            model_blocks = vision_ocr.extract_page_with_vision(
                png_bytes, model=model, provider=provider, api_key=api_key)

            # Each block of text's own lines on the scan (see text_lines): the
            # page's lines shared out between the blocks in reading order, by
            # how much text each holds - the model's boxes are only rough, and
            # can take in a neighbouring paragraph or sit a line off.
            readable = [i for i, b in enumerate(model_blocks)
                        if b["type"] in ("text", "handwriting") and b.get("text")]
            not_text = [b.get("bbox_px") for b in model_blocks
                        if b["type"] == "photo" or (b["type"] == "handwriting" and not b.get("text"))]
            lines_of = dict(zip(readable, text_lines.lines_per_block(
                gray, [model_blocks[i].get("bbox_px") for i in readable],
                [len(model_blocks[i]["text"]) for i in readable], skip_px=not_text)))

            # Exactly where each doubtful phrase is, letter by letter: Tesseract
            # reads the block's lines here on the machine, and its reading is
            # lined up with the model's (see word_boxes). A phrase it can't
            # pin down (handwriting) is outlined by its whole line instead.
            phrases_of = {i: _unsure_phrases(model_blocks[i]) for i in readable}
            located = dict(zip(readable, word_boxes.locate(
                gray, [(lines_of.get(i) or [], model_blocks[i]["text"], phrases_of[i]) for i in readable])))

            def on_scan(i):
                """{phrase: [box per line it runs over]} for block i's doubtful
                phrases placed exactly, as page fractions. The sides already
                sit in the gaps between letters, so only the top and bottom
                are moved out clear of them."""
                found = {}
                for phrase, boxes in zip(phrases_of.get(i, []), located.get(i, [])):
                    framed = [extract.normalized_box((b[0], max(0, b[1] - pad), b[2], min(page_h, b[3] + pad)),
                                                     page_h, page_w) for b in boxes or []]
                    if framed and all(framed):
                        found[phrase] = framed
                return found

            def placed(i, b):
                """(box, line_boxes) for a block of text: from its own lines,
                framed just clear of the letters - a doubtful word can then be
                outlined on its own line, not the whole paragraph. The model's
                box when no line stands out."""
                lines = lines_of.get(i) or []
                if not lines:
                    return box_of(b), []
                frame = lambda boxes: extract.normalized_box(  # noqa: E731
                    text_lines.union(boxes, pad, page_h, page_w), page_h, page_w)
                return frame(lines), [frame([line]) for line in lines]

            for i, b in enumerate(model_blocks):
                if b["type"] == "text" and b.get("text"):
                    # `unsure`: the exact pieces of this text the model says
                    # it isn't certain of - see vision_ocr.PROMPT.
                    box, line_boxes = placed(i, b)
                    doc_items.append({"kind": "text", "lang": b.get("language", "unknown"),
                                       "text": b["text"], "confidence": b.get("confidence"),
                                       "box": box, "line_boxes": line_boxes, "unsure": b.get("unsure"),
                                       "unsure_boxes": on_scan(i)})
                    stats["vision_text_blocks"] += 1

                elif b["type"] == "photo":
                    crop = _crop_png(color_img, b["bbox_px"])
                    if crop:
                        doc_items.append({"kind": "image", "image_bytes": crop, "box": box_of(b)})
                        stats["images"] += 1

                elif b["type"] == "handwriting":
                    crop = _crop_png(color_img, b["bbox_px"])
                    if crop:
                        if b.get("text"):
                            # model made a real transcription attempt - keep
                            # both the image AND the transcription, clearly
                            # labelled as a draft, so a human can check it
                            # against the source without retyping from scratch
                            box, line_boxes = placed(i, b)
                            doc_items.append({"kind": "handwriting", "image_bytes": crop, "box": box})
                            doc_items.append({"kind": "text", "lang": b.get("language", "unknown"),
                                               "text": f"(draft transcription) {b['text']}",
                                               "confidence": b.get("confidence"), "box": box,
                                               "line_boxes": line_boxes, "unsure": b.get("unsure"),
                                               "unsure_boxes": on_scan(i)})
                        else:
                            doc_items.append({"kind": "handwriting", "image_bytes": crop, "box": box_of(b)})
                        stats["handwritten_blocks"] += 1

    return doc_items, stats


def run(pdf_path: str, output_path: str, provider: str = None, model: str = None,
        api_key: str = None, dpi: int = 200):
    doc_items, stats = build_doc_items_vision(
        pdf_path, provider=provider, model=model, api_key=api_key, dpi=dpi)
    # The model keeps the page's line breaks (see vision_ocr.PROMPT); a .docx
    # wants paragraphs.
    assemble.build_docx(paragraphs.reflow_items(doc_items), output_path)
    return stats


def main():
    parser = argparse.ArgumentParser(
        description="Digitise a mixed-content PDF into a .docx using a vision-LLM for scanned pages")
    parser.add_argument("input_pdf")
    parser.add_argument("output_docx")
    parser.add_argument("--provider", choices=["anthropic", "openai", "xai"], default=None,
                         help="Which vision API to call (default 'anthropic', or "
                              "$VISION_LLM_PROVIDER). Needs the matching API key set: "
                              "ANTHROPIC_API_KEY, OPENAI_API_KEY or XAI_API_KEY - none is "
                              "the same as a claude.ai, ChatGPT or Grok subscription.")
    parser.add_argument("--model", default=None,
                         help="Defaults to the provider's recommended model. For anthropic: "
                              "claude-opus-5-5 (default), claude-fable-5-2 (hardest pages), "
                              "claude-sonnet-5-5 or claude-haiku-5-5 (cheaper, faster). For "
                              "openai: gpt-6.2-sol (default), gpt-6.2-astra (hardest pages), "
                              "gpt-6.1-terra or gpt-6-luna (cheaper, faster). For xai: "
                              "grok-4.7 (default) or grok-4.3 (cheaper).")
    parser.add_argument("--dpi", type=int, default=200,
                         help="Render DPI for scanned pages sent to the model")
    args = parser.parse_args()

    stats = run(args.input_pdf, args.output_docx, provider=args.provider,
                model=args.model, dpi=args.dpi)

    print(f"Wrote {args.output_docx}")
    print("--- run summary ---")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    total_pages = fitz.open(args.input_pdf).page_count
    print(f"  pages sent to the model: {stats['pages_sent_to_vision_model']} / {total_pages} total")


if __name__ == "__main__":
    main()
