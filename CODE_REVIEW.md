# AjanDB code review

Reviewed 11 November 2026. Scope: the FastAPI backend, browser interface, PDF pipeline, import scripts, deployment configuration, Windows launchers, and existing tests in this working tree.

The first improvements should protect document content, reviewer edits, and credentials. The current implementation has useful separation between conversion, storage, and review, but several failure and concurrency paths bypass those boundaries.

P1 means address promptly because the issue can expose credentials, lose work, corrupt document identity, or break a feature. P2 means a consequential correctness or reliability improvement. Security impact depends on what documents are imported, who can access the app, and which server credentials are configured; local-only hosting does not eliminate malicious-document risks.

## Fix status (updated 11 November 2026)

| Finding | Status | Regression tests |
| --- | --- | --- |
| 1. Stored content executing JavaScript | **Fixed.** The snippet is escaped before `<mark>` tags are added (`db.search`). The renderers moved to `frontend/render.js`. `escapeHtml` now escapes quotes. Image paths must match the generated format. HTML responses carry a CSP without `'unsafe-inline'` scripts, and every response is `nosniff`. | `tests/js/render.test.js`, `test_db.py`, `test_main.py` |
| 2. Speech region redirecting the key | **Fixed.** Only region IDs (`[a-z0-9]`) are accepted, and display names are normalised. Azure calls no longer follow redirects. Invalid input returns a 400 before any request is sent. | `test_tts.py`, `test_main.py` |
| 3. Same name + page count merging | **Fixed for new uploads.** Each name is claimed per SHA-256 of the file content (`db.claim_book_name`, `book_identity.py`), so a different file becomes `name (2).ext` and the same file still replaces its book. All ingest paths use the claim: upload, review and `chunked_upload.py`. Books merged before this fix are not split automatically. | `test_book_identity.py`, `test_review.py`, `test_chunked_upload.py` |
| 4. QnA discarding unsaved edits | **Fixed.** Drafts are kept per page. The image toggle no longer reloads the editor, and a refresh after a job finishes keeps the page being edited. Unsaved pages are marked, and leaving the page prompts. | `tests/js/qna-drafts.test.js` (fails on the old `app.js`) |
| 5. Concurrent QnA retries | **Fixed.** One active job is allowed per document, and Retry returns the running job. Model results only land on pages that are still `pending`/`error`. | `test_qna.py` |
| 9. Stuck jobs (upload path) | **Partly fixed.** The whole upload lifecycle now always ends the job. The other job types still need the same treatment. | `test_book_identity.py` |
| 11. Credential handling | **Partly fixed.** Keys are format-checked in the browser (inline hint, malformed values not remembered) and on the server (clear 400 instead of the provider's 401). Image generation now falls back to `OPENAI_API_KEY`. The ensemble/cross-check paths now use the keys the browser sent with the review (memory only), the server's own as a fallback, and say on the page when they can't run (8 Dec). | `tests/js/api-keys.test.js`, `test_main.py`, `test_content_studio.py` |
| Chunked-import resume | **Fixed.** Resume state is tied to the file's hash and the destination database, and written atomically. | `test_chunked_upload.py` |
| 6. Search using superseded text | **Fixed.** Search only matches each page's current row (same rule as browsing), with an index for the lookup. | `test_db.py` |
| 7. Lost PDF line breaks / Word tables | **Fixed.** Native PDF text keeps one row per line. Word files are walked in document order, tables become markdown tables, and embedded images are reported instead of silently dropped. | `test_extract.py`, `test_convert.py` |
| 10. Scattered / retiring models | **Mostly fixed (28 Nov).** One catalog (`backend/models.py`, `GET /api/models`) feeds every feature's default and the Model picker. It was checked against the providers' own pages: Claude Opus 5.5 (default), Fable 5.2, Sonnet 5.5 and Haiku 5.5; OpenAI GPT-6.2 Sol (default), GPT-6.2 Astra, GPT-6.1 Terra and GPT-6 Luna. GPT-4o and GPT-4.1 (shutdown 14 Jan 2027) are gone, and a remembered choice from a retiring family is dropped with a note. Calls were made compatible with reasoning models: `max_completion_tokens`, output budgets with room for reasoning (category suggestions had a 20-token cap), clear refusal and cut-off errors, server-side refusal fallbacks on eligible Claude models, and the token-probability check only on models that support it. `dall-e-3` is still hardcoded for images. | `test_main.py`, `test_vision_ocr.py`, `test_categorize.py`, `test_review.py` |
| Paragraphs | **Fixed (28 Nov, user report).** The vision prompt asked to "merge into natural paragraphs" and merged two paragraphs into one; it now asks for one block per paragraph (indent, gap or heading) and mends line-split words. Classical OCR kept every line as its own paragraph; `pipeline/paragraphs.py` now rebuilds paragraphs from the line layout while keeping each line's score. The vision model also lists the exact words it is unsure of, and only those are tinted instead of whole paragraphs. | `test_paragraphs.py`, `test_main_pipeline.py`, `test_convert.py` |
| 8. Review start blocking the server | **Fixed (30 Nov).** `review_start` converts page 1 in a worker thread (`run_in_threadpool`), and the upload routes copy files there too. Before, one tester starting a review froze every other request for the length of the vision-model call. A second request is now answered while page 1 is still being read; the test fails against the old code. | `test_main.py` |
| 12. Thai search | **Fixed (8 Dec).** The index keeps each page's Thai split into words (pythainlp), with Thai vowel/tone marks kept inside words. A Thai search piece is also matched as plain text, so part of a compound word is found. Old databases are re-indexed once. | `test_thai_search.py` |
| 13. Vision output validation | **Partly fixed.** A per-span confidence that comes back as a string, a 0–1 fraction, or out of range is coerced or dropped instead of breaking the page. Block types and bounding boxes are still unvalidated. | `test_convert.py` |

Added on 16 November (review-experience work, not from the findings list): the review editor now carries **per-part confidence**. Each OCR'd/transcribed span keeps its own score and its position on the page (`confidence_spans`, with `kind` and a page-fraction `box` from both engines). The editor tints parts below 60% red, 60–84% amber, and regions the engine couldn't read at all (kept as images) purple, on their own overlay; the **same parts are outlined on the scan** in the same colours; badges count them; a *Next uncertain part* button (Alt+N) selects the next one and scrolls the scan to its outline; clicking an outline selects its text. *Approve & Save* gained a **"Still needs review"** tick-box (previously the flag could never be cleared during review) and a Ctrl+Enter shortcut. The Data Store tab also gained a real **Model** picker (per provider, remembered, custom id allowed) in place of the provider-only choice, and static files are sent with `Cache-Control: no-cache` so a browser can't keep running an old `app.js` after an update. Verified in headless Chrome (screenshot in the session scratchpad).

Layout pass (28 November): the review panel now uses the full window width instead of the 900px reading column. The scan fits the column's width by default (readable), with a *Whole page* toggle. Progress, badges and zoom share one toolbar row. The legend is a single line under both panes. The action bar (*Next uncertain part*, *Still needs review*, *Skip*, *Cancel*, *Approve & Save*) stays pinned to the bottom of the window during review on desktop. Model names in the picker are short, with a one-line "when to pick this" hint underneath.

Editor pass (28 November, "make the edit panel easy to operate"):

- **Readable text.** The editor uses the UI font, which renders Thai cleanly, at a larger size with airy lines. Before, a monospace font fell back to mismatched Thai glyphs.
- **Toolbar.** Undo, Redo, Find & replace (Ctrl+H) and a keyboard-shortcut list sit over the text. Every programmatic edit (replace all, a spelling suggestion, a typed-in region) goes through the browser's `insertText`, so one Ctrl+Z takes it back. Before, these edits set `.value`, which wiped the undo history.
- **Doubtful-part navigator.** The pinned action bar has ◀ / *Next part* ▶ (Alt+P / Alt+N), a "Part 2 of 5 · below 60% sure" label, *✓ Looks right* (Alt+Y) and, on an unreadable region, *✎ Type it in…*. Clicking into a tinted part makes it the current one, ringed in its own colour like its outline on the scan. A part settled by correcting or confirming it loses its tint, outline and badge count. When none is left, *Still needs review* is unticked. The exceptions are a reviewer who set it by hand or two models that disagreed on the page. An undo that brings a part back ticks it again.
- **Type it in…** shows the unreadable region's image, or that region cut from the scan if the image is missing. The typed text replaces the image line.
- **Shortcuts** use the physical key, so they work with a Thai keyboard layout. They only act while the review is on screen.

Verified in headless Chrome, including real undo/redo.

Verify model (28 November, user report): *Verify with second model* only let you pick a provider. The server always used that provider's default, even though the endpoint already accepted a model.

- **Model picker.** The row now has a Model picker from the same catalog, with a custom id allowed. The choice is remembered per provider, separately from the conversion choice.
- **Default.** Review start and resume now report which model converted the book (`converted_with`). The cross-check defaults to the other provider. If you pick the same provider, the default is never the model that converted the book.
- **Hint and result.** A hint line gives the chosen model's description and price, or warns when it is the same model. The result names the model that answered, because the server now returns it.

Usability pass (29 November, "where can the design be more user friendly"), checked by clicking through every flow in a throwaway copy of the app:

- **Choosing a file.** The Data Store and QnA upload boxes are proper drop zones. They show the chosen file's type, name and size, with × to remove it. A file of the wrong type is refused at once, and a file dropped outside a box no longer replaces the app.
- **The form follows the file.** The engine choice is two cards, *Classical OCR* (free) and *Vision model* (most accurate, billed). Provider, model and DPI only appear for the vision model, and the review's own options only appear once review is ticked. A Word, text or Markdown file has nothing to read or review, so those sections say so. The footer says what will happen and the button names it: *Start review*, *Add to library* or *Upload & convert*. Category suggests the library's existing categories.
- **Jobs.** The black log console is gone. Uploads, generation and QnA transcription each show a card with a progress bar ("Page 13 of 52 · about 4 min left") and the raw log under *Details*. The card then reports how the job ended, with next steps such as *Show in library* (which filters the library to that book) and *Add another file*.
- **Review focus mode.** While a review is open, the upload form folds away. The panel names the file, the engine and how many pages are done. While the next page converts, both panes are covered ("Page 1 saved - reading page 2 of 3…") so the saved page can't be edited by mistake. If that conversion fails, the cover shows the error with *Try again*, and *Cancel* stays reachable.
- **Library.** The library has a filter (name, category or label), status chips with counts (*Needs review*, *Incomplete*, *Ready for publish*) and a remembered sort. Cards are compact: a type badge, "3 pages · Community · 98% confidence · Added …", actions on the right, and *Delete* behind "⋯". Search results say how many pages matched, drop the markdown symbols, and open the page in place.
- **Data Generation.** Data Generation gets the same provider + model picker as Verify, remembered separately. The endpoint already took `model`; it is now trimmed, and the result names the model that wrote it. The result is formatted for reading, with *Copy text* and *Download .md*, and lists its sources. The button names the action (*Collect passages*, *Generate*, *Create image*). Ctrl+Enter starts it.
- **QnA.** The QnA panel has a "1 of 3 pages checked" bar, the Data Store review's sticky action bar, and Ctrl+Enter for *Mark done & next*.
- **Throughout.** The open tab is in the address (`#store`, `#search`, `#generate`, `#qna`) and is remembered across a refresh. Counts read "1 page" / "3 pages" instead of "page(s)". "Confidence n/a" is no longer shown. Short toasts confirm actions such as copying, saving a page and deleting a book.

New tests: `tests/js/ux-flows.test.js`, new cases in `tests/js/render.test.js`, `test_book_compiler.py::test_compile_book_reports_which_model_wrote_it` and `test_main.py::test_generate_sends_the_chosen_model_trimmed`.

Vision-only deployments (30 November): the new `AJANDB_ENGINES` setting (see `webapp/.env.example`) lists the engines a server offers, default first. With `AJANDB_ENGINES=vision`, the Data Store form shows only the Vision model, and the server uses it when no engine is sent and refuses Classical OCR. Without the setting, both are offered as before, and each browser now gets back the engine it picked last.

Sign-in page (30 November, first deployment): the tester password used the browser's built-in HTTP Basic pop-up. On the first real server (Lightsail, behind Caddy) the browser showed a blank page with no box at all, even though the server answered correctly (a `401` with `WWW-Authenticate: Basic`). Some browsers, and the in-app browsers of chat apps such as LINE where testers tap links, don't show that pop-up.
- **What testers see now:** opening a page gives the app's own sign-in page (no `WWW-Authenticate` header).
- **The password, once right,** is kept as an HttpOnly cookie for 30 days. The cookie is derived from the password, so changing the password signs everyone out. It's marked Secure behind HTTPS.
- **Other requests:** API calls get a plain JSON `401`. Scripts can still send HTTP Basic.

Tester feedback (3 December, "To Ask AjanDB"), checked against the tester's screenshots before fixing:
- **Red marks hid the handwriting** ("unreadable pages" 1, 6, 19, 58). The vision model's doubtful words each carried their whole block's box, and every word drew its own see-through fill. A block with 4–5 doubtful words was 85–90% covered; the colours measured in the screenshots matched that stacking to within 1–2 levels. Now there is one outline per place on the scan (`scanRegions` in render.js), with no fill, in the colour of the worst part. The part being checked is drawn thicker. Clicking an outline steps through its parts, and **Hide marks** shows the plain scan.
- **No way back to a page approved by mistake.** **◀ Previous page** opens the last page saved before the one on screen (`GET /api/review/{id}/saved-page?before=N`, `review.saved_page`), with its scan. Save changes (Ctrl+Enter) updates it, and you return to the waiting page with its unsaved edits intact. Approve can't fire meanwhile.
- **Handwriting crops and "(draft transcription)" labels** cluttered the text and the Word file. Handwriting the vision model read is now stored as plain text (`convert._merge_transcribed_handwriting`), and the page is still flagged for review. A crop stays only where nothing was read. Exports of older pages drop the crop where its reading follows, and drop the label (`convert.without_review_clutter`).

New tests: `tests/js/review-pages.test.js`, `scanRegions` in `render.test.js`, and cases in `test_convert.py`, `test_review.py` and `test_main.py`.

A code review of that work then fixed:
- **Previous page while Approve or Skip was in flight** let a late answer replace the page being corrected. It's now blocked, and a late answer is dropped.
- **A second opinion arriving over a saved page:** it's now held back until you return to the page it's about.
- **Hide marks broke stepping to a part on the scan.** The outlines now use `visibility: hidden`.
- **Leaving a saved page with unsaved corrections** now asks first.
- **The verify panel** comes back on Back.
- **Exports dropped a low-confidence-region image** that preceded a "(draft transcription)". Only handwriting crops are dropped now.
- **The sign-in template's placeholders** are now filled in a safe order.
- **A confident handwriting reading had no part to settle.** The page stayed flagged after review, which blocks the final Word export. It's now one "check" part (`handwriting-read` span, a quiet blue in the text, legend, badge and outline), and "Looks right" clears the flag as before.
- **Not changed:** login throttling. The generated tester password (24 random hex characters) can't be guessed.

Follow-up the same day, after a local run of the 1-page test file. GPT-6 Luna read none of its handwriting: every block came back as a picture. GPT-6.2 Sol read it all. Changes:
- **Catalog:** `models.py` now marks the models to read handwriting with (`handwriting: true`). These are each provider's recommended and most capable model.
- **Data Store form:** picking any other listed model shows a note naming them (`renderHandwritingNote` in app.js).
- **Not shown:** for a typed-in model id, or when the list marks no models.

The owner's feedback the same day ("Jip"): keep QnA as its own tab, give it a model picker, add a way to stop a review and carry on later, and add Grok (the tester uses it). Provider facts were checked on docs.x.ai (now docs.grok.com) and developers.openai.com.

**Grok (xAI) is a third provider.**
- **Key:** set in the API keys menu, kept in the browser like the others. `XAI_API_KEY` is the server-side fallback.
- **Format checks:** xAI documents no key format. So `_check_client_key` and `apiKeyProblem` only catch an Anthropic or OpenAI key pasted into the xAI field.
- **Models:** `grok-4.7` (recommended; tagged for handwriting under the rule, not yet tested on slips) and `grok-4.3` (cheaper).
- **Pages:** Grok reads pages through `vision_ocr._call_xai`, which uses the OpenAI SDK pointed at `api.x.ai`. It goes through the Responses API with `store=False`; by default xAI keeps every response for 30 days.
- **Text features:** categories and Data Generation call Grok through the new `backend/responses_api.py`, also with `store=False`.
- **Wiring:** every request type gained `xai_api_key`, and `_resolve_client_key` takes it.

**QnA has a model picker.**
- **Choices:** Claude, GPT or Grok; the default is still Claude Opus 5.5.
- **Saved per document:** a document keeps its provider and model in two new columns, `qna_documents.provider` / `model`, added on startup. A retry uses the same model. Older documents count as Claude Opus 5.5.
- **Readers:** GPT and Grok use the Responses API's structured output (`responses.parse`, `text_format=PageTranscription`, `store=False`). GPT also gets reasoning effort `high`.
- **Claude settings:** a Claude model gets `effort` only if the catalog lists it, and the server-side fallback only if it supports one (`models.CLAUDE_FALLBACK_MODELS`).
- **Failures:** a declined or cut-off answer becomes a failed page, which can be retried.
- **Why:** QnA used to refuse an upload without an Anthropic key, which is what the user hit while testing with GPT.

**Finish later.** "Cancel review" became **Finish later**.
- **Draft:** the page on screen, with its edits and tick, is kept as a `draft` in the review's resume settings (`sources.save_draft`). `review.resume` shows it again without reading the page a second time. The draft is dropped once the review moves past that page.
- **Unfinished reviews:** Data Store gets an **Unfinished reviews** card, listing each review with *next page · saved · model* and Resume / Discard buttons.
  - Endpoints: `GET /api/reviews/unfinished`, `POST /api/reviews/resume`, `POST /api/reviews/discard`. These work before any page is approved, when there's no book yet.
  - The resume settings now record their book and time, so they can be listed by name. Settings written by older versions are matched against the library.
- **QnA:** QnA already kept each page once it was saved or marked done; its heading now says so.
- **Pointer:** Data Store's heading points handwritten question slips to the QnA tab.

New tests:
- **New file:** `tests/js/finish-later.test.js`.
- **Pipeline:** Grok cases in the pipeline's `test_vision_ocr.py`.
- **Webapp:** cases in `test_qna.py`, `test_review.py`, `test_main.py`, `test_categorize.py`, `test_book_compiler.py` and `test_sources.py`.
- **Test harness:** the fake DOM's `querySelector` now returns the same element for the same selector, so a test can click a button inside a list item.

A review pass over that work then fixed the following.
- **Finish later pressed while Approve was still reading the next page** tore the session down under the read: the paid-for page was lost, and resuming went back to the page already approved.
  - Approve, Skip, Retry and Finish later now take a per-session lock (`review._locked`), so Finish later waits and keeps that next page.
  - The browser waits for the request in flight too (`reviewInFlight`), and an Approve answering after its review has ended no longer brings the panel back.
- **A failed read left the resume point on the page just approved.** `_advance` now records progress before reading the next page.
- **A review still open on the server**, after a browser reload or in another window, was listed as unfinished, and Resume started a second session beside it.
  - `review.end_open_sessions` now closes the old session (Discard too), and the page it had waiting is shown rather than read again.
  - The list marks such reviews `open_now`.
- **Resuming a Classical OCR review** checked API keys it never uses.
- **QnA accepted a model of another provider**, which would have failed every page. It's now refused up front.
- **A failed Resume** showed in a toast that faded. The error now stays on the review's row.
- **Grok text calls** sent the prompt as a bare string, a form only OpenAI documents. They now use the message list xAI's docs show.
- **Wording:**
  - Two-provider wording updated in docs, comments and `deploy.sh`.
  - QnA's legend said "Claude wasn't sure".
  - A missing model list called Grok "Claude".

Asked afterwards: can someone resuming another person's unfinished review spend that person's API key? No. Keys are never written anywhere on the server. The resume settings and the draft don't hold one, and neither does the database. The key lives only in each browser, and in memory while that person's own review is open.
- **Resuming:** the kept page is shown without a new read, so nobody is billed for it. Every page after that is read with the resumer's key.
- **QnA:** a QnA retry is billed to whoever presses Retry.
- **Tests:** `test_a_review_carried_on_by_someone_else_never_uses_the_first_persons_key` and the QnA retry test pin this down.
- **Taking over an open review:** resuming a review that's open right now closes it there, and its unsaved edits would be lost. Resume now asks first, since that could be someone else at work.

Tester report, 4 December: on a scanned book page read by GPT-6.2 Sol, a doubtful word's outline framed most of the page, its edges cutting through the letters.

**Cause.** A vision model gives one approximate box per paragraph, and every doubtful word carried that box. On handwritten slips the blocks were small, so it went unnoticed.

**Fix**, in `pipeline/text_lines.py`. It is local image work: no model call, nothing billed.
- **Finding lines:**
  - The page's text is cut into stretches at clear blank bands, such as between two slips.
  - In each stretch, lines are found from the ink profile, smoothed at the text's own line spacing. That spacing comes from how the profile repeats, capped by the letters' size.
  - This means vowel and tone marks blend into their line, touching handwritten lines still split at the dip between them, and a short one-word line makes its own peak.
  - A line far taller than the rest is split again at its own scale.
- **Telling ink from paper:** the ink level is set from the darkest ink in view. Pale pencil is read, while the back page showing through thin book paper is ignored.
  - Solid dark areas (scanner borders, black bars) are removed first.
  - A narrow or hairline item set apart above or below a line (a page number, the scan's edge) is trimmed off it.
  - A line's width spans wide justified word gaps but leaves out stray specks.
- **Sharing lines between blocks (`lines_per_block`):** a model's paragraph boxes are only rough. GPT-6.2 Sol's box for the second paragraph started at the top of the page; others sit a line off. So the page's lines are shared out between the blocks in reading order, by how much text each holds, with nearness to a block's box only breaking ties. Text in columns falls back to sharing only the lines two boxes both claim.
- **Using it:** `main_vision` frames each text block just outside its lines and keeps `line_boxes`. `convert._phrase_box` outlines a doubtful word on the line(s) it falls on, placed by where it comes in the text; near a line break, both lines.
- **Checked:**
  - **The book page (13 lines):** 8 kinds of wrong model box, the real GPT case included, put "ทีวี วิทยุ" on its two lines every time.
  - **The tester's slip:** every block is on its own line.
  - **The 58-slip file:** 15 pages drawn and checked by eye, covering pen, pale pencil, a dark scan and dense writing.
- **Known limit:** very dense, sloping handwriting (slip page 12) can still merge two lines into one outline.
- **Bug found by the new test:** `line_for_span` floored widths at 1, which equalised page-fraction widths. It's now a tiny floor.

Suites after these fixes: **423 passed** (webapp; one of these runs all 109 Node frontend tests) and **82 passed** (pipeline).

Follow-up, same day: on the smudged test page the outlines were on the right lines, but each one was the whole line's width. "[อ่านไม่ออก]ความรู้สึก", at the end of one line, was also outlined together with the next line, because placing a phrase by where it comes in the text can't tell which side of a line break it falls near the end. The tester expected the outline to match the highlighted text exactly.

**Fix:** a new `pipeline/word_boxes.py` places each doubtful phrase letter by letter. It's local work: Tesseract on the machine, no model call, nothing billed, about 0.5 s for that page.
- **Reading:** Tesseract reads each line of a block that has doubtful phrases, plus the line either side, since the line sharing can be a line off. The crop is in black and white: on the grey of the back page showing through, Tesseract read one clean line as nonsense. Its reading is used only for where each letter sits.
- **Lining up:** the model's text is lined up with that reading (difflib). Spaces are ignored, "ำ" and "แ" are spelt as Tesseract spells them, Thai digits count as 0–9, and a "[อ่านไม่ออก]" placeholder matches nothing. Runs of under 3 agreeing letters, and short runs at either end that the reading had to jump to, are dropped as chance matches.
- **Placing:** a phrase runs from its first letter to its last. A part Tesseract couldn't read, such as a smudge, lies between the agreed letters on either side. At a line's end or start it reaches the block's own text edge, since a pale smudge there isn't ink to the line finder. A phrase that runs over a line break gets one box per line.
- **Edges:** each side is moved to the middle of the nearest blank gap between letters, measured on the scan in the band the letters' bodies share, because Thai marks above and below hang over the gaps. Tesseract's letter boxes are a few pixels out, and it gave a "j" no width at all.
- **Falling back:** when under half the model's letters agree, as with handwriting Tesseract can't read, nothing is placed and the whole-line outline stays. The same happens when a phrase would cover more lines than its length could fill, or Tesseract is missing.
- **Using it:** `main_vision` keeps `unsure_boxes` per text item. Its sides already sit in the gaps, so only the top and bottom are padded. `convert` gives each doubtful span `boxes`, one per line, with `box` as the box around them. On the review screen, `confidenceRanges` and `scanRegions` carry `boxes`, `layoutScanBoxes` draws an outline per line, and *Next part* scrolls to and pulses all of a part's outlines.
- **Checked:**
  - **The smudged page, in the real review screen:** all four doubtful phrases are outlined on just their words. That includes "เป็นผู้มี[smudge]" at a line's end with "การเป็นผู้มีปัญญา" on the next line, and the smudge on "ทีวี / วิทยุ" split across a line break. GPT's whole-page box for paragraph 2 gives the same result.
  - **Line sharing a line off:** with a line wrongly given to either paragraph, the boxes moved by at most 8 px at a line end.
  - **The tester's handwritten slip:** this correctly falls back to whole lines.
- **Tests:** `tests/test_word_boxes.py` (8 tests) covers a phrase in a line, a phrase over a line break, a smudge, a reading that doesn't match, no Tesseract, the letter spelling and the chance-match filter. It adds a `main_vision` test on the sample PDF's scanned page, a `convert` test, and 3 frontend tests.
- **Limit:** handwriting still gets whole-line outlines.

Suites now: **424 passed** (webapp, including 112 Node frontend tests) and **91 passed** (pipeline).

## Findings, ordered by priority

### 1. P1 — Stored content can execute JavaScript in the app

Locations: `webapp/frontend/app.js:252`, `:259`, `:921`, `:926`, `:1145`, `:1349`; `webapp/backend/db.py:405`.

Search inserts `doc.snippet` directly into `innerHTML`. SQLite's snippet function adds highlights but does not escape HTML already present in a document. Separately, the Markdown image renderer interpolates an unescaped image URL into `src`. Its `/images/` prefix restriction still permits a quote followed by an event attribute. The `escapeHtml` helper escapes a text node, which also makes it unsuitable for quoted attributes such as image alt text and label attributes.

**Evidence:** a temporary document containing an inert JavaScript marker produced a search snippet with the original `<img ... onerror=...>` intact. Running the actual Markdown renderer in Node also emitted an injected `onerror` attribute. These were output-level reproductions; no payload was executed in the user's browser.

**Impact:** importing or viewing untrusted content can give that content access to browser-stored provider keys and same-origin library actions.

**Fix:** construct DOM elements with `textContent`, `.src`, and `.alt`; restrict image paths to the expected generated filename format. Render search highlighting from text plus match offsets, or strictly sanitize the intended `<mark>` elements. Add a Content Security Policy as a second layer. Add regression coverage for search snippets, image links, alt text, and labels.

### 2. P1 — A supplied speech region can redirect a credential-bearing request

Locations: `webapp/backend/tts.py:51`, `:66`, `:76`; `webapp/backend/main.py:425`.

The API accepts an arbitrary Azure region and inserts it into `https://{region}.api.cognitive.microsoft.com/...`. A value containing a slash changes the destination hostname. If the browser omits a speech key, the app can attach its server-configured Azure key to that destination.

**Evidence:** with `requests.post` mocked, the region `review.invalid/` produced a request to host `review.invalid` carrying the subscription-key header. Only a fake credential was used; no outbound request occurred.

**Fix:** accept supported region identifiers only and construct service URLs from server-controlled values. Reject paths, userinfo, query strings, and ports; constrain redirects as well. Test both speech-token and synthesis destinations.

### 3. P1 — Different documents with the same name and page count become one book

Locations: `webapp/backend/db.py:180`, `:203`, `:263`; `webapp/backend/originals.py:34`, `:45`; `webapp/backend/sources.py:38`.

Book identity is `(source_filename, total_pages)`. Two unrelated PDFs called `notes.pdf`, each with ten pages, share the same book, labels, approval flag, original-file location, and resume location. Latest-page selection can assemble a mixture of uploads. `originals.save()` keeps the first file even when the displayed text comes from a later upload.

**Evidence:** two distinct same-name, one-page inserts produced one book. The displayed text was from the second insertion, while the retained original still contained the first file's bytes.

**Fix:** introduce an immutable document ID, content hash, and explicit version ID. Reference those IDs from pages, labels, originals, and jobs. Make replacement/versioning a deliberate operation and migrate existing records with a backup and collision report.

### 4. P1 — QnA can discard unsaved corrections during normal viewing

Locations: `webapp/frontend/app.js:1459`, `:1549`, `:1553`, `:1573`, `:1628`.

The image toggle calls `showQnaPage()`, which reloads every editor field from the last saved page object. Page navigation has the same behavior. Finishing a background QnA job can also reopen the document while a user is editing it.

**Evidence:** a Node harness executed the actual `showQnaPage()` with an unsaved correction in the editor; it replaced the correction with saved text. The image-toggle handler calls this exact function.

**Fix:** separate image rendering from editor loading. Keep drafts by page ID, track dirty state, and autosave or request a save/discard choice before navigation. Preserve drafts during polling refreshes. Add browser interaction tests for toggling images, changing pages, and job completion while typing.

### 5. P1 — Concurrent QnA retries duplicate paid work and can overwrite review

Locations: `webapp/backend/main.py:955`, `:989`; `webapp/backend/qna.py:230`; `webapp/backend/db.py:470`, `:481`; `webapp/frontend/app.js:1425`.

Retry starts another job without checking whether that document already has one running. Pages remain `pending` while a provider call is in progress, so another job can select them. The resulting save updates the row unconditionally, including its review status and text.

**Evidence:** two concurrent jobs against one temporary pending page made two mocked provider calls and both reported success. The unconditional update also creates a path for a later response to overwrite a human correction made after the first response.

**Fix:** atomically claim pages with a processing state and job lease, allow one active job per document, and conditionally save only for the current lease/version. Disable retry while work is active, but enforce the rule on the server too. Make cancellation and deletion coordinate with workers.

### 6. P2 — Search and generated content can use superseded text

Locations: `webapp/backend/db.py:396`; `webapp/backend/book_compiler.py:141`.

Book browsing uses the latest page revision, but full-text search queries every historical row. Generation retrieves those search hits, so corrected or superseded content can reappear in generated results.

**Evidence:** after replacing a page containing `obsoleteword`, book browsing showed the replacement, but searching `obsoleteword` still returned the old page.

**Fix:** define the active document version once and use it consistently for browsing, search, generation, and export. Keep history available through an explicit history view.

### 7. P2 — Conversion silently loses document structure and content

Locations: `pdf_to_docx_pipeline/pipeline/extract.py:46`; `webapp/backend/convert.py:275`.

Native PDF extraction joins all spans from all lines without a separator. DOCX conversion reads only `Document.paragraphs`, omitting tables and embedded images.

**Evidence:** a two-line PDF containing `First line` and `Second line` became `First lineSecond line`. A DOCX containing an important table and no body paragraphs became `*[Empty file]*`.

**Fix:** preserve line boundaries and reading order in PDFs. Traverse Word paragraphs and tables in document order, retain images, and flag unsupported content instead of reporting an empty successful conversion. Add real multi-column, table, Thai, and mixed-image fixtures.

### 8. P2 — Starting page review blocks the main request loop

Locations: `webapp/backend/main.py:298`, `:330`, `:335`.

`review_start()` is an async route but directly performs synchronous file copying and `review.start()`. The latter can run OCR, provider requests, and validation. Other work on that process's event loop waits for these operations to finish.

**Evidence:** substituting a 200 ms conversion delayed a separately scheduled 20 ms asyncio timer to approximately 202 ms.

**Fix:** put conversion behind the same queued-job interface as uploads, or explicitly offload the synchronous operation to a bounded worker pool. Keep request handlers short and make request cancellation independent of durable job state.

### 9. P2 — Some jobs remain “processing” forever; long work lacks durable recovery

Locations: `webapp/backend/main.py:152`, `:179`, `:198`, `:839`, `:130`, `:260`; `webapp/frontend/app.js:164`, `:1313`.

The upload exception handler covers conversion, but database connection/insertion happens afterward. Content generation opens its database connection before its exception handler. Failures there can terminate the thread without setting a terminal job state. Cleanup can also raise. The browser polling loops have no deadline or recovery path. Jobs/logs stay in memory without expiry, and each request starts an unrestricted daemon thread. Bulk conversion saves the document only after the whole conversion finishes.

**Evidence:** injecting a database connection failure after successful conversion left the upload job in `processing`.

**Fix:** wrap the complete lifecycle, including persistence and cleanup, in a job runner that always records success/failure. Persist jobs and per-page results, checkpoint paid work, bound concurrency, and add cancellation, retry policy, progress expiry, and log retention. SQLite can support an initial local job queue; a separate service is not required merely to fix this.

### 10. P1 for image/video availability — The image integration targets a retired model

Locations: `webapp/backend/content_studio.py:42`, `:75`, `:129`; provider defaults also appear in `book_compiler.py`, `categorize.py`, and `pipeline/vision_ocr.py`.

Image generation, and therefore the image stage of video generation, is hardcoded to `dall-e-3`. Official OpenAI documentation lists its removal on **12 May 2026**, before this review. The same documentation schedules specified GPT-4o snapshots for removal on **14 January 2027**. [Official OpenAI deprecations](https://developers.openai.com/api/docs/deprecations).

Model defaults are also scattered and inconsistent: `book_compiler.py:48` and `categorize.py:25` default to `claude-sonnet-5`, while `qna.py:45` pins `claude-opus-5-5`. The current Sonnet generation is `claude-sonnet-5-5`.

**Fix:** migrate the image integration to a supported model and its request/response contract; do not assume replacing the model string alone is sufficient. Centralize per-feature model settings in one module, expose the selected model in the UI, and add an opt-in provider compatibility check. Review which snapshot the GPT-4o alias resolves to and schedule its migration.

Existing image tests use fake provider clients, so their success does not establish current provider availability. No paid provider requests were made during this review.

### 11. P2 — Credential handling differs between features and provides little guidance

Locations: `webapp/frontend/app.js:23`, `:35`, `:62`; `webapp/backend/main.py:103`; `webapp/backend/content_studio.py:58`; `webapp/backend/review.py:116`, `:317`.

Any pasted value is saved immediately and sent as a key. A browser value takes priority over the environment, even if it is clearly malformed. This explains why accidental terminal text can persist across refreshes. Separately, image generation rejects an absent argument without reading `OPENAI_API_KEY`, despite its own error message promising that fallback. Automatic cross-provider/ensemble checks read environment keys rather than both browser keys, so enabling those checkboxes with keys entered in the panel can silently skip the checks.

**Evidence:** a fake `OPENAI_API_KEY` in the process environment did not satisfy `generate_image(..., api_key=None)`; the function rejected it before creating a client. Other precedence differences are visible in the call paths.

**Fix:** use one credential resolver per provider and feature. Show whether a key comes from the browser or server without revealing it. Reject obvious paste mistakes such as multiline terminal output, offer an explicit connection test, and present concise provider-specific authentication/billing/access errors. Treat local format checks as usability checks, not proof a key is valid. Make remembering a key optional and keep server-held credentials out of browser-readable storage.

### 12. P2 — Thai search misses words inside ordinary unspaced phrases

Locations: `webapp/backend/db.py:51`, `:385`; `webapp/backend/book_compiler.py:131`; `webapp/backend/ensemble_verify.py:32`.

The search index uses default FTS tokenization and the query logic splits on whitespace. Thai text normally needs word segmentation; provider agreement also currently treats unspaced phrases as single tokens.

**Evidence:** a stored Thai phrase containing `ประเทศไทย` returned zero search results for that contained term in a temporary database.

**Fix:** maintain a separate normalized/tokenized search representation while preserving original text verbatim. Apply compatible Thai segmentation to queries and indexed text, and rebuild the index through a migration. Use Thai-aware alignment for review diffs. Evaluate Thai retrieval on representative documents before adding semantic search; embeddings would not repair the current version-selection bugs.

### 13. P2 — Vision output needs schema and geometry validation

Locations: `pdf_to_docx_pipeline/pipeline/vision_ocr.py:175`, `:208`, `:227`, `:275`; `pdf_to_docx_pipeline/pipeline/main_vision.py:23`.

Vision responses are manually parsed/repaired JSON. Successfully parsing JSON does not validate block types, confidence ranges, required fields, or bounding-box order. `_crop_png()` calls OpenCV before checking whether the crop is empty. Responses also have fixed output limits without explicit truncation handling in these call sites.

**Evidence:** a reversed bounding box produced an OpenCV exception rather than a handled invalid-region result.

**Fix:** validate a typed response schema, use provider-supported structured output where appropriate, validate and clamp coordinates, and check empty crops before encoding. Handle incomplete/refused responses explicitly and preserve recoverable page results. Retain human review because valid structured output is not a guarantee of accurate transcription.

## Further improvements

| Area | Concrete next change | Why it matters |
| --- | --- | --- |
| Review recovery | Save a durable decision for each approved/skipped page before converting the next; add per-session locking and request idempotency. | `review.py:562` checkpoints only after the next conversion succeeds, while `:604` clears the current pending page earlier. A failed next conversion followed by restart can revisit already-approved work. The registry lock does not serialize session mutations. |
| Review completion | Preserve a way to revisit skipped pages and first-page sessions. | Completing a review deletes its resumable source even if pages were skipped (`review.py:545`). A session abandoned before any page is saved has no book row through which the UI can resume it. |
| Upload bounds | Enforce byte, page, rendered-pixel, and concurrent-job limits; validate limits before starting work. | Several routes copy arbitrary uploads, and DPI alone does not bound raster size. Rendering an enormous PDF can exhaust a local PC. |
| Database growth | Add version-aware indexes and pagination; move schema initialization into startup/versioned migrations. | The latest-page query performs correlated lookups without a matching composite index, and list endpoints return the full library. Every connection currently executes schema initialization. |
| Backups | Add a consistent backup/restore command for SQLite plus originals, sources, and generated assets; test restoration. | The library spans a database and files. A database-only backup cannot restore the whole application. |
| OCR routing | Detect mixed scanned/native regions and low-quality text layers rather than relying only on a 12-character page threshold. | A page with a selectable header and scanned body can bypass the OCR/vision path for the body. See `pipeline/extract.py:32` and `pipeline/main_vision.py:62`. |
| AI cost and provenance | Record model, prompt version, usage, page status, and retry count for all paid operations; estimate cost before starting a batch. | QnA retains useful token metadata, but other paths lack equivalent accounting. The UI's fixed per-page cost text is not a job-specific estimate. |
| Generated citations | Track source IDs/spans and validate quoted text against the stored source. | Prompt instructions alone do not enforce the app's promise to preserve quoted wording. |
| Chunked imports | Bind resume state to file content/version, destination database, and processing settings; write it atomically. | `scripts/chunked_upload.py:48` keys state only by the source path. Replacing the file or using another database with `--resume` can skip work that is not present in the intended destination. |
| Frontend errors | Add a shared fetch helper with status/content-type checks, retryable polling errors, and timeouts. | Search and several QnA actions assume JSON success; transient errors can stop progress or leave an ambiguous UI. |
| Accessibility | Label the search/review inputs, expose status updates through live regions, and add keyboard support to spelling suggestions. | The interface has useful labels in places but lacks consistent navigation and status feedback. |
| Test setup | Make the suites self-contained: have `conftest.py` locate fonts/FFmpeg/Tesseract (or skip with a clear reason), and document a one-line test command. | On a fresh Windows shell the suites report **98 failed** (webapp) and **14 errors** (pipeline). Causes: `make_test_pdf.py:20` defaults to a Linux font path, and FFmpeg/Tesseract are not on PATH. They pass only after manually setting `TEST_PDF_FONT_DIR=webapp/.tools/fonts` and adding both tools to PATH. Substituting a Windows font such as Arial is not enough: its spaces extract as U+00A0 and break text assertions. |
| Deployment | Lock Python dependency versions, add Windows/Linux CI, health/readiness checks, and a documented service restart procedure. | The requirements are largely unpinned and there is no tracked CI workflow. The Windows launcher handles local startup but is not an automatic service manager. |
| Hosting | Before enabling public access, define authentication, authorization, TLS, request throttling, and data ownership. | The current password is optional and shared. It suits a controlled local/tester workflow, not independent user libraries. |
| Maintenance | Split API routes by uploads/review/library/QnA/generation and browser code by feature; share provider configuration and job handling. | `main.py` and `app.js` have grown into large integration files where the inconsistencies above recur. A framework rewrite is not required to make these changes. |

## Suggested delivery order

1. **Protect work and credentials:** fix findings 1–5; add regression tests for unsafe rendering, speech URLs, document collisions, unsaved QnA edits, and concurrent retries.
2. **Make conversion trustworthy:** correct active-version search, PDF line handling, DOCX tables/images, Thai tokenization, and typed vision output.
3. **Make jobs recoverable:** move blocking conversion off the event loop, persist page/job state, add atomic claims, bounds, retries, cancellation, and cleanup.
4. **Improve AI setup and operations:** unify key/model configuration, migrate the image integration, add usage visibility, backups, dependency locking, CI, and deployment health checks.

For the fastest visible UX improvement, add clear key validation and provider error messages alongside the first stage. That directly addresses the recent incorrect-key failure, but it should accompany the unsafe-rendering fixes because keys are currently browser-readable.

## Verification and limits

- Webapp suite: **299 passed, 5 failed** initially. All five failures were caused by the review shell not inheriting the installed FFmpeg PATH. Re-running the complete media module with the correct PATH produced **7 passed**, covering all five failures. Thus all **304 distinct webapp tests** passed across those runs.
- PDF pipeline suite: **48 passed**. Total existing cases verified: **352**.
- Independent re-run (second reviewer, same day): **304 passed** (webapp) and **48 passed** (pipeline), with `TEST_PDF_FONT_DIR=webapp/.tools/fonts`, and FFmpeg 9.0.1 (WinGet) and `C:\Program Files\Tesseract-OCR` on PATH. All 13 findings above were re-checked against the cited source lines.
- Additional isolated reproductions verified document collisions, stale originals/search, unsafe search/Markdown output, discarded QnA edits, duplicate QnA processing, event-loop blocking, stuck jobs after database failure, speech URL redirection, missing image-key environment fallback, Thai search misses, native PDF line concatenation, ignored Word tables, and invalid crop handling.
- Reproductions used temporary databases/files, fake credentials, mocked provider calls, and Node function harnesses. They did not modify the user's library or make paid model calls.
- This was source review and targeted execution, not a full interactive browser audit, load test, hosted deployment audit, or authenticated live test of every provider/model. Anthropic account/model access was not verified.
- The review adds this report. The existing Windows setup edits predate the review; application fixes remain to be implemented.
