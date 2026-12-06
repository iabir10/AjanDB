// The review panel's per-part confidence view and the model picker, driven
// through the real app.js handlers (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const CATALOG = {
  providers: [{ id: "anthropic", label: "Claude" }, { id: "openai", label: "GPT" }],
  models: {
    anthropic: [
      { id: "claude-sonnet-5-5", label: "Sonnet", description: "Best balance." },
      { id: "claude-opus-5-5", label: "Opus", description: "For messy pages." },
    ],
    openai: [{ id: "gpt-4o", label: "GPT-4o" }],
  },
  defaults: { anthropic: "claude-sonnet-5-5", openai: "gpt-4o" },
};

const PAGE = {
  page_number: 1, markdown: "Clear heading\n\nshaky OCR line\n\nso-so line\n\nshaky OCR line",
  confidence: 71.5, needs_review: true, flagged_snippets: [], typos: [], image_base64: "", ensemble_diff: null,
  agreement_pct: null,
  confidence_spans: [
    { text: "shaky OCR line", confidence: 35, kind: "text", box: [0.1, 0.2, 0.9, 0.25] },
    { text: "so-so line", confidence: 72, kind: "text", box: [0.1, 0.3, 0.6, 0.35] },
  ],
};

const UNREAD_LINE = "![handwriting](/images/0123456789abcdef01234567.jpg)";
const PAGE_WITH_UNREADABLE = {
  ...PAGE,
  markdown: `${PAGE.markdown}\n\n${UNREAD_LINE}`,
  confidence_spans: [...PAGE.confidence_spans,
    { text: UNREAD_LINE, confidence: null, kind: "handwriting", box: [0.1, 0.6, 0.5, 0.7] }],
};

// A 1000x1400 page shown in a 700x700 stage: object-fit: contain scales it
// by 0.5 -> a 500x700 image, letterboxed 100px in from each side.
function sizeScan(app) {
  Object.assign(app.$("review-image"), { naturalWidth: 1000, naturalHeight: 1400 });
  Object.assign(app.$("review-image-stage"), { clientWidth: 700, clientHeight: 700 });
}

async function setup(routes = {}) {
  const app = loadApp({ "/api/books": [], "/api/models": CATALOG, ...routes });
  await app.settle();  // loadModelCatalog's fetch
  return app;
}

test("the editor tints weak parts on their own layer and counts them in the badges", async () => {
  const app = await setup();
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);

  const tint = app.$("review-markdown-confidence").innerHTML;
  assert.equal((tint.match(/<mark class="confidence-low">shaky OCR line<\/mark>/g) || []).length, 2);
  assert.match(tint, /<mark class="confidence-mid">so-so line<\/mark>/);
  assert.ok(!app.$("review-markdown-highlight").innerHTML.includes("confidence-"), "typo layer stays separate");
  assert.ok(!tint.includes(`<mark class="confidence-low">Clear heading`), "confident text is left alone");

  const badges = app.$("review-badges").innerHTML;
  assert.match(badges, /2 parts below 60% sure/);
  assert.match(badges, /1 part 60–84% sure/);
});

test("the weak parts are outlined on the scan where the image really is, in the same colours", async () => {
  const app = await setup();
  sizeScan(app);
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(PAGE_WITH_UNREADABLE)})`);
  app.eval("layoutScanBoxes()");  // the browser calls this from the image's load event

  const overlay = app.$("review-scan-boxes");
  assert.deepEqual([overlay.style.left, overlay.style.top, overlay.style.width, overlay.style.height],
    ["100px", "0px", "500px", "700px"]);
  const boxes = overlay.children.map((b) => [b.className, b.style.left, b.style.top, b.style.width, b.style.height]);
  assert.deepEqual(boxes, [
    // The repeated line's two occurrences share one place, so one outline -
    // stacked outlines (they used to be fills) hid the scan underneath.
    ["scan-box scan-box-low", "10.00%", "20.00%", "80.00%", "5.00%"],
    ["scan-box scan-box-mid", "10.00%", "30.00%", "50.00%", "5.00%"],
    ["scan-box scan-box-unread", "10.00%", "60.00%", "40.00%", "10.00%"],
  ]);
  assert.equal(overlay.children[0].dataset.indexes, "0,2");
  assert.match(app.$("review-badges").innerHTML, /1 part unreadable - image kept/);
  assert.match(app.$("review-markdown-confidence").innerHTML, /<mark class="confidence-unread">!\[handwriting\]/);
});

test("stepping to a part scrolls the scan to its outline; clicking an outline selects its text", async () => {
  const app = await setup();
  sizeScan(app);
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  app.eval("layoutScanBoxes()");
  const viewport = app.$("review-image-viewport");
  Object.assign(viewport, { clientWidth: 400, clientHeight: 300 });

  await app.$("review-next-uncertain-btn").fire("click");
  assert.ok(viewport.lastScrollTo, "the scan viewport was scrolled");
  assert.equal(viewport.lastScrollTo.behavior, "smooth");
  assert.equal(app.$("review-part-label").textContent, "Part 1 of 3 · below 60% sure");
  assert.ok(app.$("review-scan-boxes").children[0].classList.contains("pulse"));

  app.eval("focusUncertainPart(confidenceRanges(reviewMarkdown.value, reviewConfidenceSpans), 1)");
  const editor = app.$("review-markdown");
  assert.equal(editor.selectionStart, PAGE.markdown.indexOf("so-so line"));
  assert.equal(editor.selectionEnd, PAGE.markdown.indexOf("so-so line") + "so-so line".length);
});

test("a doubtful phrase running on to the next line is outlined on each line, and both pulse", async () => {
  // Placed letter by letter on the scan (pipeline/word_boxes.py): the end of
  // one line and the start of the next - one box over both lines' full
  // width sent the reviewer hunting.
  const ends = [0.6, 0.30, 0.9, 0.33], starts = [0.1, 0.34, 0.3, 0.37];
  const page = {
    ...PAGE, markdown: "first line ends with a smudged word that runs on here",
    confidence_spans: [{ text: "smudged word that runs on", confidence: 50, kind: "unsure",
      box: [0.1, 0.30, 0.9, 0.37], boxes: [ends, starts] }],
  };
  const app = await setup();
  sizeScan(app);
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(page)})`);
  app.eval("layoutScanBoxes()");
  const outlines = app.$("review-scan-boxes").children;
  assert.deepEqual(outlines.map((b) => [b.style.left, b.style.top, b.style.width, b.style.height, b.dataset.indexes]), [
    ["60.00%", "30.00%", "30.00%", "3.00%", "0"],
    ["10.00%", "34.00%", "20.00%", "3.00%", "0"],
  ]);
  Object.assign(app.$("review-image-viewport"), { clientWidth: 400, clientHeight: 300 });
  await app.$("review-next-uncertain-btn").fire("click");
  assert.ok(outlines.every((b) => b.classList.contains("pulse") && b.classList.contains("is-current")),
    "the part's outlines on both lines light up together");
});

test("an outline disappears when its text is edited away", async () => {
  const app = await setup();
  sizeScan(app);
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  const editor = app.$("review-markdown");
  editor.value = editor.value.split("shaky OCR line").join("fixed line");
  await editor.fire("input");
  assert.deepEqual(app.$("review-scan-boxes").children.map((b) => b.className), ["scan-box scan-box-mid"]);
});

test("Approve sends the 'still needs review' tick-box, pre-set from the page", async () => {
  const sent = [];
  const app = await setup({
    "POST /api/review/demo/approve": (body) => {
      sent.push(JSON.parse(body));
      return { done: true, total_saved: 1, category: "Notes", log: [] };
    },
  });
  app.eval("reviewTotalPages = 1; reviewSessionId = 'demo'");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  const tick = app.$("review-needs-review-checkbox");
  assert.equal(tick.checked, true);  // the engine flagged the page

  tick.checked = false;  // reviewer checked it
  await app.$("review-approve-btn").fire("click");
  await app.settle();
  assert.equal(sent.length, 1);
  assert.equal(sent[0].needs_review, false);
  assert.equal(sent[0].markdown, PAGE.markdown);
});

test("Ctrl+Enter approves and Alt+N steps, only while a review is open", async () => {
  const approvals = [];
  const app = await setup({
    "POST /api/review/demo/approve": () => { approvals.push(1); return { done: true, total_saved: 1, category: "x", log: [] }; },
  });
  await app.fireDocument("keydown", { key: "Enter", ctrlKey: true });
  assert.equal(approvals.length, 0);  // no review open

  app.eval("reviewTotalPages = 1; reviewSessionId = 'demo'");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  await app.fireDocument("keydown", { key: "n", altKey: true });
  assert.equal(app.$("review-markdown").selectionStart, PAGE.markdown.indexOf("shaky"));
  await app.fireDocument("keydown", { key: "Enter", ctrlKey: true });
  await app.settle();
  assert.equal(approvals.length, 1);
});

test("'Next uncertain part' steps through the weak spans and wraps round", async () => {
  const app = await setup();
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  const editor = app.$("review-markdown");
  const btn = app.$("review-next-uncertain-btn");
  const text = PAGE.markdown;

  await btn.fire("click");
  assert.deepEqual([editor.selectionStart, editor.selectionEnd], [text.indexOf("shaky"), text.indexOf("shaky") + 14]);
  assert.equal(app.$("review-part-label").textContent, "Part 1 of 3 · below 60% sure");
  await btn.fire("click");
  assert.equal(editor.selectionStart, text.indexOf("so-so"));
  await btn.fire("click");
  assert.equal(editor.selectionStart, text.lastIndexOf("shaky"));
  await btn.fire("click");  // wraps
  assert.equal(editor.selectionStart, text.indexOf("shaky"));
});

test("fixing a weak part removes its tint on the next keystroke", async () => {
  const app = await setup();
  app.eval("reviewTotalPages = 1");
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  const editor = app.$("review-markdown");
  editor.value = editor.value.replace("so-so line", "corrected line");
  await editor.fire("input");
  const tint = app.$("review-markdown-confidence").innerHTML;
  assert.ok(!tint.includes("confidence-mid"), tint);
  assert.ok(tint.includes("confidence-low"), "the untouched weak parts keep theirs");
});

test("the model picker lists the catalog, defaults per provider, and sends the choice", async () => {
  let sent = null;
  const app = await setup({
    "POST /api/review/start": (body) => {
      sent = body;
      return { session_id: "s1", total_pages: 1, page: PAGE, log: [] };
    },
  });
  const modelSelect = app.$("upload-model-select");
  assert.deepEqual(app.$("upload-provider-select").children.map((o) => o.value), ["anthropic", "openai"]);
  assert.equal(app.$("upload-provider-select").value, "anthropic");
  assert.deepEqual(modelSelect.children.map((o) => o.value), ["claude-sonnet-5-5", "claude-opus-5-5", "__custom__"]);
  assert.equal(modelSelect.value, "claude-sonnet-5-5");

  app.$("engine-vision").checked = true;
  await app.$("engine-vision").fire("change");
  modelSelect.value = "claude-opus-5-5";
  await modelSelect.fire("change");
  assert.equal(app.storage.get("ajandb_model_anthropic"), "claude-opus-5-5");

  app.$("upload-provider-select").value = "openai";
  await app.$("upload-provider-select").fire("change");
  assert.equal(modelSelect.value, "gpt-4o");
  modelSelect.value = "__custom__";
  await modelSelect.fire("change");
  assert.equal(app.$("upload-model-custom").classList.contains("hidden"), false);
  app.$("upload-model-custom").value = "  gpt-5-vision  ";
  await app.$("upload-model-custom").fire("input");
  assert.equal(app.eval("currentModelId()"), "gpt-5-vision");

  await app.eval("startReview({ name: 'scan.pdf' })");
  assert.equal(sent.get("provider"), "openai");
  assert.equal(sent.get("model"), "gpt-5-vision");
  assert.match(app.$("review-badges").innerHTML, /2 parts below 60% sure/);
});

test("the vision settings show only for the vision model, with a hint about the chosen one", async () => {
  const app = await setup();
  const hint = app.$("upload-model-hint");
  const settings = app.$("vision-settings");
  assert.equal(settings.classList.contains("is-off"), true);  // Classical OCR: nothing to set
  assert.equal(hint.textContent, "");
  assert.equal(app.$("upload-model-select").disabled, true);

  app.$("engine-vision").checked = true;
  await app.$("engine-vision").fire("change");
  assert.equal(settings.classList.contains("is-off"), false);
  assert.equal(app.$("upload-model-select").disabled, false);
  assert.equal(hint.textContent, "Best balance.");

  app.$("upload-model-select").value = "claude-opus-5-5";
  await app.$("upload-model-select").fire("change");
  assert.equal(hint.textContent, "For messy pages.");
  app.$("upload-model-select").value = "__custom__";
  await app.$("upload-model-select").fire("change");
  assert.match(hint.textContent, /passed through unchanged/);

  app.$("upload-provider-select").value = "openai";
  await app.$("upload-provider-select").fire("change");
  assert.equal(hint.textContent, "");  // a catalog entry without a description shows nothing
});

test("a remembered model its provider is shutting down is dropped, with a note", async () => {
  const catalog = {
    ...CATALOG, retiring: ["gpt-4o", "gpt-4.1"],
    models: { ...CATALOG.models, openai: [{ id: "gpt-6.2-sol", label: "Sol", description: "Balanced." }] },
    defaults: { ...CATALOG.defaults, openai: "gpt-6.2-sol" },
  };
  const app = loadApp({ "/api/books": [], "/api/models": catalog },
                      { storedItems: { ajandb_model_openai: "gpt-4o-2024-11-20" } });
  await app.settle();
  app.$("engine-vision").checked = true;
  await app.$("engine-vision").fire("change");
  app.$("upload-provider-select").value = "openai";
  await app.$("upload-provider-select").fire("change");

  assert.equal(app.$("upload-model-select").value, "gpt-6.2-sol");
  assert.equal(app.eval("currentModelId()"), "gpt-6.2-sol");
  assert.equal(app.storage.has("ajandb_model_openai"), false);
  assert.match(app.$("upload-model-hint").textContent, /saved model gpt-4o-2024-11-20 is being shut down.*Balanced\./);

  // Typing one in as a custom id is allowed, but warned about.
  app.$("upload-model-select").value = "__custom__";
  await app.$("upload-model-select").fire("change");
  app.$("upload-model-custom").value = "gpt-4.1-mini";
  await app.$("upload-model-custom").fire("input");
  assert.match(app.$("upload-model-hint").textContent, /gpt-4\.1-mini is being shut down/);
});

test("picking a model that isn't one for handwriting names the ones that are", async () => {
  // As models.py marks them: each provider's recommended and most capable.
  const catalog = {
    ...CATALOG,
    models: {
      anthropic: [
        { id: "claude-opus-5-5", label: "Claude Opus 5.5 (recommended)", description: "Messy pages.", handwriting: true },
        { id: "claude-fable-5-2", label: "Claude Fable 5.2 (most capable)", description: "Hardest.", handwriting: true },
        { id: "claude-haiku-5-5", label: "Claude Haiku 5.5 (cheapest)", description: "Printed pages." },
      ],
      openai: [
        { id: "gpt-6.2-sol", label: "GPT-6.2 Sol (recommended)", description: "Balanced.", handwriting: true },
        { id: "gpt-6-luna", label: "GPT-6 Luna (cheapest)", description: "High volume." },
      ],
    },
    defaults: { anthropic: "claude-opus-5-5", openai: "gpt-6.2-sol" },
  };
  const app = await setup({ "/api/models": catalog });
  const note = app.$("upload-handwriting-note");
  const model = app.$("upload-model-select");
  const shown = () => !note.classList.contains("hidden");
  assert.equal(shown(), false);  // Classical OCR: there's no model to pick

  app.$("engine-vision").checked = true;
  await app.$("engine-vision").fire("change");
  assert.equal(shown(), false);  // the recommended model reads handwriting

  model.value = "claude-haiku-5-5";
  await model.fire("change");
  assert.equal(shown(), true);
  assert.equal(note.textContent, "For handwritten pages, pick Claude Opus 5.5 or Claude Fable 5.2 - " +
    "other models may skip the handwriting and keep only a picture of it.");
  assert.equal(app.$("upload-model-hint").textContent, "Printed pages.");  // the usual hint stays as it was

  // Another provider names its own models (and starts on its recommended one).
  app.$("upload-provider-select").value = "openai";
  await app.$("upload-provider-select").fire("change");
  assert.equal(shown(), false);
  model.value = "gpt-6-luna";
  await model.fire("change");
  assert.match(note.textContent, /^For handwritten pages, pick GPT-6\.2 Sol - /);

  model.value = "__custom__";  // nothing is known about a typed-in id
  await model.fire("change");
  assert.equal(shown(), false);
  assert.equal(note.textContent, "");

  model.value = "gpt-6-luna";
  await model.fire("change");
  app.$("engine-vision").checked = false;
  app.$("engine-classical").checked = true;
  await app.$("engine-classical").fire("change");
  assert.equal(shown(), false);  // the picker isn't in use

  // A list that marks no model for handwriting (an older server) says nothing.
  const plain = await setup();
  plain.$("engine-vision").checked = true;
  await plain.$("engine-vision").fire("change");
  assert.equal(plain.$("upload-handwriting-note").classList.contains("hidden"), true);
});

test("the hint dates the model list, so a stale list is noticed", async () => {
  const app = await setup({ "/api/models": { ...CATALOG, checked: "2026-11-28" } });
  app.$("engine-vision").checked = true;
  await app.$("engine-vision").fire("change");
  const hint = app.$("upload-model-hint").textContent;
  assert.match(hint, /^Best balance\. \(prices per million tokens in \/ out; model list checked .*2026\)$/);
  assert.match(hint, /28/);  // read as a local date - never shifted to the 27th
});

test("the scan fits the column's width by default; 'Whole page' toggles and is remembered", async () => {
  const app = await setup();
  const viewport = app.$("review-image-viewport");
  const stage = app.$("review-image-stage");
  const btn = app.$("review-fit-btn");
  assert.equal(viewport.classList.contains("fit-page"), false);
  assert.equal(stage.style.width, "100%");
  assert.equal(stage.style.height, "");  // fit width: height follows the image
  assert.equal(btn.textContent, "Whole page");

  await btn.fire("click");
  assert.equal(viewport.classList.contains("fit-page"), true);
  assert.equal(stage.style.height, "100%");
  assert.equal(btn.textContent, "Fit width");
  assert.equal(app.storage.get("ajandb_review_fit"), "page");

  await app.$("review-zoom-in-btn").fire("click");
  assert.deepEqual([stage.style.width, stage.style.height], ["110%", "110%"]);  // zoom keeps the mode

  const reloaded = loadApp({ "/api/books": [], "/api/models": CATALOG },
                           { storedItems: { ajandb_review_fit: "page" } });
  await reloaded.settle();
  assert.equal(reloaded.$("review-image-viewport").classList.contains("fit-page"), true);
});

test("opening a new page resets both sides to the top", async () => {
  const app = await setup();
  app.eval("reviewTotalPages = 1");
  const viewport = app.$("review-image-viewport");
  const editor = app.$("review-markdown");
  editor.scrollTop = 500;
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  // (compared as JSON: the object comes from the page's own JS context)
  assert.equal(JSON.stringify(viewport.lastScrollTo), JSON.stringify({ left: 0, top: 0 }));
  assert.equal(editor.scrollTop, 0);
});

test("a remembered model survives a reload, including a custom id", async () => {
  const app = loadApp({ "/api/books": [], "/api/models": CATALOG },
                      { storedItems: { ajandb_model_anthropic: "claude-future-9" } });
  await app.settle();
  assert.equal(app.$("upload-model-select").value, "__custom__");
  assert.equal(app.$("upload-model-custom").value, "claude-future-9");
  assert.equal(app.eval("currentModelId()"), "claude-future-9");
});
