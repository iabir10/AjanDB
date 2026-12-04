// "Finish later" and Data Store's Unfinished reviews, Grok's API key, and
// QnA's model picker - driven through the real app.js handlers
// (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const CATALOG = {
  providers: [{ id: "anthropic", label: "Claude" }, { id: "openai", label: "GPT" }, { id: "xai", label: "Grok (xAI)" }],
  models: {
    anthropic: [
      { id: "claude-opus-5-5", label: "Claude Opus 5.5 (recommended)", description: "Messy pages.", handwriting: true },
      { id: "claude-haiku-5-5", label: "Claude Haiku 5.5 (cheapest)", description: "Printed pages." },
    ],
    openai: [{ id: "gpt-6.2-sol", label: "GPT-6.2 Sol (recommended)", description: "Balanced.", handwriting: true }],
    xai: [
      { id: "grok-4.7", label: "Grok 4.7 (recommended)", description: "xAI's most capable model - $2 / $6.", handwriting: true },
      { id: "grok-4.3", label: "Grok 4.3 (cheaper)", description: "Cheaper - $1.25 / $2.50." },
    ],
  },
  defaults: { anthropic: "claude-opus-5-5", openai: "gpt-6.2-sol", xai: "grok-4.7" },
};

const PAGE = {
  page_number: 4, markdown: "Page four as read", confidence: 90, needs_review: false, flagged_snippets: [],
  typos: [], image_base64: "", ensemble_diff: null, agreement_pct: null, confidence_spans: [],
};

const UNFINISHED = [
  { source_filename: "บ้านพอ slips.pdf", total_pages: 58, next_page: 4, engine: "vision", provider: "xai",
    model: "grok-4.7", model_name: "Grok 4.7", has_draft: true, pages_saved: 3, updated_at: "2026-12-03T07:00:00+00:00" },
];

async function setup(routes = {}, options = {}) {
  const app = loadApp({ "/api/books": [], "/api/qna/documents": [], "/api/models": CATALOG, ...routes }, options);
  await app.settle();
  return app;
}

function body(request) {
  return typeof request.body === "string" ? JSON.parse(request.body) : request.body;
}

test("Finish later keeps the page on screen as it was left, and says where to carry on", async () => {
  const app = await setup({
    "POST /api/review/s1/cancel": { total_saved: 3, draft_kept: true, log: [] },
    "/api/reviews/unfinished": UNFINISHED,
  });
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 58; reviewFileName = "slips.pdf"`);
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  app.$("review-markdown").value = "Page four, corrected by hand";
  app.$("review-needs-review-checkbox").checked = true;

  await app.$("review-cancel-btn").fire("click");
  await app.settle();

  const cancel = app.requests.find((r) => r.url === "/api/review/s1/cancel");
  assert.deepEqual(body(cancel), { markdown: "Page four, corrected by hand", needs_review: true });
  assert.equal(app.$("upload-job-title").textContent, "Saved for later - slips.pdf");
  assert.equal(app.$("upload-job-meta").textContent,
    "3 pages saved, and page 4 kept as you left it. Carry on any time from Unfinished reviews at the top of this tab.");
  // ...and the list is fetched again, so it's there to carry on from.
  assert.equal(app.$("unfinished-card").classList.contains("hidden"), false);
});

// A response the test hands back when it chooses - for a request "in flight".
function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

test("Finish later during an Approve waits for the next page, and keeps that one", async () => {
  const approveAnswer = deferred();
  const app = await setup({
    "POST /api/review/s1/approve": () => approveAnswer.promise,
    "POST /api/review/s1/cancel": { total_saved: 4, draft_kept: true, log: [] },
  });
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 58; reviewFileName = "slips.pdf"`);
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);

  const approving = app.$("review-approve-btn").fire("click");  // page 4 saved, page 5 being read
  const finishing = app.$("review-cancel-btn").fire("click");
  await app.settle();
  assert.equal(app.$("review-cancel-btn").textContent, "Finishing…");
  assert.equal(app.requests.some((r) => r.url === "/api/review/s1/cancel"), false);  // waits for the read

  approveAnswer.resolve({ done: false, page: { ...PAGE, page_number: 5, markdown: "Page five as read" },
    total_saved: 4, log: [] });
  await approving;
  await finishing;
  await app.settle();
  const cancel = app.requests.find((r) => r.url === "/api/review/s1/cancel");
  assert.deepEqual(body(cancel), { markdown: "Page five as read", needs_review: false });
  assert.equal(app.$("upload-job-meta").textContent,
    "4 pages saved, and page 5 kept as you left it. Carry on any time from Unfinished reviews at the top of this tab.");
  assert.equal(app.$("review-cancel-btn").textContent, "Finish later");
});

test("an Approve answering after its review has ended doesn't bring the panel back", async () => {
  const approveAnswer = deferred();
  const app = await setup({ "POST /api/review/s1/approve": () => approveAnswer.promise });
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 58; reviewFileName = "slips.pdf"`);
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);

  const approving = app.$("review-approve-btn").fire("click");
  await app.settle();
  app.eval(`endReviewSession({ title: "Ended elsewhere" })`);  // e.g. the server restarted, review closed
  approveAnswer.resolve({ done: false, page: { ...PAGE, page_number: 5 }, total_saved: 4, log: [] });
  await approving;
  await app.settle();
  assert.equal(app.$("review-panel").classList.contains("hidden"), true);
  assert.equal(app.eval("reviewSessionId"), null);
});

test("a review open right now (maybe someone else's) is only taken over once that's confirmed", async () => {
  const app = await setup({
    "/api/reviews/unfinished": [{ ...UNFINISHED[0], open_now: true }],
    "POST /api/reviews/resume": { session_id: "s3", total_pages: 58, log: [], page: { ...PAGE },
      converted_with: { engine: "vision", provider: "xai", model: "grok-4.7" } },
  });
  const [item] = app.$("unfinished-list").children;
  assert.match(item.innerHTML, /open right now - Resume moves it here/);

  let asked = "";
  app.context.confirm = (message) => { asked = message; return false; };
  await item.querySelector('[data-action="resume"]').fire("click");
  await app.settle();
  assert.match(asked, /is open right now - in another window, or someone else may be working on it/);
  assert.equal(app.requests.some((r) => r.url === "/api/reviews/resume"), false);  // left alone

  app.context.confirm = () => true;
  await item.querySelector('[data-action="resume"]').fire("click");
  await app.settle();
  assert.equal(app.eval("reviewSessionId"), "s3");
});

test("a review that couldn't be resumed says why on its own row", async () => {
  const app = await setup({
    "/api/reviews/unfinished": [{ ...UNFINISHED[0], has_draft: false }],
    "POST /api/reviews/resume": { status: 503, json: { detail: "XAI_API_KEY is not set - add your xAI API key." } },
  });
  const [item] = app.$("unfinished-list").children;

  await item.querySelector('[data-action="resume"]').fire("click");
  await app.settle();
  const error = item.querySelector(".unfinished-error");
  assert.equal(error.textContent, "Couldn't resume: XAI_API_KEY is not set - add your xAI API key.");
  assert.equal(error.classList.contains("hidden"), false);
  assert.equal(item.querySelector('[data-action="resume"]').textContent, "Resume");
});

test("Unfinished reviews: listed on Data Store, resumed from there, or let go", async () => {
  let listed = UNFINISHED;
  const app = await setup({
    "/api/reviews/unfinished": () => listed,
    "POST /api/reviews/resume": { session_id: "s2", total_pages: 58, log: [], page: { ...PAGE, from_draft: true },
      converted_with: { engine: "vision", provider: "xai", model: "grok-4.7" } },
    "POST /api/reviews/discard": () => { listed = []; return { discarded: true }; },
  }, { storedItems: { ajandb_xai_key: "xai-browser-key" } });

  assert.equal(app.$("unfinished-card").classList.contains("hidden"), false);
  const [item] = app.$("unfinished-list").children;
  assert.match(item.innerHTML, /บ้านพอ slips\.pdf/);
  assert.match(item.innerHTML, /Next: page 4 of 58 · 3 of 58 saved · page 4 kept as you left it · Grok 4\.7/);

  await item.querySelector('[data-action="resume"]').fire("click");
  await app.settle();
  const resume = app.requests.find((r) => r.url === "/api/reviews/resume");
  assert.deepEqual(body(resume), { source_filename: "บ้านพอ slips.pdf", total_pages: 58, xai_api_key: "xai-browser-key" });
  assert.equal(app.eval("reviewSessionId"), "s2");
  assert.equal(app.$("review-markdown").value, "Page four as read");
  assert.equal(app.$("toast").textContent, "Page 4 is as you left it");
  assert.equal(app.$("unfinished-card").classList.contains("hidden"), true);  // the review has the screen

  // Letting one go (after the reviewer confirms) empties the list.
  app.eval(`reviewSessionId = null`);
  await item.querySelector('[data-action="discard"]').fire("click");
  await app.settle();
  const discard = app.requests.find((r) => r.url === "/api/reviews/discard");
  assert.deepEqual(body(discard), { source_filename: "บ้านพอ slips.pdf", total_pages: 58 });
  assert.equal(app.$("unfinished-card").classList.contains("hidden"), true);
});

test("nothing unfinished: no card", async () => {
  const app = await setup({ "/api/reviews/unfinished": [] });
  assert.equal(app.$("unfinished-card").classList.contains("hidden"), true);
});

test("the xAI key is kept like the others, checked, and sent with each request", async () => {
  const app = await setup();
  const input = app.$("xai-key-input");
  input.value = "sk-ant-api03-oops";
  await input.fire("input");
  assert.equal(app.$("xai-key-hint").textContent, "This looks like an Anthropic key - paste it into the Anthropic field.");
  assert.equal(app.storage.has("ajandb_xai_key"), false);  // not remembered while it's wrong

  input.value = "  xai-good-key ";
  await input.fire("input");
  assert.equal(app.$("xai-key-hint").textContent, "");
  assert.equal(app.storage.get("ajandb_xai_key"), "xai-good-key");
  assert.equal(app.$("key-summary").textContent, "1 set");
  assert.equal(app.eval("currentApiKeys().xai_api_key"), "xai-good-key");

  await app.$("clear-keys-btn").fire("click");
  assert.equal(input.value, "");
  assert.equal(app.storage.has("ajandb_xai_key"), false);
});

test("QnA reads slips with the model picked - Grok here - and says which key it needs", async () => {
  const app = await setup({ "POST /api/qna/upload": { job_id: "j1", document_id: 7 }, "/api/qna/jobs/j1": { status: "done", succeeded: 1, failed: 0, log: [] } },
    { storedItems: { ajandb_xai_key: "xai-browser-key", ajandb_anthropic_key: "sk-ant-api03-x" } });
  const provider = app.$("qna-provider-select");
  const model = app.$("qna-model-select");
  assert.equal(provider.value, "anthropic");  // Claude Opus 5.5 by default
  assert.equal(model.value, "claude-opus-5-5");
  assert.match(app.$("qna-file-hint").innerHTML, /^Needs an Anthropic key/);

  provider.value = "xai";
  await provider.fire("change");
  assert.equal(model.value, "grok-4.7");
  assert.equal(app.$("qna-model-hint").textContent, "xAI's most capable model - $2 / $6.");
  assert.match(app.$("qna-file-hint").innerHTML, /^Needs an xAI key/);
  assert.equal(app.$("qna-handwriting-note").classList.contains("hidden"), true);

  model.value = "grok-4.3";
  await model.fire("change");
  assert.equal(app.$("qna-handwriting-note").textContent,
    "For handwritten slips, pick Grok 4.7 - other models may misread the handwriting.");
  assert.equal(app.storage.get("ajandb_qna_provider"), "xai");
  assert.equal(app.storage.get("ajandb_qna_model_xai"), "grok-4.3");

  app.$("qna-file-input").files = [{ name: "slips.pdf", size: 1000 }];
  await app.$("qna-upload-btn").fire("click");
  await app.settle();
  const upload = app.requests.find((r) => r.url === "/api/qna/upload");
  assert.equal(upload.body.get("provider"), "xai");
  assert.equal(upload.body.get("model"), "grok-4.3");
  assert.equal(upload.body.get("xai_api_key"), "xai-browser-key");
});

test("QnA remembers the provider and model picked last time", async () => {
  const app = await setup({}, { storedItems: { ajandb_qna_provider: "xai", ajandb_qna_model_xai: "grok-4.3" } });
  assert.equal(app.$("qna-provider-select").value, "xai");
  assert.equal(app.$("qna-model-select").value, "grok-4.3");
});
