// User accounts in the app (backend/accounts.py): the header's account menu,
// viewer mode, API keys kept per account in the browser, changing your
// password, an admin's Manage users, the second reviewer picked from the
// editors, and who did what on books and pages - the pure helpers from
// render.js, the rest driven through the real app.js (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const render = require("../../frontend/render.js");
const { loadApp } = require("./fake-dom");

const JIP = { id: 1, name: "Apinya Jip", email: "jip@example.com", role: "editor", is_admin: true };
const MALEE = { id: 2, name: "Malee", email: "malee@example.com", role: "editor", is_admin: false };
const VEE = { id: 3, name: "Vee", email: "vee@example.com", role: "viewer", is_admin: false };

function signedIn(user) {
  return { accounts: "on", role: user.role, user: JSON.stringify(user) };
}

function body(request) {
  return typeof request.body === "string" ? JSON.parse(request.body) : request.body;
}

async function setup(routes = {}, options = {}) {
  const app = loadApp({ "/api/books": [], "/api/qna/documents": [], "/api/second-reviews": [], ...routes }, options);
  await app.settle();
  return app;
}

const USERS = [
  { ...JIP, disabled: false, must_change_password: false, last_sign_in_at: "2026-12-08T03:00:00+00:00" },
  { ...MALEE, disabled: false, must_change_password: true, last_sign_in_at: null },
  { ...VEE, disabled: true, must_change_password: false, last_sign_in_at: null },
];

// --- The pure helpers ---

test("who reviewed a book, and who reviewed and corrected a page, in words", () => {
  assert.equal(render.reviewersText([]), "");
  assert.equal(render.reviewersText(["Malee"]), "Reviewed by Malee");
  assert.equal(render.reviewersText(["Malee", "Som", "Jip", "Vee"]), "Reviewed by Malee, Som and 2 others");
  const day = (iso) => iso.slice(0, 10);
  assert.deepEqual(render.pageWho({ reviewed_by_name: "Malee", reviewed_at: "2026-12-06T01:00:00" }, day),
    ["Reviewed by Malee · 2026-12-06"]);
  assert.deepEqual(render.pageWho({ added_by_name: "Jip", edited_by_name: "Som", edited_at: "2026-12-07T01:00:00" }, day),
    ["Added by Jip", "Corrected by Som · 2026-12-07"]);
  assert.deepEqual(render.pageWho({}), []);  // from before accounts
  assert.equal(render.roleText(JIP), "Editor · admin");
  assert.equal(render.roleText(VEE), "Viewer");
});

// --- Before accounts ---

test("before accounts, the header offers to set them up and keys stay as they were", async () => {
  const app = await setup({}, { storedItems: { ajandb_anthropic_key: "sk-ant-api03-abcdefghijklmnopqrstuvwxyz" },
    bodyData: { accounts: "off", role: "editor", setup: "web" } });
  assert.equal(app.$("setup-accounts-link").classList.contains("hidden"), false);
  assert.equal(app.$("user-menu").classList.contains("hidden"), true);
  assert.equal(app.$("anthropic-key-input").value, "sk-ant-api03-abcdefghijklmnopqrstuvwxyz");
  assert.equal(app.eval("isViewer"), false);
});

// --- Signed in ---

test("signed in: the header says who, and Manage users is for admins", async () => {
  const app = await setup({}, { bodyData: signedIn(JIP) });
  assert.equal(app.$("user-menu").classList.contains("hidden"), false);
  assert.equal(app.$("setup-accounts-link").classList.contains("hidden"), true);
  assert.equal(app.$("user-initial").textContent, "A");
  assert.equal(app.$("user-menu-name").textContent, "Apinya");
  assert.equal(app.$("user-menu-email").textContent, "jip@example.com");
  assert.equal(app.$("user-menu-role").textContent, "Editor · admin");
  assert.equal(app.$("manage-users-btn").classList.contains("hidden"), false);

  const malee = await setup({}, { bodyData: signedIn(MALEE) });
  assert.equal(malee.$("manage-users-btn").classList.contains("hidden"), true);
  assert.equal(malee.$("user-menu-role").textContent, "Editor");
});

test("API keys are kept in the browser per account: the first to sign in gets the ones saved before", async () => {
  const key = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz";
  const app = await setup({}, { bodyData: signedIn(MALEE), storedItems: { ajandb_anthropic_key: key } });
  assert.equal(app.$("anthropic-key-input").value, key);
  assert.equal(app.storage.get("ajandb_anthropic_key:u2"), key);
  assert.equal(app.storage.has("ajandb_anthropic_key"), false);  // nobody else's now

  // Someone else on the same browser doesn't get Malee's.
  const other = await setup({}, { bodyData: signedIn(JIP), storedItems: { "ajandb_anthropic_key:u2": key } });
  assert.equal(other.$("anthropic-key-input").value, "");
  other.$("openai-key-input").value = "sk-proj-abcdefghijklmnopqrstuvwxyz0123";
  await other.$("openai-key-input").fire("input");
  assert.equal(other.storage.get("ajandb_openai_key:u1"), "sk-proj-abcdefghijklmnopqrstuvwxyz0123");
  await other.$("clear-keys-btn").fire("click");
  assert.equal(other.storage.has("ajandb_openai_key:u1"), false);
  assert.equal(other.storage.get("ajandb_anthropic_key:u2"), key);  // only your own are cleared
});

test("signing out ends the session on the server", async () => {
  const app = await setup({ "POST /logout": { signed_out: true } }, { bodyData: signedIn(MALEE) });
  await app.$("sign-out-btn").fire("click");
  assert.ok(app.requests.some((r) => r.method === "POST" && r.url === "/logout"));
});

test("a viewer reads from Data Search: no Data Store or QnA, and no second reviews to check", async () => {
  const app = await setup({}, { bodyData: signedIn(VEE) });
  assert.equal(app.eval("isViewer"), true);
  assert.equal(app.eval(`tabAllowed("upload")`), false);
  assert.equal(app.eval(`tabAllowed("qna")`), false);
  assert.equal(app.eval(`tabAllowed("search")`), true);
  await app.eval(`openCheck("tok1")`);
  assert.equal(app.requests.some((r) => r.url.startsWith("/api/second-reviews/")), false);
  assert.match(app.$("toast").textContent, /^Second reviews are for editors/);
});

// --- Your password ---

test("changing your password: the new one twice, then the server checks the current one", async () => {
  let reply = { status: 400, json: { detail: "Your current password isn't right." } };
  const app = await setup({ "POST /api/me/password": () => reply }, { bodyData: signedIn(MALEE) });
  await app.$("change-password-btn").fire("click");
  assert.equal(app.$("password-dialog").open, true);
  app.$("current-password").value = "old-pass-1";
  app.$("new-password").value = "new-pass-1";
  app.$("new-password2").value = "new-pass-2";
  await app.$("password-save-btn").fire("click");
  assert.equal(app.$("password-error").textContent, "The two new passwords don't match - type them again.");
  assert.equal(app.requests.some((r) => r.url === "/api/me/password"), false);

  app.$("new-password2").value = "new-pass-1";
  await app.$("password-save-btn").fire("click");
  await app.settle();
  assert.equal(app.$("password-error").textContent, "Your current password isn't right.");
  reply = { changed: true };
  await app.$("password-save-btn").fire("click");
  await app.settle();
  assert.deepEqual(body(app.requests.filter((r) => r.url === "/api/me/password").at(-1)),
    { current_password: "old-pass-1", new_password: "new-pass-1" });
  assert.equal(app.$("password-dialog").open, false);
  assert.match(app.$("toast").textContent, /^Password changed/);
});

// --- Manage users ---

test("Manage users lists everyone; adding someone shows their one-time password once", async () => {
  const app = await setup({
    "/api/users": USERS,
    "POST /api/users": (sent) => ({ user: { ...JSON.parse(sent), id: 4, disabled: false, must_change_password: true },
      temporary_password: "abcd-efgh-jkmn" }),
  }, { bodyData: signedIn(JIP) });
  await app.$("manage-users-btn").fire("click");
  await app.settle();
  assert.equal(app.$("users-dialog").open, true);
  const rows = app.$("users-list").children;
  assert.equal(rows.length, 3);
  assert.match(rows[0].innerHTML, /Apinya Jip \(you\)/);
  assert.doesNotMatch(rows[0].innerHTML, /data-action="toggle"/);  // no turning yourself off
  assert.match(rows[1].innerHTML, /hasn&#39;t chosen a password yet/);
  assert.match(rows[2].innerHTML, /turned off/);
  assert.match(rows[2].innerHTML, />Turn on</);
  assert.equal(rows[2].className, "user-row is-off");

  app.$("add-user-name").value = " Somchai ";
  app.$("add-user-email").value = "som@example.com";
  app.$("add-user-role").value = "viewer";
  app.$("add-user-admin").checked = true;
  await app.$("add-user-admin").fire("change");
  assert.equal(app.$("add-user-role").value, "editor");  // an admin is an editor
  await app.$("add-user-btn").fire("click");
  await app.settle();
  assert.deepEqual(body(app.requests.find((r) => r.method === "POST" && r.url === "/api/users")),
    { name: "Somchai", email: "som@example.com", role: "editor", is_admin: true });
  assert.equal(app.$("one-time-password").classList.contains("hidden"), false);
  assert.equal(app.$("one-time-password-value").value, "abcd-efgh-jkmn");
  assert.match(app.$("one-time-password-text").textContent, /^Somchai can sign in now, with som@example\.com/);
  assert.equal(app.$("add-user-name").value, "");
});

test("an admin changes a role, resets a password and turns an account off - the server's answer is what shows", async () => {
  const patches = [];
  const app = await setup({
    "/api/users": USERS,
    "PATCH /api/users/2": (sent) => { patches.push(JSON.parse(sent)); return { ...USERS[1], ...JSON.parse(sent) }; },
    "PATCH /api/users/1": { status: 409, json: { detail: "Keep at least one admin - make someone else an admin first." } },
    "POST /api/users/2/reset-password": { temporary_password: "wxyz-2345-6789" },
  }, { bodyData: signedIn(JIP) });
  await app.$("manage-users-btn").fire("click");
  await app.settle();
  const malee = app.$("users-list").children[1];
  const role = malee.querySelector('[data-field="role"]');
  role.value = "viewer";
  await role.fire("change");
  const admin = malee.querySelector('[data-field="is_admin"]');
  admin.checked = true;
  await admin.fire("change");
  await malee.querySelector('[data-action="toggle"]').fire("click");
  assert.deepEqual(patches, [{ role: "viewer" }, { is_admin: true, role: "editor" }, { disabled: true }]);

  await malee.querySelector('[data-action="reset"]').fire("click");
  await app.settle();
  assert.equal(app.$("one-time-password-value").value, "wxyz-2345-6789");
  assert.match(app.$("one-time-password-text").textContent, /^Malee's new one-time password/);

  // Refused (the last admin): said so, and the list drawn again from the server.
  const me = app.$("users-list").children[0];
  const myAdmin = me.querySelector('[data-field="is_admin"]');
  myAdmin.checked = false;
  await myAdmin.fire("change");
  await app.settle();
  assert.equal(app.$("users-error").textContent, "Keep at least one admin - make someone else an admin first.");
  assert.equal(app.$("manage-users-btn").classList.contains("hidden"), false);
});

test("an admin who gives up being admin loses Manage users at once", async () => {
  const app = await setup({ "/api/users": USERS, "PATCH /api/users/1": { ...USERS[0], is_admin: false } },
    { bodyData: signedIn(JIP) });
  await app.$("manage-users-btn").fire("click");
  await app.settle();
  const myAdmin = app.$("users-list").children[0].querySelector('[data-field="is_admin"]');
  myAdmin.checked = false;
  await myAdmin.fire("change");
  await app.settle();
  assert.equal(app.$("users-dialog").open, false);
  assert.equal(app.$("manage-users-btn").classList.contains("hidden"), true);
  assert.equal(app.$("user-menu-role").textContent, "Editor");
});

// --- Second review with accounts ---

test("with accounts, the second reviewer is picked from the editors - not yourself - and you're the sender", async () => {
  const app = await setup({
    "/api/editors": [JIP, MALEE, { id: 5, name: "Somchai", email: "som@example.com" }],
    "POST /api/second-reviews": (sent) => ({ ...JSON.parse(sent), token: "tok9", status: "waiting", round: 1,
      reviewer_email: "som@example.com", reviewer_name: "Somchai" }),
  }, { bodyData: signedIn(MALEE) });
  app.eval(`openSecondReviewDialog({ source_filename: "Book.pdf", total_pages: 3 })`);
  await app.settle();
  const options = app.$("second-review-to").children;
  assert.deepEqual(options.map((o) => o.textContent), ["Apinya Jip (jip@example.com)", "Somchai (som@example.com)"]);
  assert.equal(app.$("second-review-no-editors").classList.contains("hidden"), true);
  app.$("second-review-to").value = "5";
  app.$("second-review-note").value = "Page 2 please";
  await app.$("second-review-send-btn").fire("click");
  await app.settle();
  const sent = body(app.requests.find((r) => r.method === "POST" && r.url === "/api/second-reviews"));
  assert.equal(sent.reviewer_user_id, 5);
  assert.equal(sent.reviewer_email, "som@example.com");
  assert.equal(sent.requested_by, "Malee");
  assert.match(app.$("second-review-sent-text").textContent, /waits for Somchai to approve it/);
  assert.match(app.$("second-review-mail-btn").href, /^mailto:som@example\.com\?/);
});

test("with no other editor yet, the dialog says so and won't send", async () => {
  const app = await setup({ "/api/editors": [MALEE] }, { bodyData: signedIn(MALEE) });
  app.eval(`openSecondReviewDialog({ source_filename: "Book.pdf", total_pages: 3 })`);
  await app.settle();
  assert.equal(app.$("second-review-to").children.length, 0);
  assert.equal(app.$("second-review-no-editors").classList.contains("hidden"), false);
  assert.equal(app.$("second-review-send-btn").disabled, true);
});

test("a second review sent to someone else can't be opened to check, nor cancelled by a bystander", async () => {
  const info = {
    token: "tok1", source_filename: "Book.pdf", total_pages: 2, status: "waiting", round: 1,
    reviewer_email: "som@example.com", reviewer_name: "Somchai", requested_by: "Jip", note: "",
    pages_checked: 0, pages_stored: 2, comments: 0, missing_pages: [], has_scans: true, can_check: false,
    can_cancel: false, pages: [{ page_number: 1, checked: false, comment: "" }],
  };
  const app = await setup({ "/api/second-reviews/tok1": info, "/api/second-reviews": [info] },
    { bodyData: signedIn(MALEE) });
  const [item] = app.$("second-reviews-list").children;
  assert.match(item.innerHTML, /With Somchai · from Jip/);
  assert.doesNotMatch(item.innerHTML, /data-action="open"/);
  assert.doesNotMatch(item.innerHTML, /data-action="cancel"/);
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  assert.equal(app.eval("checkReview"), null);
  assert.equal(app.$("upload-job-meta").textContent, "It was sent to Somchai - only they, or an admin, can check it.");

  const card = app.eval(`renderBookCard(${JSON.stringify({
    id: 7, source_filename: "Book.pdf", total_pages: 2, pages_stored: 2, needs_review_count: 0, ready_for_publish: 0,
    labels: {}, resumable: false, has_original: true, second_review: info })})`);
  assert.doesNotMatch(card.innerHTML, /Open second review/);
  assert.doesNotMatch(card.innerHTML, /Cancel second review…/);
  assert.match(card.innerHTML, /Copy second review link/);
});

test("the verdict's news goes to the sender's account email", async () => {
  const info = {
    token: "tok1", source_filename: "Book.pdf", total_pages: 1, status: "waiting", round: 1,
    reviewer_email: "malee@example.com", reviewer_name: "Malee", requested_by: "Apinya Jip",
    requested_by_email: "jip@example.com", note: "", missing_pages: [], has_scans: false, can_check: true,
    pages: [{ page_number: 1, checked: true, comment: "" }],
  };
  const app = await setup({
    "/api/second-reviews/tok1": info,
    "/api/second-reviews/tok1/pages/1": { source_filename: "Book.pdf", total_pages: 1, page_number: 1, doc_id: 1,
      markdown: "Text", checked: true, comment: "", previous_comment: "", typos: [], image_base64: "" },
    "POST /api/second-reviews/tok1/approve": { ...info, status: "approved", decided_by: "Malee", comments: 0 },
  }, { bodyData: signedIn(MALEE) });
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  await app.$("check-finish-btn").fire("click");
  await app.$("check-approve-btn").fire("click");
  await app.settle();
  assert.deepEqual(body(app.requests.find((r) => r.url.endsWith("/approve"))), { decided_by: "Malee", note: "" });
  const tell = app.$("upload-job-actions").children.find((b) => b.textContent.startsWith("✉ Tell"));
  assert.equal(tell.textContent, "✉ Tell jip@example.com");
});

// --- Who did what, shown ---

test("book cards and pages say who reviewed, who's reviewing now, who corrected and who marked it ready", async () => {
  const app = await setup({}, { bodyData: signedIn(JIP) });
  const book = {
    id: 7, source_filename: "Book.pdf", total_pages: 3, pages_stored: 3, needs_review_count: 0, ready_for_publish: 1,
    ready_by_name: "Apinya Jip", ready_at: "2026-12-07T05:00:00+00:00", labels: {}, resumable: true, has_original: true,
    reviewed_by: ["Malee", "Somchai"], reviewing_now: "Malee", second_review: null,
  };
  const card = app.eval(`renderBookCard(${JSON.stringify(book)})`);
  assert.match(card.innerHTML, /<span class="book-who">Reviewed by Malee, Somchai<\/span>/);
  assert.match(card.innerHTML, /Being reviewed by Malee/);
  assert.doesNotMatch(card.innerHTML, /Incomplete/);
  assert.match(card.querySelector(".publish-toggle-btn").title, /^Marked ready for publish by Apinya Jip · /);

  const paused = app.eval(`renderBookCard(${JSON.stringify({ ...book, reviewing_now: null, review_paused_by: "Malee" })})`);
  assert.match(paused.innerHTML, /Incomplete · Malee/);

  const container = app.$("upload-chunks");
  app.eval(`renderChunks(document.getElementById("upload-chunks"), ${JSON.stringify([{
    id: 1, page_number: 1, markdown: "Text", confidence: 90, needs_review: false,
    reviewed_by_name: "Malee", reviewed_at: "2026-12-06T03:00:00+00:00",
    edited_by_name: "Somchai", edited_at: "2026-12-07T03:00:00+00:00" }])})`);
  const [page] = container.children;
  assert.match(page.innerHTML, /<span class="chunk-who">Reviewed by Malee · /);
  assert.match(page.innerHTML, /<span class="chunk-who">Corrected by Somchai · /);
});

test("Unfinished reviews say who has one open, or worked on it last", async () => {
  const entry = { source_filename: "Book.pdf", total_pages: 3, next_page: 2, pages_saved: 1, engine: "classical",
    model_name: "Classical OCR", has_draft: false, updated_at: "2026-12-08T01:00:00+00:00" };
  const app = await setup({ "/api/reviews/unfinished": [
    { ...entry, open_now: true, open_by: "Malee", user_name: "Malee" },
    { ...entry, source_filename: "Other.pdf", open_now: false, open_by: null, user_name: "Somchai" },
  ] }, { bodyData: signedIn(JIP) });
  await app.eval("loadUnfinishedReviews()");
  await app.settle();
  const [open, paused] = app.$("unfinished-list").children;
  assert.match(open.innerHTML, /open right now by Malee - Resume moves it here/);
  assert.match(paused.innerHTML, / · by Somchai/);
});

// --- From the code review ---

test("a check that's no longer yours to do (your role changed meanwhile) ends and says why", async () => {
  const info = {
    token: "tok1", source_filename: "Book.pdf", total_pages: 1, status: "waiting", round: 1,
    reviewer_email: "som@example.com", reviewer_name: "Somchai", requested_by: "Jip", note: "",
    missing_pages: [], has_scans: false, can_check: true, pages: [{ page_number: 1, checked: false, comment: "" }],
  };
  const refused = "This second review is for som@example.com - only they or an admin can check it.";
  const app = await setup({
    "/api/second-reviews/tok1": info,
    "/api/second-reviews/tok1/pages/1": { source_filename: "Book.pdf", total_pages: 1, page_number: 1, doc_id: 1,
      markdown: "Text", checked: false, comment: "", previous_comment: "", typos: [], image_base64: "" },
    "PUT /api/second-reviews/tok1/pages/1": { status: 403, json: { detail: refused } },
  }, { bodyData: signedIn(JIP) });
  await app.eval(`openCheck("tok1")`);
  await app.settle();
  app.$("check-comment-input").value = "a comment";
  await app.$("check-close-btn").fire("click");
  await app.settle();
  assert.equal(app.eval("checkReview"), null);
  assert.equal(app.$("upload-job-meta").textContent, refused);
});

test("if the editors can't be loaded, the dialog says so - not that there are none - and won't send", async () => {
  const app = await setup({ "/api/editors": { status: 500, json: { detail: "boom" } } }, { bodyData: signedIn(MALEE) });
  app.eval(`openSecondReviewDialog({ source_filename: "Book.pdf", total_pages: 3 })`);
  await app.settle();
  assert.equal(app.$("second-review-error").textContent, "Couldn't load the list of editors - close this and try again.");
  assert.equal(app.$("second-review-no-editors").classList.contains("hidden"), true);
  assert.equal(app.$("second-review-send-btn").disabled, true);
});

test("on a server, the app doesn't offer to set up accounts - that's done from its terminal", async () => {
  const app = await setup({}, { bodyData: { accounts: "off", role: "editor", setup: "server" } });
  assert.equal(app.$("setup-accounts-link").classList.contains("hidden"), true);
  assert.equal(app.$("user-menu").classList.contains("hidden"), true);
});
