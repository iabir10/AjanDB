// A review check that's on (second-model validation, the model ensemble)
// but didn't run on a page - a missing key, a failed call - says why on that
// page (backend review.py's check_notes), instead of quietly not happening.
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const PAGE = {
  page_number: 2, markdown: "Page two as read", confidence: 80, needs_review: true, flagged_snippets: [],
  typos: [], image_base64: "PNG", ensemble_diff: null, agreement_pct: null, confidence_spans: [],
};
const NOTE = "The model ensemble didn't run: it needs a GPT key under API keys.";

test("a check that didn't run on this page says why, and the next page without one doesn't", async () => {
  const app = loadApp({ "/api/books": [], "/api/qna/documents": [], "/api/second-reviews": [] });
  await app.settle();
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 3`);
  app.eval(`showReviewPage(${JSON.stringify({ ...PAGE, check_notes: [NOTE] })})`);
  assert.equal(app.$("review-check-notes").textContent, NOTE);
  assert.equal(app.$("review-check-notes").classList.contains("hidden"), false);

  app.eval(`showReviewPage(${JSON.stringify({ ...PAGE, page_number: 3, check_notes: [] })})`);
  assert.equal(app.$("review-check-notes").classList.contains("hidden"), true);
  // A page from before (or a saved page reopened) has none to show.
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  assert.equal(app.$("review-check-notes").classList.contains("hidden"), true);
});
