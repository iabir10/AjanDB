// Notifications (backend/notifications.py) in the app: the bell's count and
// list, the tab title, opening what one is about, marking them read, new
// ones as a toast (and a desktop alert, when turned on), driven through the
// real app.js (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const MALEE = { id: 2, name: "Malee", email: "malee@example.com", role: "editor", is_admin: false };
const signedIn = { accounts: "on", role: "editor", user: JSON.stringify(MALEE) };

const REQUEST = {
  id: 7, kind: "second_review_request", message: "Jip sent you Book.pdf for a second review",
  actor_name: "Jip", source_filename: "Book.pdf", total_pages: 3, token: "tok7",
  created_at: "2026-12-08T03:00:00+00:00", read: false,
};
const APPROVED = {
  id: 5, kind: "second_review_approved", message: "Som approved the second review of Other.pdf - it can be published",
  actor_name: "Som", source_filename: "Other.pdf", total_pages: 2, token: "tok5",
  created_at: "2026-12-07T03:00:00+00:00", read: true,
};

function body(request) {
  return typeof request.body === "string" ? JSON.parse(request.body) : request.body;
}

async function setup(routes = {}, options = {}) {
  const app = loadApp({ "/api/books": [], "/api/qna/documents": [], "/api/second-reviews": [], ...routes },
    { bodyData: signedIn, ...options });
  await app.settle();
  await app.settle();
  return app;
}

test("before accounts there's no bell, and nothing is asked for", async () => {
  const app = loadApp({ "/api/books": [], "/api/qna/documents": [], "/api/second-reviews": [] });
  await app.settle();
  assert.equal(app.$("notifications-menu").classList.contains("hidden"), true);
  assert.equal(app.requests.some((r) => r.url === "/api/notifications"), false);
});

test("the bell shows how many are unread - in the tab title too - and lists them, newest first", async () => {
  const app = await setup({ "/api/notifications": { unread: 1, items: [REQUEST, APPROVED] } });
  assert.equal(app.$("notifications-menu").classList.contains("hidden"), false);
  assert.equal(app.$("notifications-count").textContent, "1");
  assert.equal(app.$("notifications-count").classList.contains("hidden"), false);
  assert.equal(app.context.document.title, "(1) AjanDB");
  const [first, second] = app.$("notifications-list").children;
  assert.equal(first.className, "notification is-unread");
  assert.match(first.innerHTML, /Jip sent you Book\.pdf for a second review/);
  assert.equal(second.className, "notification");
  assert.equal(app.$("notifications-empty").classList.contains("hidden"), true);
  assert.equal(app.$("notifications-read-all-btn").disabled, false);
  // No toast for what was already there when the page opened.
  assert.equal(app.$("toast").textContent, "");
});

test("none: the count goes and the list says what will show up there", async () => {
  const app = await setup({ "/api/notifications": { unread: 0, items: [] } });
  assert.equal(app.$("notifications-count").classList.contains("hidden"), true);
  assert.equal(app.context.document.title, "AjanDB");
  assert.equal(app.$("notifications-empty").classList.contains("hidden"), false);
  assert.equal(app.$("notifications-read-all-btn").disabled, true);
});

test("opening one marks it read and goes to what it's about - the check, or the book", async () => {
  const app = await setup({
    "/api/notifications": { unread: 1, items: [REQUEST, APPROVED] },
    "POST /api/notifications/read": { marked: 1 },
    "/api/second-reviews/tok7": { status: 404, json: { detail: "gone" } },
  });
  const [request, approved] = app.$("notifications-list").children;
  await request.querySelector(".notification-btn").fire("click");
  await app.settle();
  assert.deepEqual(body(app.requests.find((r) => r.url === "/api/notifications/read")), { ids: [7] });
  assert.ok(app.requests.some((r) => r.url === "/api/second-reviews/tok7"), "the check is opened");

  await approved.querySelector(".notification-btn").fire("click");
  await app.settle();
  assert.equal(app.requests.filter((r) => r.url === "/api/notifications/read").length, 1);  // already read
  assert.equal(app.$("library-filter").value, "Other.pdf");
});

test("Mark all read marks every one", async () => {
  const app = await setup({ "/api/notifications": { unread: 1, items: [REQUEST] }, "POST /api/notifications/read": { marked: 1 } });
  await app.$("notifications-read-all-btn").fire("click");
  await app.settle();
  assert.deepEqual(body(app.requests.find((r) => r.url === "/api/notifications/read")), {});
});

test("one that arrives while the app is open shows as a toast, and the second reviews are brought up to date", async () => {
  let reply = { unread: 0, items: [APPROVED] };
  const app = await setup({ "/api/notifications": () => reply });
  const before = app.requests.filter((r) => r.url === "/api/second-reviews").length;
  reply = { unread: 1, items: [REQUEST, APPROVED] };
  await app.eval("loadNotifications()");
  await app.settle();
  assert.equal(app.$("toast").textContent, "Jip sent you Book.pdf for a second review");
  assert.equal(app.$("notifications-count").textContent, "1");
  assert.ok(app.requests.filter((r) => r.url === "/api/second-reviews").length > before);
  // Only once: the next look finds nothing new.
  app.$("toast").textContent = "";
  await app.eval("loadNotifications()");
  assert.equal(app.$("toast").textContent, "");
});

test("desktop alerts, once turned on, tell of new ones while AjanDB is in a background tab", async () => {
  let reply = { unread: 0, items: [] };
  const alerts = [];
  const app = await setup({ "/api/notifications": () => reply },
    { storedItems: { "ajandb_desktop_alerts:u2": "1" } });
  app.context.Notification = function Notification(title, options) { alerts.push([title, options.body]); };
  app.context.Notification.permission = "granted";
  app.context.document.visibilityState = "hidden";
  reply = { unread: 1, items: [REQUEST] };
  await app.eval("loadNotifications()");
  assert.deepEqual(alerts, [["AjanDB", "Jip sent you Book.pdf for a second review"]]);

  // Turned off: no more.
  app.eval("syncDesktopAlertsBtn()");
  assert.equal(app.$("desktop-alerts-btn").textContent, "Desktop alerts are on - turn off");
  await app.$("desktop-alerts-btn").fire("click");
  assert.equal(app.storage.has("ajandb_desktop_alerts:u2"), false);
  assert.equal(app.$("desktop-alerts-btn").textContent, "Also show them as desktop alerts");
});

test("turning desktop alerts on asks the browser, and says so if it's blocked", async () => {
  const app = await setup({ "/api/notifications": { unread: 0, items: [] } });
  let answer = "denied";
  app.context.Notification = function Notification() {};
  app.context.Notification.permission = "default";
  app.context.Notification.requestPermission = async () => answer;
  await app.$("desktop-alerts-btn").fire("click");
  assert.match(app.$("toast").textContent, /^Your browser blocked them/);
  assert.equal(app.storage.has("ajandb_desktop_alerts:u2"), false);
  answer = "granted";
  await app.$("desktop-alerts-btn").fire("click");
  assert.equal(app.storage.get("ajandb_desktop_alerts:u2"), "1");
});
