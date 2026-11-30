// The friendlier flows, driven through the real app.js handlers
// (tests/js/fake-dom.js): a Data Store form that follows the chosen file, a
// job card instead of a raw log, review focus mode, the library's filters,
// search results that open, Data Generation's model picker and formatted
// result, QnA's progress, and the tab that survives a refresh.
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const CATALOG = {
  providers: [{ id: "anthropic", label: "Claude (Anthropic)" }, { id: "openai", label: "GPT (OpenAI)" }],
  models: {
    anthropic: [
      { id: "claude-opus-5-5", label: "Claude Opus 5.5 (recommended)", description: "Very accurate on messy pages - $4 / $20." },
      { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 (faster)", description: "Faster - $2 / $10." },
    ],
    openai: [{ id: "gpt-6.2-sol", label: "GPT-6.2 Sol (recommended)", description: "Balanced - $2 / $10." }],
  },
  defaults: { anthropic: "claude-opus-5-5", openai: "gpt-6.2-sol" },
  retiring: [],
};

// Resolves once `check()` is true (the job cards poll on real timers).
async function waitFor(check, timeout = 6000) {
  const deadline = Date.now() + timeout;
  while (!check()) {
    if (Date.now() > deadline) throw new Error("timed out waiting");
    await new Promise((r) => setTimeout(r, 20));
  }
}

async function setup(routes = {}, options = {}) {
  const app = loadApp({ "/api/books": [], "/api/models": CATALOG, ...routes }, options);
  await app.settle();
  return app;
}

async function chooseFile(app, file, inputId = "file-input") {
  app.$(inputId).files = [file];
  await app.$(inputId).fire("change");
}

const hidden = (app, id) => app.$(id).classList.contains("hidden");

test("the Data Store form follows the chosen file", async () => {
  const app = await setup();
  assert.equal(app.$("upload-footer-hint").textContent, "Choose a file to begin.");
  assert.equal(app.$("upload-btn").textContent, "Upload & convert");
  assert.equal(hidden(app, "review-suboptions"), true, "review's own options wait for review");

  // A Markdown file has no pages to read or review.
  await chooseFile(app, { name: "notes.md", size: 578 });
  assert.equal(app.$("file-dropzone").classList.contains("has-file"), true);
  assert.equal(app.$("file-chosen-badge").textContent, "MD");
  assert.equal(app.$("file-chosen-badge").className, "file-badge file-badge-md");
  assert.equal(app.$("file-chosen-meta").textContent, "578 B · stored as it is - nothing to read");
  assert.equal(hidden(app, "engine-choices"), true);
  assert.match(app.$("scan-section-note").textContent, /^Markdown files are stored as they are/);
  assert.equal(app.$("review-mode-checkbox").disabled, true);
  assert.equal(app.$("upload-btn").textContent, "Add to library");

  // A PDF brings them back; ticking review shows its options and says so.
  await chooseFile(app, { name: "scan.pdf", size: 8063858 });
  assert.equal(hidden(app, "engine-choices"), false);
  assert.equal(hidden(app, "scan-section-note"), true);
  assert.equal(app.$("review-mode-checkbox").disabled, false);
  app.$("review-mode-checkbox").checked = true;
  await app.$("review-mode-checkbox").fire("change");
  assert.equal(hidden(app, "review-suboptions"), false);
  assert.equal(app.$("auto-validate-checkbox").disabled, false);
  assert.equal(app.$("upload-btn").textContent, "Start review");
  assert.equal(app.$("upload-footer-hint").textContent,
    "Pages are read on this computer - free. You'll check each page before it's saved.");

  // The vision model: the footer names the model each page goes to.
  app.$("engine-vision").checked = true;
  await app.$("engine-vision").fire("change");
  assert.match(app.$("upload-footer-hint").textContent, /^Each page goes to Claude Opus 5\.5, /);
});

test("a file of the wrong kind is refused at once, and × empties the box", async () => {
  const app = await setup();
  await chooseFile(app, { name: "photo.jpg", size: 1000 });
  assert.equal(hidden(app, "file-error"), false);
  assert.match(app.$("file-error").textContent, /^photo\.jpg can't be added here - choose a PDF, Word, Text or Markdown file\.$/);
  assert.equal(app.$("file-input").value, "", "the picker is emptied");

  await chooseFile(app, { name: "scan.pdf", size: 10 });
  assert.equal(hidden(app, "file-error"), true);
  app.$("file-input").value = "";
  app.$("file-input").files = [];
  await app.$("file-clear-btn").fire("click");
  assert.equal(app.$("file-dropzone").classList.contains("has-file"), false);
  assert.equal(app.$("upload-footer-hint").textContent, "Choose a file to begin.");
});

test("Upload with no file points at the box instead of failing", async () => {
  const app = await setup();
  await app.$("upload-btn").fire("click");
  assert.equal(hidden(app, "file-error"), false);
  assert.match(app.$("file-error").textContent, /^Choose a file first/);
  assert.equal(app.$("file-dropzone").classList.contains("is-error"), true);
  assert.equal(app.requests.filter((r) => r.method === "POST").length, 0);
});

test("an upload shows how far it's got, then a summary that leads to the book", async () => {
  let polls = 0;
  const book = { id: 9, source_filename: "talks.pdf", category: "Talks", labels: {}, needs_review_count: 1,
    pages_stored: 3, total_pages: 3, ready_for_publish: 0, resumable: false, last_uploaded_at: "2026-11-29" };
  const app = await setup({
    "POST /api/upload": { job_id: "j1", status: "processing" },
    "/api/upload/j1": () => (++polls === 1
      ? { status: "processing", log: ["Starting: talks.pdf", "Converting page 2/3..."] }
      : { status: "done", log: ["Done"], source_filename: "talks.pdf", category: "Talks",
          chunks: [1, 2, 3].map((n) => ({ id: n, page_number: n, markdown: `page ${n}`, confidence: 90, needs_review: n === 2 })) }),
    "/api/books": () => (polls > 1 ? [book, { ...book, id: 10, source_filename: "other.pdf" }] : []),
  });
  await chooseFile(app, { name: "talks.pdf", size: 100 });
  const click = app.$("upload-btn").fire("click");
  assert.equal(app.$("upload-job").classList.contains("is-running"), true);
  assert.equal(app.$("upload-job-title").textContent, "Converting talks.pdf");

  await waitFor(() => polls === 1 && /Page 2 of 3/.test(app.$("upload-job-meta").textContent));
  assert.equal(app.$("upload-job-bar").style.width, "33%", "page 2 is being read, so 1 of 3 is done");
  await click;

  assert.equal(app.$("upload-job").classList.contains("is-done"), true);
  assert.equal(app.$("upload-job-title").textContent, "Saved talks.pdf");
  assert.equal(app.$("upload-job-meta").textContent, "3 pages · Talks · 1 page to check");
  assert.equal(app.$("upload-chunks").children.length, 3);
  const actions = app.$("upload-job-actions").children;
  assert.deepEqual(actions.map((b) => b.textContent), ["Show in library", "Add another file"]);

  await actions[0].fire("click");  // "Show in library": the library, narrowed to that book
  await app.settle();
  assert.equal(app.$("library-filter").value, "talks.pdf");
  assert.equal(app.$("books-list").children.length, 1);
});

const PAGE = {
  page_number: 1, markdown: "Some text", confidence: 90, needs_review: false, flagged_snippets: [],
  typos: [], image_base64: "", ensemble_diff: null, agreement_pct: null, confidence_spans: [],
};

test("a review takes the screen: the form folds away and the panel says where it is", async () => {
  let release;
  let approveFails = false;
  const app = await setup({
    "POST /api/review/start": { session_id: "s1", total_pages: 3, page: PAGE, log: [],
      converted_with: { engine: "classical", provider: null, model: null } },
    "POST /api/review/s1/approve": () => (approveFails
      ? { status: 503, json: { detail: "the model is busy" } }
      : new Promise((resolve) => { release = () => resolve({ done: false, page: { ...PAGE, page_number: 2 }, log: [] }); })),
    "POST /api/review/s1/cancel": { total_saved: 1, log: [] },
  });
  await app.eval("startReview({ name: 'scan.pdf' })");
  assert.equal(hidden(app, "upload-form-card"), true);
  assert.equal(app.$("review-file-name").textContent, "scan.pdf");
  assert.equal(app.$("review-engine-tag").textContent, "Classical OCR");
  assert.equal(app.$("review-pages-text").textContent, "0 of 3 pages done");

  // While the next page converts, the panes are covered and read-only.
  await app.$("review-approve-btn").fire("click");
  await app.settle();
  assert.equal(hidden(app, "review-loading"), false);
  assert.equal(app.$("review-loading-text").textContent, "Page 1 saved - reading page 2 of 3…");
  assert.equal(app.$("review-markdown").readOnly, true);
  release();
  await app.settle();
  assert.equal(hidden(app, "review-loading"), true);
  assert.equal(app.$("review-markdown").readOnly, false);
  assert.equal(app.$("review-pages-text").textContent, "1 of 3 pages done");
  assert.equal(app.$("review-pages-bar").style.width, "33%");

  // If the next page can't be read, the cover says so, with Try again on it.
  approveFails = true;
  await app.$("review-approve-btn").fire("click");
  await app.settle();
  assert.equal(app.$("review-loading").classList.contains("is-error"), true);
  assert.equal(app.$("review-loading-text").textContent, "Couldn't read page 3: the model is busy");
  assert.equal(hidden(app, "review-loading-retry-btn"), false);

  // Stopping brings the form back, with what was saved and where to carry on.
  await app.$("review-cancel-btn").fire("click");
  assert.equal(hidden(app, "upload-form-card"), false);
  assert.equal(hidden(app, "review-panel"), true);
  assert.equal(app.$("upload-job").classList.contains("is-info"), true);
  assert.equal(app.$("upload-job-title").textContent, "Review stopped - scan.pdf");
  assert.match(app.$("upload-job-meta").textContent, /^1 page saved so far - carry on any time with "Resume conversion"/);
});

const BOOKS = [
  { id: 1, source_filename: "คำสอน.txt", category: "Dharma Talks", labels: {}, needs_review_count: 0,
    pages_stored: 1, total_pages: 1, ready_for_publish: 1, resumable: false, last_uploaded_at: "2026-11-01" },
  { id: 2, source_filename: "Book 10.pdf", category: "Dharma Talks", labels: { author: "Ajahn Somchai" },
    needs_review_count: 4, pages_stored: 4, total_pages: 52, ready_for_publish: 0, resumable: true, last_uploaded_at: "2026-11-10" },
  { id: 3, source_filename: "Book 9.pdf", category: "Community", labels: {}, needs_review_count: 1,
    pages_stored: 3, total_pages: 3, ready_for_publish: 0, resumable: false, last_uploaded_at: "2026-11-20" },
];

test("the library counts what needs doing and narrows down as you type", async () => {
  const app = await setup({ "/api/books": BOOKS });
  await app.settle();
  const counts = ["all", "review", "incomplete", "ready"].map((s) => app.$(`library-count-${s}`).textContent);
  assert.deepEqual(counts, ["3", "2", "1", "1"]);
  assert.equal(app.$("books-count").textContent, "3");
  assert.equal(app.$("books-list").children.length, 3);

  app.$("library-filter").value = "somchai";
  await app.$("library-filter").fire("input");
  assert.equal(app.$("books-list").children.length, 1, "label values are searched too");

  app.$("library-filter").value = "";
  app.eval("libraryStatus = 'review'; renderLibrary()");
  assert.equal(app.$("books-list").children.length, 2);

  app.$("library-filter").value = "nothing like this";
  await app.$("library-filter").fire("input");
  assert.equal(app.$("books-list").children.length, 0);
  assert.equal(hidden(app, "library-empty"), false);

  // The category box offers the library's categories.
  assert.equal(app.$("category-options").innerHTML,
    '<option value="Community"></option><option value="Dharma Talks"></option>');
});

test("search says how much matched, drops the markdown symbols, and clears", async () => {
  const app = await setup({
    "/api/search": [{ id: 5, source_filename: "a.md", page_number: 1, total_pages: 2, category: "Talks",
      confidence: null, needs_review: 0, snippet: "# Title ## Part <mark>calm</mark> mind" }],
  });
  app.$("search-input").value = "calm";
  await app.$("search-btn").fire("click");
  assert.equal(app.$("search-summary-text").textContent, "1 page in 1 book match “calm”");
  assert.equal(hidden(app, "search-summary"), false);
  const result = app.$("search-results").children[0];
  assert.match(result.innerHTML, /<div class="result-snippet">Title · Part <mark>calm<\/mark> mind<\/div>/);
  assert.match(result.innerHTML, /Open page/);
  assert.doesNotMatch(result.innerHTML, /confidence/, "no 'confidence n/a' for a text file");

  await app.$("search-clear-btn").fire("click");
  assert.equal(app.$("search-input").value, "");
  assert.equal(hidden(app, "search-summary"), true);
  assert.equal(app.$("search-results").innerHTML, "");
});

test("Data Generation: pick the model that writes it; copy-paste and images need none", async () => {
  const sent = [];
  const app = await setup({
    "POST /api/generate": (body) => { sent.push(JSON.parse(body)); return { job_id: "g1" }; },
    "/api/generate/g1": { status: "done", log: ["Done."], kind: "text", markdown: "# Patience\n\nBe kind.",
      sources: ["a.md (page 1/1)"], provider: "anthropic", model: "claude-sonnet-5-5" },
  });
  assert.deepEqual(app.$("chat-model-select").children.map((o) => o.value),
    ["claude-opus-5-5", "claude-sonnet-5-5", "__custom__"]);
  assert.equal(app.$("chat-model-hint").textContent, "$4 / $20 per million tokens in / out.",
    "the price only - the descriptions are about reading scans");

  app.$("output-mode-copy-paste").checked = true;
  app.$("output-mode-generative").checked = false;
  await app.$("output-mode-copy-paste").fire("change");
  assert.equal(hidden(app, "chat-model-field"), true);
  assert.equal(app.$("chat-btn").textContent, "Collect passages");
  app.$("output-mode-copy-paste").checked = false;
  app.$("output-mode-generative").checked = true;
  await app.$("output-mode-generative").fire("change");
  assert.equal(hidden(app, "chat-model-field"), false);
  assert.equal(app.$("chat-btn").textContent, "Generate");

  app.$("chat-model-select").value = "claude-sonnet-5-5";
  await app.$("chat-model-select").fire("change");
  assert.equal(app.storage.get("ajandb_text_model_anthropic"), "claude-sonnet-5-5");
  assert.equal(app.storage.has("ajandb_model_anthropic"), false, "apart from the Data Store form's choice");

  // Ctrl+Enter in the topic box starts it; the result is formatted for reading.
  app.$("chat-input").value = "patience";
  await app.$("chat-input").fire("keydown", { key: "Enter", ctrlKey: true });
  await waitFor(() => !hidden(app, "chat-result"));
  assert.equal(sent[0].model, "claude-sonnet-5-5");
  assert.equal(app.$("chat-output").innerHTML, "<h2>Patience</h2>\n<p>Be kind.</p>");
  assert.match(app.$("chat-result-meta").textContent, /^from 1 source · written by Claude Sonnet 5\.5 · \d+ s$/);
  assert.equal(app.eval("chatResultText"), "# Patience\n\nBe kind.", "Copy and Download give the markdown");
  assert.equal(app.eval("chatResultFileName"), "patience.md");
});

test("QnA: the panel counts the checked pages, and Ctrl+Enter marks one done", async () => {
  const page = (id, n, status) => ({ id, page_number: n, status, text: `slip ${n}`, clean: "", fixes: "", notes: "",
    confidence: "high", unsure: 0, error: null, reviewed_at: null, typos: [] });
  const doc = { id: 1, source_filename: "slips.pdf", total_pages: 2, pages: [page(10, 1, "review"), page(11, 2, "review")] };
  const saves = [];
  const app = await setup({
    "/api/qna/documents": [],
    "/api/qna/documents/1": () => structuredClone(doc),
    "/api/qna/pages/10": () => doc.pages[0],
    "/api/qna/pages/11": () => doc.pages[1],
    "PUT /api/qna/pages/10": (body) => {
      saves.push(JSON.parse(body));
      Object.assign(doc.pages[0], JSON.parse(body));
      return doc.pages[0];
    },
  });
  await app.eval("openQnaDocument(1)");
  assert.equal(app.$("qna-done-text").textContent, "0 of 2 pages checked");

  await app.$("qna-review-panel").fire("keydown", { key: "Enter", ctrlKey: true });
  await app.settle();
  assert.equal(saves.length, 1);
  assert.equal(saves[0].status, "done");
  assert.equal(app.$("qna-done-text").textContent, "1 of 2 pages checked");
  assert.equal(app.$("qna-done-bar").style.width, "50%");
});

test("the tab used last opens again after a refresh", async () => {
  const fresh = await setup({ "/api/qna/documents": [] });
  assert.equal(fresh.requests.some((r) => r.url === "/api/qna/documents"), false);

  const returning = await setup({ "/api/qna/documents": [] }, { storedItems: { ajandb_tab: "qna" } });
  assert.equal(returning.requests.some((r) => r.url === "/api/qna/documents"), true, "QnA opened, so its list loaded");
});

test("a server set to the vision model only hides Classical OCR; elsewhere the last engine used is kept", async () => {
  const visionOnly = await setup({ "/api/models": { ...CATALOG, engines: ["vision"] } });
  assert.equal(hidden(visionOnly, "engine-classical-card"), true);
  assert.equal(visionOnly.$("engine-vision").checked, true);
  assert.equal(visionOnly.$("upload-model-select").disabled, false, "its settings are open, ready to use");

  const returning = await setup({ "/api/models": { ...CATALOG, engines: ["classical", "vision"] } },
    { storedItems: { ajandb_engine: "vision" } });
  assert.equal(hidden(returning, "engine-classical-card"), false);
  assert.equal(returning.$("engine-vision").checked, true, "picked last time in this browser");

  const fresh = await setup();
  assert.equal(fresh.$("engine-classical").checked, true, "a first visit starts on the free engine");
  fresh.$("engine-classical").checked = false;
  fresh.$("engine-vision").checked = true;
  await fresh.$("engine-vision").fire("change");
  assert.equal(fresh.storage.get("ajandb_engine"), "vision");
});
