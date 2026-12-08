// Second review (backend/second_review.py): sending a finished book to
// someone else to double-check, the ready-written email and link, Data
// Store's list, the check itself on the review screen, and the book card's
// locks - the pure helpers from render.js, the rest driven through the real
// app.js handlers (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const render = require("../../frontend/render.js");
const { loadApp } = require("./fake-dom");

const PAGE = {
  page_number: 2, markdown: "Page two as read", confidence: 90, needs_review: false, flagged_snippets: [],
  typos: [], image_base64: "PNG", ensemble_diff: null, agreement_pct: null, confidence_spans: [],
};

const INFO = {
  token: "tok1", source_filename: "บ้านพอ.pdf", total_pages: 3, status: "waiting", round: 1,
  reviewer_email: "two@example.com", requested_by: "one@example.com", note: "Look closely at page 2",
  pages_checked: 1, pages_stored: 3, comments: 0, missing_pages: [], has_scans: true,
  pages: [
    { page_number: 1, doc_id: 11, needs_review: false, checked: true, comment: "", previous_comment: "" },
    { page_number: 2, doc_id: 12, needs_review: true, checked: false, comment: "", previous_comment: "" },
    { page_number: 3, doc_id: 13, needs_review: false, checked: false, comment: "", previous_comment: "" },
  ],
};

function checkPage(n, extra = {}) {
  return {
    source_filename: INFO.source_filename, total_pages: 3, page_number: n, doc_id: 10 + n,
    markdown: `Page ${n} as saved`, confidence: 90, needs_review: n === 2, checked: false, comment: "",
    previous_comment: "", typos: [], image_base64: `PNG${n}`, ...extra,
  };
}

function body(request) {
  return typeof request.body === "string" ? JSON.parse(request.body) : request.body;
}

async function setup(routes = {}) {
  const app = loadApp({ "/api/books": [], "/api/qna/documents": [], "/api/second-reviews": [], ...routes });
  await app.settle();
  return app;
}

function jobAction(app, label) {
  return app.$("upload-job-actions").children.find((b) => b.textContent === label);
}

// --- The pure helpers ---

test("the link carries the request's token, and the token is read back from the address", () => {
  const link = render.secondReviewLink("https://13-239-224-249.sslip.io/", "a-b_C9");
  assert.equal(link, "https://13-239-224-249.sslip.io/?second-review=a-b_C9");
  assert.equal(render.secondReviewTokenFrom("?second-review=a-b_C9"), "a-b_C9");
  assert.equal(render.secondReviewTokenFrom("?tab=1&second-review=x%20y#store"), "x y");
  assert.equal(render.secondReviewTokenFrom("?other=1"), "");
  assert.equal(render.secondReviewTokenFrom(""), "");
});

test("the email is written for the sender's own email app, without the password", () => {
  const url = render.secondReviewEmail({
    to: "checker+thai@example.com", book: "บ้านพอ.pdf", link: "https://site/?second-review=t",
    note: "Page 3 please", from: "Reviewer One",
  });
  assert.ok(url.startsWith("mailto:checker%2Bthai@example.com?subject="));
  const params = new URLSearchParams(url.slice(url.indexOf("?") + 1));
  assert.equal(params.get("subject"), "Second review: บ้านพอ.pdf");
  const text = params.get("body");
  assert.match(text, /Could you give "บ้านพอ.pdf" a second review in AjanDB\?/);
  assert.match(text, /\r\nPage 3 please\r\n/);
  assert.match(text, /Open it here: https:\/\/site\/\?second-review=t/);
  assert.match(text, /use the one you were given/);
  assert.match(text, /Reviewer One$/);
});

test("the news for the first reviewer says approved, or what to fix", () => {
  const read = (url) => new URLSearchParams(url.slice(url.indexOf("?") + 1));
  const approved = read(render.secondReviewDecisionEmail({
    to: "one@example.com", book: "b.pdf", approved: true, by: "Two", link: "https://site/#search" }));
  assert.equal(approved.get("subject"), "Second review approved: b.pdf");
  assert.match(approved.get("body"), /approved it - it can be marked ready for publish now/);
  const back = read(render.secondReviewDecisionEmail({
    to: "one@example.com", book: "b.pdf", approved: false, by: "Two", comments: 2, note: "See page 3",
    link: "https://site/#search" }));
  assert.equal(back.get("subject"), "Second review: changes needed in b.pdf");
  assert.match(back.get("body"), /sent it back to you with 2 comments\. The pages to fix are marked "needs review"/);
  assert.match(back.get("body"), /See page 3/);
});

test("a book's badge and publishing lock follow its second review", () => {
  const waiting = { status: "waiting", reviewer_email: "<b>@example.com" };
  assert.match(render.secondReviewBadgeHtml(waiting), /Second review: waiting/);
  assert.ok(render.secondReviewBadgeHtml(waiting).includes("&lt;b&gt;@example.com"));
  assert.match(render.secondReviewBadgeHtml({ status: "sent_back", decided_by: "Two" }), /sent back/);
  assert.match(render.secondReviewBadgeHtml({ status: "approved", decided_by: "Two" }), /✓ Second review/);
  assert.equal(render.secondReviewBadgeHtml({ status: "cancelled" }), "");
  assert.equal(render.secondReviewBadgeHtml(null), "");

  assert.equal(render.secondReviewBlocker({ status: "waiting", reviewer_email: "two@example.com" }),
    "Waiting for the second review by two@example.com.");
  assert.match(render.secondReviewBlocker({ status: "sent_back" }), /sent it back/);
  assert.equal(render.secondReviewBlocker({ status: "approved" }), "");
  assert.equal(render.secondReviewOpen({ status: "sent_back" }), true);
  assert.equal(render.secondReviewOpen({ status: "cancelled" }), false);
});

// --- Sending it ---

test("the last page offers 'Approve & send for second review', and it saves the page then asks who", async () => {
  const app = await setup({
    "POST /api/review/s1/approve": { done: true, total_saved: 3, category: "Dhamma", log: [],
      source_filename: "บ้านพอ (2).pdf", total_pages: 3 },
    "POST /api/second-reviews": (sent) => ({ ...INFO, ...JSON.parse(sent), token: "tok9", status: "waiting" }),
  });
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 3; reviewFileName = "บ้านพอ.pdf"`);
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);  // page 2 of 3
  assert.equal(app.$("review-send-second-btn").classList.contains("hidden"), true);
  app.eval(`showReviewPage(${JSON.stringify({ ...PAGE, page_number: 3 })})`);
  assert.equal(app.$("review-send-second-btn").classList.contains("hidden"), false);

  app.$("review-markdown").value = "Page three, corrected";
  await app.$("review-send-second-btn").fire("click");
  await app.settle();
  const approve = app.requests.find((r) => r.url === "/api/review/s1/approve");
  assert.deepEqual(body(approve), { markdown: "Page three, corrected", needs_review: false });
  // The book as the library names it, which can differ from the file's name.
  assert.equal(app.$("second-review-dialog").open, true);
  assert.equal(app.$("second-review-book").textContent, "บ้านพอ (2).pdf");
  assert.equal(app.$("second-review-sent").classList.contains("hidden"), true);

  app.$("second-review-email").value = "two@example.com";
  app.$("second-review-from").value = "one@example.com";
  app.$("second-review-note").value = "Look closely at page 2";
  await app.$("second-review-send-btn").fire("click");
  await app.settle();
  const sent = app.requests.find((r) => r.method === "POST" && r.url === "/api/second-reviews");
  assert.deepEqual(body(sent), {
    source_filename: "บ้านพอ (2).pdf", total_pages: 3, reviewer_email: "two@example.com",
    requested_by: "one@example.com", note: "Look closely at page 2",
  });
  // Sent: the ready-written email and the link to pass on.
  assert.equal(app.$("second-review-sent").classList.contains("hidden"), false);
  assert.equal(app.$("second-review-link").value, "/?second-review=tok9");
  assert.ok(app.$("second-review-mail-btn").href.startsWith("mailto:two@example.com?subject="));
  assert.equal(app.$("second-review-mail-btn").classList.contains("hidden"), false);
  assert.equal(app.storage.get("ajandb_reviewer_name"), "one@example.com");  // filled in next time
});

test("a finished review's card offers to send it for a second review, and a refusal is shown", async () => {
  const app = await setup({
    "POST /api/review/s1/approve": { done: true, total_saved: 3, category: "Dhamma", log: [],
      source_filename: "บ้านพอ.pdf", total_pages: 3 },
    "POST /api/second-reviews": { status: 400, json: { detail: "That doesn't look like an email address." } },
  });
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 3; reviewFileName = "บ้านพอ.pdf"`);
  app.eval(`showReviewPage(${JSON.stringify({ ...PAGE, page_number: 3 })})`);
  await app.$("review-approve-btn").fire("click");
  await app.settle();
  assert.equal(app.$("second-review-dialog").open, undefined);  // plain Approve & Save doesn't ask

  await jobAction(app, "Send for second review…").fire("click");
  assert.equal(app.$("second-review-dialog").open, true);
  await app.$("second-review-send-btn").fire("click");  // no email typed
  assert.equal(app.$("second-review-error").textContent, "Type the second reviewer's email.");
  assert.equal(app.requests.some((r) => r.url === "/api/second-reviews" && r.method === "POST"), false);

  app.$("second-review-email").value = "two";
  await app.$("second-review-send-btn").fire("click");
  await app.settle();
  assert.equal(app.$("second-review-error").textContent, "That doesn't look like an email address.");
  assert.equal(app.$("second-review-sent").classList.contains("hidden"), true);
});

// --- Data Store's list ---

test("Second reviews lists what's with a second reviewer and what's been sent back", async () => {
  const app = await setup({
    "/api/second-reviews": [
      { ...INFO, updated_at: "2026-12-06T08:00:00+00:00" },
      { ...INFO, token: "tok2", source_filename: "slips.pdf", status: "sent_back", decided_by: "Two",
        decision_note: "Two pages to fix", comments: 2, decided_at: "2026-12-06T09:00:00+00:00" },
    ],
  });
  assert.equal(app.$("second-reviews-card").classList.contains("hidden"), false);
  const [waiting, back] = app.$("second-reviews-list").children;
  assert.match(waiting.innerHTML, /With two@example\.com · from one@example\.com · sent .* · 1 of 3 pages checked/);
  assert.match(waiting.innerHTML, /“Look closely at page 2”/);
  assert.match(back.innerHTML, /Sent back by Two · .* · 2 comments to fix/);
  assert.match(back.innerHTML, /“Two pages to fix”/);

  // Sent back: sent again to the same reviewer, from the same form.
  await back.querySelector('[data-action="again"]').fire("click");
  assert.equal(app.$("second-review-email").value, "two@example.com");
  assert.equal(app.$("second-review-title").textContent, "Send it again for the second review");
});

// --- The check ---

function checkRoutes(extra = {}) {
  return {
    "/api/second-reviews/tok1": INFO,
    "/api/second-reviews/tok1/pages/2": checkPage(2),
    "/api/second-reviews/tok1/pages/3": checkPage(3),
    ...extra,
  };
}

test("the check opens at the first page not yet checked, on the review screen with its own controls", async () => {
  const app = await setup(checkRoutes());
  await app.eval(`openCheck("tok1")`);
  await app.settle();

  assert.equal(app.$("review-panel").classList.contains("hidden"), false);
  assert.equal(app.$("review-panel").classList.contains("is-checking"), true);
  assert.equal(app.$("review-session-label").textContent, "Second review");
  assert.equal(app.$("review-file-name").textContent, "บ้านพอ.pdf");
  assert.equal(app.$("review-progress").textContent, "Page 2 of 3");
  assert.equal(app.$("review-pages-text").textContent, "1 of 3 pages checked");
  assert.equal(app.$("review-markdown").value, "Page 2 as saved");
  assert.equal(app.$("review-image").src, "data:image/png;base64,PNG2");
  assert.equal(app.$("review-revisit-note").textContent, "one@example.com: “Look closely at page 2”");
  assert.equal(app.$("check-comment-input").placeholder, "Comment for one@example.com on this page - optional");
  assert.match(app.$("review-badges").innerHTML, /Needs review/);  // the first reviewer left it flagged
  // The review's own buttons step aside for the check's.
  for (const id of ["review-approve-btn", "review-skip-btn", "review-cancel-btn", "review-send-second-btn",
    "review-part-nav", "review-needs-review-label", "verify-row"]) {
    assert.equal(app.$(id).classList.contains("hidden"), true, id);
  }
  for (const id of ["check-done-btn", "check-next-btn", "check-finish-btn", "check-close-btn", "check-comment-row"]) {
    assert.equal(app.$(id).classList.contains("hidden"), false, id);
  }
  assert.equal(app.$("review-prev-page-btn").disabled, false);  // page 1 is before it
});

test("checking pages saves the edit and the comment, then Finish approves the book", async () => {
  const app = await setup(checkRoutes({
    "/api/second-reviews/tok1/pages/3": checkPage(3, { needs_review: true }),
    "PUT /api/second-reviews/tok1/pages/2": (sent) => ({ ...checkPage(2), ...JSON.parse(sent), needs_review: false }),
    "PUT /api/second-reviews/tok1/pages/3": (sent) => ({ ...checkPage(3), ...JSON.parse(sent), needs_review: false }),
    "POST /api/second-reviews/tok1/approve": { ...INFO, status: "approved", decided_by: "two@example.com", comments: 1 },
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();

  app.$("review-markdown").value = "Page 2, corrected";
  app.$("check-comment-input").value = "  I fixed a word on line 3  ";
  await app.fireDocument("keydown", { key: "Enter", ctrlKey: true });  // ✓ Checked, next
  await app.settle();
  const saves = app.requests.filter((r) => r.method === "PUT");
  assert.deepEqual(body(saves[0]), {
    markdown: "Page 2, corrected", base_markdown: "Page 2 as saved", comment: "I fixed a word on line 3", checked: true,
  });
  // On to page 3, the next one still to check.
  assert.equal(app.$("review-progress").textContent, "Page 3 of 3");
  assert.match(app.$("review-badges").innerHTML, /Needs review/);
  assert.equal(app.$("review-pages-text").textContent, "2 of 3 pages checked");
  assert.equal(app.$("check-next-btn").disabled, true);  // the last page

  await app.$("check-done-btn").fire("click");  // nothing changed: just the tick, for the text looked at
  await app.settle();
  assert.deepEqual(body(app.requests.filter((r) => r.method === "PUT")[1]),
    { checked: true, base_markdown: "Page 3 as saved" });
  // Checked: no longer flagged, on screen too.
  assert.equal(app.$("review-progress").textContent, "Page 3 of 3 · ✓ checked");
  assert.doesNotMatch(app.$("review-badges").innerHTML, /Needs review/);
  // Every page checked: the verdict.
  assert.equal(app.$("check-finish-dialog").open, true);
  assert.equal(app.$("check-finish-summary").textContent, "บ้านพอ.pdf: 3 of 3 pages checked, 1 comment");
  assert.equal(app.$("check-finish-by").value, "two@example.com");

  let asked = "";
  app.context.confirm = (message) => { asked = message; return true; };
  await app.$("check-approve-btn").fire("click");
  await app.settle();
  assert.match(asked, /You left 1 comment\. Approve anyway\?/);
  const approve = app.requests.find((r) => r.url === "/api/second-reviews/tok1/approve");
  assert.deepEqual(body(approve), { decided_by: "two@example.com", note: "" });
  assert.equal(app.$("review-panel").classList.contains("hidden"), true);
  assert.equal(app.eval("checkReview"), null);
  assert.equal(app.$("upload-job-title").textContent, "Second review approved - บ้านพอ.pdf");
  assert.ok(jobAction(app, "✉ Tell one@example.com"), "the first reviewer gave an email");
  assert.equal(app.storage.get("ajandb_checker_name"), "two@example.com");
});

test("sending back needs a comment or a note, so the first reviewer knows what to fix", async () => {
  const app = await setup(checkRoutes({
    "POST /api/second-reviews/tok1/send-back": { ...INFO, status: "sent_back", decided_by: "Two", comments: 0 },
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  await app.$("check-finish-btn").fire("click");
  assert.equal(app.$("check-finish-dialog").open, true);

  await app.$("check-send-back-btn").fire("click");
  assert.match(app.$("check-finish-error").textContent, /^Leave a comment on the pages to fix, or a note here/);
  assert.equal(app.requests.some((r) => r.url.endsWith("/send-back")), false);

  app.$("check-finish-note").value = "Page 2's heading is missing";
  app.$("check-finish-by").value = "Two";
  await app.$("check-send-back-btn").fire("click");
  await app.settle();
  const sent = app.requests.find((r) => r.url === "/api/second-reviews/tok1/send-back");
  assert.deepEqual(body(sent), { decided_by: "Two", note: "Page 2's heading is missing" });
  assert.equal(app.$("upload-job-title").textContent, "Sent back - บ้านพอ.pdf");
  assert.match(app.$("upload-job-meta").textContent, /Your note goes to one@example\.com\./);
});

test("an edit to a page someone else changed meanwhile is refused, and their version can be opened", async () => {
  let reads = 0;
  const app = await setup(checkRoutes({
    "/api/second-reviews/tok1/pages/2": () => checkPage(2, { markdown: reads++ ? "Their version" : "Page 2 as saved" }),
    "PUT /api/second-reviews/tok1/pages/2": { status: 409, json: {
      detail: "Someone else changed page 2 since you opened it - reload it to see their version." } },
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  app.$("review-markdown").value = "My version";

  let asked = "";
  app.context.confirm = (message) => { asked = message; return true; };
  await app.$("check-next-btn").fire("click");
  await app.settle();
  assert.match(asked, /^Someone else changed page 2 since you opened it/);
  assert.equal(app.$("review-markdown").value, "Their version");  // still on page 2, now as stored
  assert.equal(app.$("review-progress").textContent, "Page 2 of 3");
});

test("Close keeps the check to carry on later; a link to a finished review says so", async () => {
  const app = await setup(checkRoutes({
    "PUT /api/second-reviews/tok1/pages/2": (sent) => ({ ...checkPage(2), ...JSON.parse(sent) }),
    "/api/second-reviews/tok2": { ...INFO, token: "tok2", status: "approved", decided_by: "Two",
      decided_at: "2026-12-06T09:00:00+00:00" },
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  app.$("check-comment-input").value = "Line 1?";
  await app.$("check-close-btn").fire("click");
  await app.settle();
  assert.deepEqual(body(app.requests.find((r) => r.method === "PUT")), { comment: "Line 1?" });
  assert.equal(app.$("review-panel").classList.contains("hidden"), true);
  assert.equal(app.$("upload-job-title").textContent, "Second review paused - บ้านพอ.pdf");
  assert.match(app.$("upload-job-meta").textContent, /^1 of 3 pages checked\. Carry on any time from Second reviews/);

  await app.eval(`openCheck("tok2")`);
  await app.settle();
  assert.equal(app.$("review-panel").classList.contains("hidden"), true);
  assert.equal(app.$("upload-job-title").textContent, "Second review of บ้านพอ.pdf");
  assert.match(app.$("upload-job-meta").textContent, /^Two approved it on .* - there's nothing left to check\.$/);
});

test("a check can't open over a review in progress, nor a review resume over a check", async () => {
  const app = await setup(checkRoutes());
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 3`);
  await app.eval(`openCheck("tok1")`);
  assert.equal(app.requests.some((r) => r.url === "/api/second-reviews/tok1"), false);
  assert.match(app.$("toast").textContent, /^Finish the review on screen first/);

  app.eval(`reviewSessionId = null`);
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  await assert.rejects(app.eval(`resumeReview(5, "other.pdf")`), /Close the second review on screen first/);
});

// --- The library ---

test("a book waiting for its second review can't be marked ready or exported as the final Word file", async () => {
  const app = await setup();
  const book = {
    id: 7, source_filename: "บ้านพอ.pdf", total_pages: 3, pages_stored: 3, needs_review_count: 0,
    ready_for_publish: 0, labels: {}, resumable: false, has_original: true,
    second_review: { ...INFO, status: "waiting" },
  };
  const card = app.eval(`renderBookCard(${JSON.stringify(book)})`);
  assert.match(card.innerHTML, /Second review: waiting/);
  assert.match(card.innerHTML, /Open second review/);
  assert.match(card.innerHTML, /Cancel second review…/);
  assert.doesNotMatch(card.innerHTML, /Send for second review…/);
  const publish = card.querySelector(".publish-toggle-btn");
  assert.equal(publish.disabled, true);
  assert.equal(publish.title, "Waiting for the second review by two@example.com.");
  assert.equal(app.eval(`docxExportBlocker(${JSON.stringify(book)})`), "Waiting for the second review by two@example.com.");

  const done = { ...book, second_review: { ...INFO, status: "approved", decided_by: "Two" } };
  const doneCard = app.eval(`renderBookCard(${JSON.stringify(done)})`);
  assert.match(doneCard.innerHTML, /✓ Second review/);
  assert.match(doneCard.innerHTML, /Send for second review…/);
  assert.equal(doneCard.querySelector(".publish-toggle-btn").disabled, false);
});

test("a sent-back book shows each page's comment, and a library save says what it started from", async () => {
  const app = await setup({ "PUT /api/documents/12": (sent) => ({ id: 12, ...JSON.parse(sent) }) });
  const container = app.$("chunks-under-test");
  app.eval(`renderChunks(document.getElementById("chunks-under-test"), ${JSON.stringify([
    { id: 11, page_number: 1, markdown: "One", confidence: 90, needs_review: 0 },
    { id: 12, page_number: 2, markdown: "Two", confidence: 90, needs_review: 1 },
  ])}, { 2: "Line 3: <wrong> word" })`);
  const [first, second] = container.children;
  assert.doesNotMatch(first.innerHTML, /Second reviewer/);
  assert.match(second.innerHTML, /<strong>Second reviewer:<\/strong> Line 3: &lt;wrong&gt; word/);

  await second.querySelector(".edit-chunk-btn").fire("click");
  second.querySelector(".chunk-edit-textarea").value = "Two, fixed";
  await second.querySelector(".chunk-save-btn").fire("click");
  await app.settle();
  const save = app.requests.find((r) => r.url === "/api/documents/12");
  assert.deepEqual(body(save), { markdown: "Two, fixed", needs_review: true, base_markdown: "Two" });
});

// --- Found on the second pass ---

test("a long note is shortened in the email (mail apps cut long links), never in AjanDB", () => {
  const note = "ก".repeat(400);
  const url = render.secondReviewEmail({ to: "a@b.co", book: "b.pdf", link: "https://s/?second-review=t", note });
  const text = new URLSearchParams(url.slice(url.indexOf("?") + 1)).get("body");
  assert.ok(text.includes(`${"ก".repeat(150)}… (the whole note is in AjanDB)`));
  assert.ok(!text.includes("ก".repeat(151)));
  assert.equal(render.noteForEmail("Short note"), "Short note");
  assert.ok(url.length < 2000, `mailto: link of ${url.length} characters`);
});

test("nothing can be typed while a page is being saved, and what was saved is what counts", async () => {
  let answer;
  const app = await setup(checkRoutes({
    "PUT /api/second-reviews/tok1/pages/2": (sent) => new Promise((resolve) => {
      answer = () => resolve({ ...checkPage(2), ...JSON.parse(sent) });
    }),
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  app.$("review-markdown").value = "Page 2, fixed";
  const moving = app.$("check-next-btn").fire("click");
  await app.settle();
  assert.equal(app.$("review-markdown").readOnly, true);
  assert.equal(app.$("check-comment-input").readOnly, true);
  assert.equal(app.$("check-done-btn").disabled, true);
  answer();
  await moving;
  await app.settle();
  assert.equal(app.$("review-markdown").readOnly, false);
  assert.equal(app.$("review-progress").textContent, "Page 3 of 3");
});

test("a page changed since it was checked says so, and asks to be checked again", async () => {
  const app = await setup(checkRoutes({
    "/api/second-reviews/tok1": { ...INFO, round: 2, note: "",
      pages: INFO.pages.map((p) => (p.page_number === 2 ? { ...p, changed_since_check: true } : p)) },
    "/api/second-reviews/tok1/pages/2": checkPage(2, { changed_since_check: true }),
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  assert.equal(app.$("review-progress").textContent, "Page 2 of 3 · changed since you checked it");
  assert.equal(app.$("review-revisit-note").textContent,
    "one@example.com sent it again after fixing the pages you commented on.");
});

test("opening another book's check saves this page and switches; one that's closed brings the form back", async () => {
  const app = await setup(checkRoutes({
    "PUT /api/second-reviews/tok1/pages/2": (sent) => ({ ...checkPage(2), ...JSON.parse(sent) }),
    "/api/second-reviews/tok3": { ...INFO, token: "tok3", status: "cancelled" },
    "/api/second-reviews/tok4": { ...INFO, token: "tok4", source_filename: "other.pdf" },
    "/api/second-reviews/tok4/pages/2": checkPage(2, { source_filename: "other.pdf", markdown: "Other page 2" }),
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  app.$("check-comment-input").value = "Check the title";

  await app.eval(`openCheck("tok4")`);
  await app.settle();
  assert.deepEqual(body(app.requests.find((r) => r.method === "PUT")), { comment: "Check the title" });
  assert.equal(app.$("review-file-name").textContent, "other.pdf");
  assert.equal(app.$("review-markdown").value, "Other page 2");
  assert.equal(app.$("check-comment-input").value, "");

  await app.eval(`openCheck("tok3")`);
  await app.settle();
  assert.equal(app.eval("checkReview"), null);
  assert.equal(app.$("review-panel").classList.contains("hidden"), true);
  assert.equal(app.$("upload-form-card").classList.contains("hidden"), false);  // the form is back
  assert.equal(app.$("upload-job-meta").textContent, "Its second review was cancelled - there's nothing to check.");
});

test("the same check opened again isn't read again, and a double click opens it once", async () => {
  const app = await setup(checkRoutes());
  const opening = [app.eval(`openCheck("tok1")`), app.eval(`openCheck("tok1")`)];
  await Promise.all(opening);
  await app.settle();
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  assert.equal(app.requests.filter((r) => r.url === "/api/second-reviews/tok1").length, 1);
  assert.equal(app.requests.filter((r) => r.url === "/api/second-reviews/tok1/pages/2").length, 1);
});

test("leaving the site with an unsaved edit or comment on the page asks first", async () => {
  const app = await setup(checkRoutes());
  const leave = () => {
    const event = { prevented: false, preventDefault() { this.prevented = true; } };
    app.fireWindow("beforeunload", event);
    return event.prevented;
  };
  assert.equal(leave(), false);  // no check open
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  assert.equal(leave(), false);  // nothing changed yet
  app.$("check-comment-input").value = "Line 2?";
  assert.equal(leave(), true);
  app.$("check-comment-input").value = "";
  app.$("review-markdown").value = "Page 2, edited";
  assert.equal(leave(), true);
});

test("Second reviews says when the round was sent, not when a page was last saved", async () => {
  const app = await setup({
    "/api/second-reviews": [{ ...INFO, sent_at: "2026-12-04T08:00:00+00:00", updated_at: "2026-12-06T08:00:00+00:00" }],
  });
  const [item] = app.$("second-reviews-list").children;
  const sent = app.eval(`formatShortDate("2026-12-04T08:00:00+00:00")`);
  const lastSaved = app.eval(`formatShortDate("2026-12-06T08:00:00+00:00")`);
  assert.ok(item.innerHTML.includes(`sent ${sent}`), item.innerHTML);
  assert.ok(!item.innerHTML.includes(lastSaved));
});

test("a book with no scan shows a note in place of the scan viewer, and a review afterwards gets it back", async () => {
  const app = await setup(checkRoutes({ "/api/second-reviews/tok1/pages/2": checkPage(2, { image_base64: "" }) }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  for (const id of ["review-image", "review-image-viewport", "review-marks-btn"]) {
    assert.equal(app.$(id).classList.contains("hidden"), true, id);
  }
  assert.equal(app.$("review-no-scan").classList.contains("hidden"), false);

  await app.$("check-close-btn").fire("click");
  await app.settle();
  app.eval(`reviewSessionId = "s1"; reviewTotalPages = 3`);
  app.eval(`showReviewPage(${JSON.stringify(PAGE)})`);
  for (const id of ["review-image", "review-image-viewport", "review-marks-btn", "review-part-nav"]) {
    assert.equal(app.$(id).classList.contains("hidden"), false, id);
  }
  assert.equal(app.$("review-no-scan").classList.contains("hidden"), true);
  assert.equal(app.$("review-session-label").textContent, "Reviewing");
});

test("the 'Tell' email goes to the address in what the first reviewer typed as their name or email", async () => {
  assert.equal(render.emailIn("Malee <malee@example.com>"), "malee@example.com");
  assert.equal(render.emailIn("malee@example.com"), "malee@example.com");
  assert.equal(render.emailIn("มาลี (malee@example.co.th)."), "malee@example.co.th");
  assert.equal(render.emailIn("Malee"), "");
  assert.equal(render.emailIn("a@b"), "");
  assert.equal(render.emailIn(null), "");

  const app = await setup(checkRoutes({
    "/api/second-reviews/tok1": { ...INFO, requested_by: "Malee <malee@example.com>" },
    "POST /api/second-reviews/tok1/approve": { ...INFO, status: "approved", decided_by: "Two", comments: 0 },
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  await app.$("check-finish-btn").fire("click");
  app.context.confirm = () => true;  // "1 page not checked yet. Approve anyway?"
  await app.$("check-approve-btn").fire("click");
  await app.settle();
  app.eval(`openMailto = (url) => { globalThis.__mailto = url; }`);
  await jobAction(app, "✉ Tell malee@example.com").fire("click");
  assert.match(app.eval("__mailto"), /^mailto:malee@example\.com\?subject=Second%20review%20approved/);

  // Just a name: nobody to write to.
  const named = await setup(checkRoutes({
    "/api/second-reviews/tok1": { ...INFO, requested_by: "Malee" },
    "POST /api/second-reviews/tok1/approve": { ...INFO, status: "approved", decided_by: "Two", comments: 0 },
  }));
  await named.eval(`openCheck("tok1")`);
  await named.settle();
  await named.$("check-finish-btn").fire("click");
  named.context.confirm = () => true;
  await named.$("check-approve-btn").fire("click");
  await named.settle();
  assert.equal(named.$("upload-job-actions").children.some((b) => b.textContent.startsWith("✉ Tell")), false);
});

test("a check whose book was deleted, or that was decided elsewhere, ends and says why instead of sticking", async () => {
  const gone = "There's no second review at that link - it may have been for a book that has since been deleted.";
  const app = await setup(checkRoutes({
    "PUT /api/second-reviews/tok1/pages/2": { status: 404, json: { detail: gone } },
  }));
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  app.$("check-comment-input").value = "a comment";
  await app.$("check-close-btn").fire("click");
  await app.settle();
  assert.equal(app.eval("checkReview"), null);
  assert.equal(app.$("review-panel").classList.contains("hidden"), true);
  assert.equal(app.$("upload-job-title").textContent, "Second review of บ้านพอ.pdf");
  assert.equal(app.$("upload-job-meta").textContent, gone);

  // Moving to a page that's gone, likewise.
  const moved = await setup(checkRoutes({
    "/api/second-reviews/tok1/pages/3": { status: 404, json: { detail: gone } },
  }));
  await moved.eval(`openCheck("tok1")`);
  await moved.settle();
  await moved.$("check-next-btn").fire("click");
  await moved.settle();
  assert.equal(moved.eval("checkReview"), null);
  assert.equal(moved.$("upload-job-meta").textContent, gone);

  // Approved in another window while the Finish dialog was open.
  const decided = "This second review is finished - Two approved it.";
  const twice = await setup(checkRoutes({
    "POST /api/second-reviews/tok1/approve": { status: 409, json: { detail: decided } },
  }));
  await twice.eval(`openCheck("tok1")`);
  await twice.settle();
  await twice.$("check-finish-btn").fire("click");
  twice.context.confirm = () => true;
  await twice.$("check-approve-btn").fire("click");
  await twice.settle();
  assert.equal(twice.eval("checkReview"), null);
  assert.equal(twice.$("check-finish-dialog").open, false);
  assert.equal(twice.$("upload-job-meta").textContent, decided);

  // A refusal that isn't about the review as a whole stays in the dialog.
  const refused = await setup(checkRoutes({
    "POST /api/second-reviews/tok1/send-back": { status: 400, json: { detail: "Keep the note under 2000 characters." } },
  }));
  await refused.eval(`openCheck("tok1")`);
  await refused.settle();
  await refused.$("check-finish-btn").fire("click");
  refused.$("check-finish-note").value = "a note";
  await refused.$("check-send-back-btn").fire("click");
  await refused.settle();
  assert.notEqual(refused.eval("checkReview"), null);
  assert.equal(refused.$("check-finish-error").textContent, "Keep the note under 2000 characters.");
});

test("a check or a resumed review waits while a plain upload is still converting", async () => {
  const app = await setup(checkRoutes());
  app.eval(`uploadConverting = "Bulk book.pdf"`);
  await app.eval(`openCheck("tok1")`);
  assert.equal(app.requests.some((r) => r.url === "/api/second-reviews/tok1"), false);
  assert.equal(app.$("toast").textContent, "Bulk book.pdf is still being converted - open the second review once it's done.");
  await assert.rejects(app.eval(`resumeReview(5, "other.pdf")`), /^Error: Bulk book\.pdf is still being converted - resume this once it's done\.$/);
  assert.equal(app.requests.some((r) => r.url.endsWith("/resume")), false);

  app.eval(`uploadConverting = ""`);
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  assert.notEqual(app.eval("checkReview"), null);
});
