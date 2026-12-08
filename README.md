# AjanDB

A personal knowledge-base system for digitising scanned/born-digital documents and making
them searchable, with a focus on bilingual English/Thai content.

## What it does

- Digitises PDFs — born-digital text extracted directly, scanned pages OCR'd (local
  Tesseract or an opt-in vision-LLM), handwriting preserved as a flagged image rather than
  guessed at.
- Stores everything as searchable markdown (SQLite + full-text search), one chunk per page,
  with a confidence score and review flag per chunk.
- Exports a finished book (reviewed, marked ready for publish) as a Word document.
- Lets you review and correct a page before it's saved — low-confidence text and Thai
  spelling mistakes highlighted inline, with read-aloud and an opt-in second-model check.
- **Second review**: a finished book can be sent to someone else to double-check before
  it's final. You type their email and the app writes the email in your own mail app (it
  sends none itself), or you copy the link. They check each page against its scan, fix small
  things, comment on bigger ones, then approve the book or send it back. Until it's approved,
  it can't be marked ready for publish or exported as the final Word file. There are no user
  accounts: everyone signs in with the one site password, so names and emails are as typed.
- Synthesises a new book from stored content matching a topic, via Claude, GPT or Grok.
- **QnA**: transcribes handwritten question slips (Thai/English) with the model you pick
  (Claude, GPT or Grok), then lets you check each page against its scan, mark it done, and
  export the result to CSV or Word.

See [`CONTEXT.md`](CONTEXT.md) for architecture, design decisions, and known limitations.

## Setup

Two subprojects, each with its own environment — see their READMEs for exact commands:

- [`pdf_to_docx_pipeline/README.md`](pdf_to_docx_pipeline/README.md) — the digitisation
  engine (used standalone, or from the webapp below).
- [`webapp/README.md`](webapp/README.md) — the FastAPI + vanilla JS app (Data Store, Data
  Search, Data Generation).

## Run locally

```bash
cd webapp
uvicorn backend.main:app --reload --app-dir .
```

Then open http://127.0.0.1:8000/.

## Tests

```bash
cd webapp && python3 -m pytest tests/ -v
cd ../pdf_to_docx_pipeline && python3 -m pytest tests/ -v
```
