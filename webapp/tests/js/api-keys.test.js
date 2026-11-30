// The API Keys panel's format check: terminal text pasted into a key field
// (the "401 Incorrect API key provided: Resolvin..." report) is flagged when
// pasted, not remembered across refreshes, and a bad value saved by an older
// version of the page is flagged as soon as it loads.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { loadApp } = require("./fake-dom");
const { apiKeyProblem } = require(path.join(__dirname, "..", "..", "frontend", "render.js"));

const PASTED = "Resolving deltas: 100% (12/12), done.";

test("apiKeyProblem flags obvious paste mistakes and accepts real key shapes", () => {
  assert.match(apiKeyProblem("openai", PASTED), /spaces or line breaks/);
  assert.match(apiKeyProblem("openai", "Resolving"), /start with sk-/);
  assert.match(apiKeyProblem("openai", "sk-ant-api03-x"), /Anthropic key/);
  assert.match(apiKeyProblem("anthropic", "sk-proj-x"), /OpenAI key/);
  assert.match(apiKeyProblem("azure-region", "review.invalid/"), /region id/);
  for (const [kind, ok] of [["openai", "sk-proj-abc"], ["openai", " sk-svcacct-abc\n"],
                            ["anthropic", "sk-ant-api03-abc"], ["azure-region", "East US"],
                            ["azure-key", "0123abcd"], ["openai", ""]]) {
    assert.equal(apiKeyProblem(kind, ok), "", `${kind}: ${JSON.stringify(ok)}`);
  }
});

test("a bad key remembered from an earlier visit is flagged on load", () => {
  const app = loadApp({ "/api/books": [] }, { storedItems: { ajandb_openai_key: PASTED } });
  assert.equal(app.$("openai-key-input").value, PASTED);
  assert.match(app.$("openai-key-hint").textContent, /spaces or line breaks/);
});

test("pasting terminal text is flagged and not remembered; a real key is", async () => {
  const app = loadApp({ "/api/books": [] });
  const input = app.$("openai-key-input");

  input.value = PASTED;
  await input.fire("input");
  assert.match(app.$("openai-key-hint").textContent, /spaces or line breaks/);
  assert.equal(app.storage.has("ajandb_openai_key"), false);

  input.value = "  sk-proj-abc123 ";
  await input.fire("input");
  assert.equal(app.$("openai-key-hint").textContent, "");
  assert.equal(app.storage.get("ajandb_openai_key"), "sk-proj-abc123");
});
