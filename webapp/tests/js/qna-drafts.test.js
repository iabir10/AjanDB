// Regression tests for the QnA review panel discarding unsaved corrections
// (toggling the image, changing page, or a background job finishing all
// used to reload the editor from the last *saved* text). Drives the real
// app.js handlers through tests/js/fake-dom.js.
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

function qnaPage(id, pageNumber, text, status = "review") {
  return {
    id, page_number: pageNumber, status, text, clean: `${text} (clean)`, fixes: "", notes: "",
    confidence: "high", unsure: 0, error: null, reviewed_at: null, typos: [],
  };
}

function setup() {
  const doc = { id: 1, source_filename: "slips.pdf", total_pages: 2,
                pages: [qnaPage(10, 1, "saved one"), qnaPage(11, 2, "saved two")] };
  const saves = [];
  const app = loadApp({
    "/api/books": [],
    "/api/qna/documents": [],
    "/api/qna/documents/1": () => structuredClone(doc),
    "/api/qna/pages/10": () => doc.pages[0],
    "/api/qna/pages/11": () => doc.pages[1],
    "PUT /api/qna/pages/10": (body) => {
      const sent = JSON.parse(body);
      saves.push(sent);
      Object.assign(doc.pages[0], sent);
      return doc.pages[0];
    },
  });
  const text = app.$("qna-text");
  async function type(value) {
    text.value = value;
    await text.fire("input");
  }
  return { app, doc, text, type, saves };
}

test("toggling the page image keeps an unsaved correction", async () => {
  const { app, text, type } = setup();
  await app.eval("openQnaDocument(1)");
  assert.equal(text.value, "saved one");
  await type("corrected by reviewer");

  await app.$("qna-image-toggle").fire("click");
  assert.equal(text.value, "corrected by reviewer");
  assert.match(app.$("qna-image").src, /kind=full/);
});

test("moving to another page and back restores the unsaved correction", async () => {
  const { app, text, type } = setup();
  await app.eval("openQnaDocument(1)");
  await type("corrected by reviewer");

  await app.$("qna-next-btn").fire("click");
  assert.equal(text.value, "saved two");
  await app.$("qna-prev-btn").fire("click");
  assert.equal(text.value, "corrected by reviewer");
  assert.match(app.$("qna-page-info").textContent, /unsaved changes/);
});

test("a background job finishing does not reset the page being edited", async () => {
  const { app, text, type } = setup();
  await app.eval("openQnaDocument(1)");
  await type("corrected by reviewer");

  await app.eval("openQnaDocument(1, 10, { refresh: true })");
  assert.equal(text.value, "corrected by reviewer");
});

test("saving clears the draft, and leaving with a draft asks first", async () => {
  const { app, text, type, saves } = setup();
  await app.eval("openQnaDocument(1)");
  await type("corrected by reviewer");

  let prevented = false;
  app.fireWindow("beforeunload", { preventDefault() { prevented = true; } });
  assert.ok(prevented, "closing the tab with an unsaved draft should prompt");

  await app.$("qna-save-btn").fire("click");
  await app.settle();
  assert.equal(saves.length, 1);
  assert.equal(saves[0].text, "corrected by reviewer");
  assert.equal(app.eval("qnaDrafts.size"), 0);

  await app.$("qna-image-toggle").fire("click");
  assert.equal(text.value, "corrected by reviewer");
  prevented = false;
  app.fireWindow("beforeunload", { preventDefault() { prevented = true; } });
  assert.ok(!prevented, "nothing unsaved - no prompt");
});

test("typing back to the saved text is not an unsaved change", async () => {
  const { app, type } = setup();
  await app.eval("openQnaDocument(1)");
  await type("something else");
  assert.equal(app.eval("qnaDrafts.size"), 1);
  await type("saved one");
  assert.equal(app.eval("qnaDrafts.size"), 0);
});
