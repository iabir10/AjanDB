// A deliberately small fake DOM - just enough of the browser for app.js to
// load and for tests to drive its real event handlers under Node, without a
// jsdom dependency. Elements are created on demand (any getElementById id
// "exists"), remember their properties, and run their listeners when a test
// calls el.fire("input") / el.fire("click").
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const FRONTEND_DIR = path.join(__dirname, "..", "..", "frontend");

function makeClassList() {
  const set = new Set();
  return {
    add: (...c) => c.forEach((x) => set.add(x)),
    remove: (...c) => c.forEach((x) => set.delete(x)),
    toggle: (c, force) => {
      const on = force === undefined ? !set.has(c) : Boolean(force);
      if (on) set.add(c); else set.delete(c);
      return on;
    },
    contains: (c) => set.has(c),
  };
}

function makeElement(tag = "div", id = "") {
  const listeners = {};
  const el = {
    tagName: tag.toUpperCase(), id, value: "", checked: false, disabled: false,
    textContent: "", innerHTML: "", src: "", href: "", title: "", placeholder: "",
    type: "", className: "", files: [], children: [], options: [], dataset: {},
    style: { setProperty() {} }, classList: makeClassList(),
    offsetTop: 0, clientWidth: 0, clientTop: 0, scrollTop: 0, scrollLeft: 0, scrollHeight: 0,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter((f) => f !== fn); },
    fire(type, extra = {}) {
      const event = { type, target: el, preventDefault() {}, stopPropagation() {}, ...extra };
      return Promise.all((listeners[type] || []).map((fn) => fn(event)));
    },
    appendChild(child) { el.children.push(child); return child; },
    // innerHTML = "" is how app.js empties a <select> before refilling it.
    get innerHTML() { return el._innerHTML; },
    set innerHTML(html) { el._innerHTML = html; if (html === "") el.children = []; },
    _innerHTML: "",
    replaceChildren(...kids) { el.children = kids; },
    insertAdjacentHTML() {}, remove() {}, focus() {}, blur() {}, scrollIntoView() {},
    click() { return el.fire("click"); },
    scrollTo(arg) { el.lastScrollTo = arg; },
    naturalWidth: 0, naturalHeight: 0, offsetLeft: 0, offsetWidth: 0, offsetHeight: 0, clientHeight: 0,
    setAttribute() {}, getAttribute() { return null; }, removeAttribute() {},
    selectionStart: 0, selectionEnd: 0,
    setSelectionRange(start, end) { el.selectionStart = start; el.selectionEnd = end; },
    play() { return Promise.resolve(); }, pause() {},
    // The same child for the same selector, so a test can click a button
    // app.js found inside an element it filled with innerHTML.
    querySelector(sel) {
      el._children ||= new Map();
      if (!el._children.has(sel)) el._children.set(sel, makeElement());
      return el._children.get(sel);
    },
    querySelectorAll() { return []; },
    closest() { return null; }, contains() { return false; },
    getBoundingClientRect() { return { left: 0, top: 0, bottom: 0, right: 0, width: 0, height: 0 }; },
  };
  return el;
}

// Loads render.js + app.js into a fresh browser-like context. `routes` maps
// "METHOD /path" (or "/path" for GET) to a function(body) returning
// {status, json} or just the JSON value; unmatched requests answer 404.
// `storedItems` pre-fills localStorage, as if from an earlier visit.
// `bodyData`: what the server puts on <body> - who's signed in (see
// index_page in backend/main.py); none, as before accounts, by default.
function loadApp(routes = {}, { storedItems = {}, bodyData = {} } = {}) {
  const byId = new Map();
  const bySelector = new Map();
  const windowListeners = {};
  const documentListeners = {};
  const requests = [];

  const document = {
    getElementById(id) {
      if (!byId.has(id)) byId.set(id, makeElement("div", id));
      return byId.get(id);
    },
    querySelector(sel) {
      if (!bySelector.has(sel)) bySelector.set(sel, makeElement());
      return bySelector.get(sel);
    },
    querySelectorAll() { return []; },
    createElement: (tag) => makeElement(tag),
    addEventListener(type, fn) { (documentListeners[type] ||= []).push(fn); },
    removeEventListener() {},
    body: Object.assign(makeElement("body"), { dataset: { ...bodyData } }),
  };

  async function fetch(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const pathOnly = String(url).split("?")[0];
    requests.push({ method, url: String(url), body: options.body });
    const key = `${method} ${pathOnly}`;
    const handler = key in routes ? routes[key] : (method === "GET" && pathOnly in routes ? routes[pathOnly] : undefined);
    let result;
    if (handler === undefined) result = { status: 404, json: { detail: "not found" } };
    else result = typeof handler === "function" ? await handler(options.body) : structuredClone(handler);
    if (!result || typeof result !== "object" || !("json" in result)) result = { status: 200, json: result };
    const status = result.status || 200;
    return {
      ok: status >= 200 && status < 300, status,
      json: async () => result.json,
      blob: async () => new Blob([]),
      headers: { get: () => "application/json" },
    };
  }

  const storage = new Map(Object.entries(storedItems));
  const context = {
    document, fetch, console, setTimeout, clearTimeout, setInterval, clearInterval,
    URL, Blob, FormData, Promise, Map, Set, JSON, Math, Date, Number, String, Object, Array,
    RegExp, Error, encodeURIComponent, decodeURIComponent,
    localStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: (k) => storage.delete(k),
    },
    getComputedStyle: () => ({ fontSize: "16px" }),
    confirm: () => true, alert() {},
    Audio: function Audio() { return makeElement("audio"); },
  };
  context.window = context;
  context.addEventListener = (type, fn) => { (windowListeners[type] ||= []).push(fn); };
  context.removeEventListener = () => {};
  vm.createContext(context);
  for (const file of ["render.js", "app.js"]) {
    const code = fs.readFileSync(path.join(FRONTEND_DIR, file), "utf8");
    vm.runInContext(code, context, { filename: file });
  }

  return {
    context,
    requests,
    storage,
    $: (id) => document.getElementById(id),
    eval: (expr) => vm.runInContext(expr, context),
    fireWindow(type, event) { (windowListeners[type] || []).forEach((fn) => fn(event)); },
    fireDocument(type, event) {
      const e = { type, target: makeElement(), preventDefault() {}, ...event };
      return Promise.all((documentListeners[type] || []).map((fn) => fn(e)));
    },
    settle: () => new Promise((resolve) => setImmediate(resolve)),
  };
}

module.exports = { loadApp, makeElement };
