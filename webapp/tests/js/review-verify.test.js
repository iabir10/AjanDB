// "Verify with second model": choosing the provider AND the model, driven
// through the real app.js handlers (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

const CATALOG = {
  providers: [{ id: "anthropic", label: "Claude (Anthropic)" }, { id: "openai", label: "GPT (OpenAI)" }],
  models: {
    anthropic: [
      { id: "claude-opus-5-5", label: "Claude Opus 5.5 (recommended)", description: "Very accurate." },
      { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 (faster)", description: "Faster, half the price." },
    ],
    openai: [
      { id: "gpt-6.2-sol", label: "GPT-6.2 Sol (recommended)", description: "Balanced." },
      { id: "gpt-6-luna", label: "GPT-6 Luna (cheapest)", description: "Cheapest." },
    ],
  },
  defaults: { anthropic: "claude-opus-5-5", openai: "gpt-6.2-sol" },
  retiring: ["gpt-4o"],
};

const PAGE = {
  page_number: 1, markdown: "Some text", confidence: 90, needs_review: false, flagged_snippets: [],
  typos: [], image_base64: "", ensemble_diff: null, agreement_pct: null, confidence_spans: [],
};

const BY_OPUS = { engine: "vision", provider: "anthropic", model: "claude-opus-5-5" };

async function setup(convertedWith, { storedItems = {}, onVerify } = {}) {
  const sent = [];
  const app = loadApp({
    "/api/books": [], "/api/models": CATALOG,
    "POST /api/review/start": { session_id: "s1", total_pages: 1, page: PAGE, log: [], converted_with: convertedWith },
    "POST /api/review/s1/verify": (body) => {
      const request = JSON.parse(body);
      sent.push(request);
      return onVerify ? onVerify(request)
        : { provider: request.provider, model: request.model, agreement_ratio: 97, diff: [], log: [] };
    },
  }, { storedItems });
  await app.settle();  // the model catalog
  await app.eval("startReview({ name: 'scan.pdf' })");
  return { app, sent };
}

const options = (app) => app.$("verify-model-select").children.map((o) => o.value);
const hint = (app) => app.$("verify-model-hint").textContent;

test("it offers the second provider's models, defaulting to one that didn't convert the book", async () => {
  const { app } = await setup(BY_OPUS);
  assert.equal(app.$("verify-provider-select").value, "openai", "the other provider");
  assert.deepEqual(options(app), ["gpt-6.2-sol", "gpt-6-luna", "__custom__"]);
  assert.equal(app.$("verify-model-select").value, "gpt-6.2-sol");
  assert.equal(hint(app), "Second opinion: Balanced.");

  // Same provider as the conversion: its recommended model *is* the one that
  // converted the book, so the next one is picked instead.
  app.$("verify-provider-select").value = "anthropic";
  await app.$("verify-provider-select").fire("change");
  assert.equal(app.$("verify-model-select").value, "claude-sonnet-5-5");

  app.$("verify-model-select").value = "claude-opus-5-5";
  await app.$("verify-model-select").fire("change");
  assert.match(hint(app), /That's the model that converted this page/);
});

test("Verify sends the chosen model and names it in the result", async () => {
  const { app, sent } = await setup(BY_OPUS);
  app.$("verify-model-select").value = "gpt-6-luna";
  await app.$("verify-model-select").fire("change");
  await app.$("review-verify-btn").fire("click");
  await app.settle();

  assert.equal(sent.length, 1);
  assert.equal(sent[0].provider, "openai");
  assert.equal(sent[0].model, "gpt-6-luna");
  assert.equal(app.$("verify-agreement-label").textContent, "97% word-level agreement with GPT-6 Luna");
  assert.equal(app.$("verify-panel").classList.contains("hidden"), false);
});

test("a custom model id is sent trimmed, and remembered apart from the conversion choice", async () => {
  const { app, sent } = await setup(BY_OPUS);
  app.$("verify-model-select").value = "__custom__";
  await app.$("verify-model-select").fire("change");
  assert.equal(app.$("verify-model-custom").classList.contains("hidden"), false);
  app.$("verify-model-custom").value = "  gpt-6.3-nova  ";
  await app.$("verify-model-custom").fire("input");
  assert.match(hint(app), /passed through unchanged/);
  assert.equal(app.storage.get("ajandb_verify_model_openai"), "gpt-6.3-nova");
  assert.equal(app.storage.has("ajandb_model_openai"), false, "the conversion picker's choice is separate");

  await app.$("review-verify-btn").fire("click");
  await app.settle();
  assert.equal(sent[0].model, "gpt-6.3-nova");
  assert.equal(app.$("verify-agreement-label").textContent, "97% word-level agreement with gpt-6.3-nova");
});

test("the remembered second model comes back next time", async () => {
  const { app } = await setup(BY_OPUS, { storedItems: { ajandb_verify_model_openai: "gpt-6-luna" } });
  assert.equal(app.$("verify-model-select").value, "gpt-6-luna");
});

test("a remembered model its provider is shutting down is dropped", async () => {
  const { app } = await setup(BY_OPUS, { storedItems: { ajandb_verify_model_openai: "gpt-4o-2024-11-20" } });
  assert.equal(app.$("verify-model-select").value, "gpt-6.2-sol");
  assert.equal(app.storage.has("ajandb_verify_model_openai"), false);
});

test("a Tesseract-converted book can be checked with any model", async () => {
  const { app } = await setup({ engine: "classical", provider: null, model: null });
  assert.equal(app.$("verify-provider-select").value, "anthropic");
  assert.equal(app.$("verify-model-select").value, "claude-opus-5-5");
  assert.equal(hint(app), "Second opinion: Very accurate.");
});

test("resuming a book points the cross-check at the other provider too", async () => {
  const { app } = await setup(BY_OPUS);
  app.context.fetch = ((original) => async (url, opts) => (String(url).endsWith("/api/books/7/resume")
    ? { ok: true, status: 200, json: async () => ({
      session_id: "s2", total_pages: 3, page: PAGE, log: [],
      converted_with: { engine: "vision", provider: "openai", model: "gpt-6.2-sol" },
    }) }
    : original(url, opts)))(app.context.fetch);
  await app.eval("resumeReview(7)");
  assert.equal(app.$("verify-provider-select").value, "anthropic");
  assert.equal(app.$("verify-model-select").value, "claude-opus-5-5");
});

test("the server's own answer names the model when none was chosen", async () => {
  const { app, sent } = await setup(BY_OPUS, {
    onVerify: (request) => ({ provider: request.provider, model: "gpt-6.2-sol", agreement_ratio: 88, diff: [], log: [] }),
  });
  app.$("verify-model-select").value = "__custom__";  // custom, but left blank: the provider's default
  await app.$("verify-model-select").fire("change");
  await app.$("review-verify-btn").fire("click");
  await app.settle();
  assert.equal("model" in sent[0], false, "nothing sent - the server picks its default");
  assert.equal(app.$("verify-agreement-label").textContent, "88% word-level agreement with GPT-6.2 Sol");
});
