// A tester's report, fixed: the outlines on the scan hid the handwriting, and
// a page approved by mistake couldn't be reached again during the review.
// Driven through the real app.js handlers (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const BLOCK = [0.1, 0.1, 0.9, 0.4];
const PAGE_2 = {
  page_number: 2,
  markdown: "Dear teacher, is it normal to feel lost in meditation?\n\nThank you",
  confidence: 60, needs_review: true, flagged_snippets: [], typos: [], image_base64: "PAGE2",
  ensemble_diff: null, agreement_pct: null,
  confidence_spans: [  // three doubtful words of one handwritten block - all with the block's box
    { text: "normal", confidence: 50, kind: "unsure", box: BLOCK },
    { text: "lost", confidence: 50, kind: "unsure", box: BLOCK },
    { text: "meditation", confidence: 50, kind: "unsure", box: BLOCK },
  ],
};
const SAVED_PAGE_1 = {
  page_number: 1, doc_id: 41, markdown: "Page one as approved", confidence: 80,
  needs_review: false, typos: [], image_base64: "PAGE1",
};

async function setup(routes = {}, options = {}) {
  const app = loadApp({ "/api/books": [], "/api/models": { providers: [], models: {}, defaults: {} }, ...routes }, options);
  await app.settle();
  app.eval("reviewTotalPages = 3; reviewSessionId = 's1'");
  Object.assign(app.$("review-image"), { naturalWidth: 1000, naturalHeight: 1400 });
  Object.assign(app.$("review-image-stage"), { clientWidth: 700, clientHeight: 700 });
  return app;
}

const hidden = (app, id) => app.$(id).classList.contains("hidden");
const boxes = (app) => app.$("review-scan-boxes").children;

test("a block's doubtful words share one outline, and clicking it steps through them", async () => {
  const app = await setup();
  app.eval(`showReviewPage(${JSON.stringify(PAGE_2)})`);
  app.eval("layoutScanBoxes()");
  assert.equal(boxes(app).length, 1, "three words, one outline - not three see-through boxes stacked");
  assert.equal(boxes(app)[0].className, "scan-box scan-box-low");

  const editor = app.$("review-markdown");
  const select = () => app.eval("selectScanBoxPart(reviewScanBoxes.children[0])");
  select();
  assert.equal(editor.selectionStart, PAGE_2.markdown.indexOf("normal"));
  assert.ok(boxes(app)[0].classList.contains("is-current"), "the outline of the part being checked is marked");
  select();
  assert.equal(editor.selectionStart, PAGE_2.markdown.indexOf("lost"));
  select();
  assert.equal(editor.selectionStart, PAGE_2.markdown.indexOf("meditation"));
  select();
  assert.equal(editor.selectionStart, PAGE_2.markdown.indexOf("normal"), "and round again");
});

test("'Hide marks' shows the scan as it was scanned, and is remembered", async () => {
  const app = await setup();
  const viewport = app.$("review-image-viewport");
  assert.equal(viewport.classList.contains("marks-hidden"), false);
  await app.$("review-marks-btn").fire("click");
  assert.equal(viewport.classList.contains("marks-hidden"), true);
  assert.equal(app.$("review-marks-btn").textContent, "Show marks");
  assert.equal(app.storage.get("ajandb_scan_marks"), "hidden");

  const later = await setup({}, { storedItems: { ajandb_scan_marks: "hidden" } });
  assert.equal(later.$("review-image-viewport").classList.contains("marks-hidden"), true);
});

test("'Previous page' opens a page already saved; the page waiting keeps its edits", async () => {
  const saves = [];
  const app = await setup({
    "/api/review/s1/saved-page": SAVED_PAGE_1,
    "PUT /api/documents/41": (body) => { saves.push(JSON.parse(body)); return { id: 41, ...JSON.parse(body) }; },
  });
  app.eval(`showReviewPage(${JSON.stringify(PAGE_2)})`);
  const editor = app.$("review-markdown");
  editor.value = PAGE_2.markdown.replace("lost", "calm");  // an unsaved correction on page 2
  await editor.fire("input");
  assert.equal(app.$("review-prev-page-btn").disabled, false);

  await app.$("review-prev-page-btn").fire("click");
  assert.equal(editor.value, "Page one as approved");
  assert.equal(app.$("review-image").src, "data:image/png;base64,PAGE1");
  assert.equal(app.$("review-progress").textContent, "Page 1 of 3 · saved earlier");
  assert.equal(app.$("review-pages-text").textContent, "1 of 3 pages done", "progress still counts from page 2");
  assert.equal(hidden(app, "review-approve-btn"), true);
  assert.equal(app.$("review-approve-btn").disabled, true, "nothing can approve page 2 from here");
  assert.equal(hidden(app, "review-skip-btn"), true);
  assert.equal(hidden(app, "review-save-saved-btn"), false);
  assert.equal(app.$("review-back-btn").textContent, "Back to page 2");
  assert.match(app.$("review-revisit-note").textContent, /^Page 1 is already saved/);
  assert.equal(app.$("review-prev-page-btn").disabled, true, "page 1 has nothing before it");

  // Correct page 1 and save it with Ctrl+Enter: the saved page is updated...
  editor.value = "Page one, corrected";
  await editor.fire("input");
  await app.fireDocument("keydown", { key: "Enter", ctrlKey: true });
  await app.settle();
  // With the text it was opened with: refused if someone else changed it since.
  assert.deepEqual(saves, [{ markdown: "Page one, corrected", needs_review: false,
    base_markdown: "Page one as approved" }]);
  // ...and page 2 comes back exactly as it was left.
  assert.equal(editor.value, PAGE_2.markdown.replace("lost", "calm"));
  assert.equal(app.$("review-progress").textContent, "Page 2 of 3");
  assert.equal(hidden(app, "review-approve-btn"), false);
  assert.equal(app.$("review-approve-btn").disabled, false);
  assert.equal(hidden(app, "review-revisit-note"), true);
});

test("'Back' returns without saving; nothing saved before the page says so", async () => {
  const saves = [];
  const app = await setup({
    "/api/review/s1/saved-page": SAVED_PAGE_1,
    "PUT /api/documents/41": (body) => { saves.push(body); return {}; },
  });
  app.eval(`showReviewPage(${JSON.stringify(PAGE_2)})`);
  await app.$("review-prev-page-btn").fire("click");
  app.$("review-markdown").value = "an edit to throw away";
  await app.$("review-back-btn").fire("click");
  assert.equal(saves.length, 0);
  assert.equal(app.$("review-markdown").value, PAGE_2.markdown);

  const none = await setup({ "/api/review/s1/saved-page": { status: 404, json: { detail: "Nothing before page 2 has been saved yet." } } });
  none.eval(`showReviewPage(${JSON.stringify(PAGE_2)})`);
  await none.$("review-prev-page-btn").fire("click");
  assert.equal(none.$("toast").textContent, "Nothing before page 2 has been saved yet.");
  assert.equal(none.$("review-markdown").value, PAGE_2.markdown, "still on the page being reviewed");
});

test("a handwriting reading with no doubtful words is one part; settling it clears the review tick", async () => {
  const app = await setup();
  const page = {
    ...PAGE_2,
    markdown: "Dear teacher, how should I sit?\n\nThank you",
    confidence: 96,
    confidence_spans: [{ text: "Dear teacher, how should I sit?", confidence: 96, kind: "handwriting-read", box: BLOCK }],
  };
  app.eval(`showReviewPage(${JSON.stringify(page)})`);
  app.eval("layoutScanBoxes()");
  assert.equal(app.$("review-needs-review-checkbox").checked, true, "handwriting: flagged to start with");
  assert.match(app.$("review-badges").innerHTML, /1 handwritten part to compare with the scan/);
  assert.equal(boxes(app)[0].className, "scan-box scan-box-check");

  await app.$("review-next-uncertain-btn").fire("click");
  assert.equal(app.$("review-part-label").textContent, "Part 1 of 1 · handwriting - compare with the scan");
  assert.equal(hidden(app, "review-type-it-btn"), true, "it was read - nothing to type in");
  await app.$("review-looks-right-btn").fire("click");
  assert.equal(app.$("review-needs-review-checkbox").checked, false, "checked against the scan: no longer flagged");
  assert.match(app.$("review-part-label").textContent, /All doubtful parts checked/);
});
