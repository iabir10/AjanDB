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
- **User accounts**: everyone signs in as themselves, as an **editor** (can do everything)
  or a **viewer** (searches, reads and exports the library, and uses Data Generation, but
  changes nothing). Admins add people and get a one-time password to pass on; each person
  then chooses their own. The library shows who reviewed each book and page, who is
  reviewing it right now, who corrected a page and who marked a book ready. API keys stay
  in each person's browser, kept per account there, and are never stored on the server.
  Until the first account is made, the app works as before: open, or behind the one shared
  site password. On a server (one with a site password) the first admin is made from the
  server's terminal, so nobody who only knows the site password can claim it:
  `cd ~/AjanDB && docker compose exec -w /app/webapp ajandb python -m backend.make_admin "Your Name" you@example.com`
  prints a one-time password to sign in with. The same command gets an admin back in after a
  forgotten password. On your own computer (no site password), the **Set up accounts** link at
  the top right does it.
- **Notifications**: the bell, top right, tells people when a book is sent to them to check,
  when theirs is approved or sent back, and when a review of theirs is taken over. There's an
  unread count in the tab title, and optional desktop alerts while AjanDB is open in a tab. The
  app sends no email.
- **Second review**: a finished book can be sent to another editor to double-check before
  it's final. The app writes the email in your own mail app (it sends none itself), or you
  copy the link. The second reviewer checks each page against its scan, fixes small things,
  comments on bigger ones, then approves the book or sends it back. Until it's approved, it
  can't be marked ready for publish or exported as the final Word file. Only that reviewer,
  or an admin, can check it.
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
