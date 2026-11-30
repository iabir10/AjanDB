// The review editor's tools: the doubtful-part navigator (previous / next /
// "Looks right" / "Type it in…"), Find & replace, and undoable edits - driven
// through the real app.js handlers (tests/js/fake-dom.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp } = require("./fake-dom");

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

async function open(page = PAGE, routes = {}) {
  const app = loadApp({ "/api/books": [], "/api/models": { providers: [], models: {}, defaults: {} }, ...routes });
  await app.settle();
  app.eval("reviewTotalPages = 1; reviewSessionId = 'demo'");
  app.eval(`showReviewPage(${JSON.stringify(page)})`);
  return app;
}

const label = (app) => app.$("review-part-label").textContent;
const selection = (app) => [app.$("review-markdown").selectionStart, app.$("review-markdown").selectionEnd];

test("the navigator counts the parts, and steps back as well as forward, wrapping round", async () => {
  const app = await open();
  const text = PAGE.markdown;
  assert.equal(label(app), "3 doubtful parts to check");
  assert.equal(app.$("review-looks-right-btn").disabled, true, "nothing selected yet");

  await app.$("review-prev-uncertain-btn").fire("click");  // from the top: wraps to the last
  assert.deepEqual(selection(app), [text.lastIndexOf("shaky"), text.length]);
  assert.equal(label(app), "Part 3 of 3 · below 60% sure");
  assert.equal(app.$("review-looks-right-btn").disabled, false);

  await app.fireDocument("keydown", { key: "p", altKey: true });
  assert.equal(selection(app)[0], text.indexOf("so-so"));
  assert.equal(label(app), "Part 2 of 3 · 60–84% sure");

  await app.fireDocument("keydown", { key: "N", altKey: true, shiftKey: true });  // caps lock / shift too
  assert.equal(selection(app)[0], text.lastIndexOf("shaky"));
});

test("the shortcuts work with a Thai keyboard layout, and only while the review is on screen", async () => {
  const app = await open();
  await app.fireDocument("keydown", { key: "ื", code: "KeyN", altKey: true });  // Alt+N on a Thai layout
  assert.equal(selection(app)[0], PAGE.markdown.indexOf("shaky"));
  await app.fireDocument("keydown", { key: "้", code: "KeyH", ctrlKey: true });  // Ctrl+H
  assert.equal(app.$("review-find-bar").classList.contains("hidden"), false);

  app.$("review-panel").offsetParent = null;  // the reviewer switched to another tab
  await app.fireDocument("keydown", { key: "n", code: "KeyN", altKey: true });
  assert.equal(selection(app)[0], PAGE.markdown.indexOf("shaky"), "no step from another tab");
});

test("moving the cursor off a part updates what 'Looks right' would apply to", async () => {
  const app = await open();
  await app.$("review-next-uncertain-btn").fire("click");
  assert.equal(app.$("review-looks-right-btn").disabled, false);
  app.$("review-markdown").setSelectionRange(2, 2);  // clicked into "Clear heading"
  await app.$("review-markdown").fire("mouseup");
  assert.equal(app.$("review-looks-right-btn").disabled, true);
  assert.equal(label(app), "3 doubtful parts to check");
});

test("clicking into a tinted part makes it the current one, ringed in the editor", async () => {
  const app = await open();
  const editor = app.$("review-markdown");
  const at = PAGE.markdown.indexOf("so-so line") + 3;
  editor.setSelectionRange(at, at);  // a click inside the amber part
  await editor.fire("mouseup");
  assert.equal(label(app), "Part 2 of 3 · 60–84% sure");
  assert.equal(app.$("review-looks-right-btn").disabled, false);
  const tint = app.$("review-markdown-confidence").innerHTML;
  assert.match(tint, /<mark class="confidence-mid is-current">so-so line<\/mark>/);
  assert.equal((tint.match(/is-current/g) || []).length, 1);

  await app.fireDocument("keydown", { key: "y", altKey: true });  // confirms the part the cursor is in
  assert.ok(!app.$("review-markdown-confidence").innerHTML.includes("confidence-mid"));
});

test("a page that opens with a doubtful line doesn't start with it picked", async () => {
  const app = await open({ ...PAGE, markdown: PAGE.markdown.replace("Clear heading\n\n", "") });
  assert.deepEqual(selection(app), [0, 0]);  // the cursor sits on the first part's edge
  assert.equal(label(app), "3 doubtful parts to check");
  assert.equal(app.$("review-looks-right-btn").disabled, true);
  assert.ok(!app.$("review-markdown-confidence").innerHTML.includes("is-current"));
  await app.$("review-next-uncertain-btn").fire("click");
  assert.equal(label(app), "Part 1 of 3 · below 60% sure", "Next picks it");
});

test("'Looks right' clears a part's tint, outline and badge, then moves on", async () => {
  const app = await open();
  Object.assign(app.$("review-image"), { naturalWidth: 1000, naturalHeight: 1400 });
  Object.assign(app.$("review-image-stage"), { clientWidth: 700, clientHeight: 700 });
  await app.$("review-next-uncertain-btn").fire("click");  // the first "shaky OCR line"

  await app.$("review-looks-right-btn").fire("click");
  const tint = app.$("review-markdown-confidence").innerHTML;
  assert.ok(!tint.includes("confidence-low"), "both copies of the confirmed text are cleared");
  assert.ok(tint.includes("confidence-mid"), "the other part keeps its tint");
  assert.ok(!app.$("review-badges").innerHTML.includes("below 60%"));
  assert.match(app.$("review-badges").innerHTML, /1 part 60–84% sure/);
  assert.deepEqual(app.$("review-scan-boxes").children.map((b) => b.className), ["scan-box scan-box-mid"]);
  assert.equal(selection(app)[0], PAGE.markdown.indexOf("so-so"), "advanced to the next part");
  assert.equal(label(app), "Part 1 of 1 · 60–84% sure");
  assert.equal(app.$("review-markdown").value, PAGE.markdown, "the text itself is untouched");
});

test("settling every part unticks 'Still needs review'", async () => {
  const app = await open();
  const tick = app.$("review-needs-review-checkbox");
  assert.equal(tick.checked, true);
  assert.match(app.$("review-badges").innerHTML, /Needs review/);
  await app.$("review-next-uncertain-btn").fire("click");
  await app.fireDocument("keydown", { key: "y", altKey: true });
  assert.equal(tick.checked, true, "one part is still left");
  await app.fireDocument("keydown", { key: "y", altKey: true });

  assert.equal(tick.checked, false);
  assert.ok(!app.$("review-badges").innerHTML.includes("Needs review"), "the badge shows what will be saved");
  assert.equal(label(app), "✓ All doubtful parts checked - “Still needs review” unticked");
  assert.equal(app.$("review-part-label").classList.contains("is-done"), true);
  assert.equal(app.$("review-next-uncertain-btn").disabled, true);
});

test("the 'unticked' note stays while the cursor moves about", async () => {
  const app = await open();
  await app.$("review-next-uncertain-btn").fire("click");
  await app.$("review-looks-right-btn").fire("click");
  await app.$("review-looks-right-btn").fire("click");
  await app.$("review-markdown").fire("select");  // the browser's own event, after the selection changed
  assert.equal(label(app), "✓ All doubtful parts checked - “Still needs review” unticked");
});

test("correcting the parts counts as settling them too - and an undo brings the tick back", async () => {
  const app = await open();
  const editor = app.$("review-markdown");
  const tick = app.$("review-needs-review-checkbox");
  editor.value = "Clear heading\n\nsteady line\n\nfine line\n\nsteady line";
  await editor.fire("input");
  assert.equal(tick.checked, false);
  assert.match(label(app), /^✓ All doubtful parts checked/);

  editor.value = PAGE.markdown;  // undone
  await editor.fire("input");
  assert.equal(tick.checked, true);
  assert.equal(label(app), "3 doubtful parts to check");
});

test("ticking the box by hand after it was unticked keeps it ticked", async () => {
  const app = await open();
  const editor = app.$("review-markdown");
  const tick = app.$("review-needs-review-checkbox");
  editor.value = "all fixed";
  await editor.fire("input");
  tick.checked = true;
  await tick.fire("change");
  assert.equal(label(app), "✓ All doubtful parts checked");
  editor.value = "all fixed, really";
  await editor.fire("input");
  assert.equal(tick.checked, true);
});

test("'Still needs review' stays ticked if the reviewer set it, or two models disagreed", async () => {
  const app = await open();
  const tick = app.$("review-needs-review-checkbox");
  await tick.fire("change");  // the reviewer's own choice
  await app.$("review-next-uncertain-btn").fire("click");
  await app.$("review-looks-right-btn").fire("click");
  await app.$("review-looks-right-btn").fire("click");
  assert.equal(tick.checked, true);
  assert.equal(label(app), "✓ All doubtful parts checked");

  const disputed = await open({
    ...PAGE, ensemble_diff: [{ agreement: "none", providers: { anthropic: "Clear heading", openai: "Clean heading" } }],
  });
  await disputed.$("review-next-uncertain-btn").fire("click");
  await disputed.$("review-looks-right-btn").fire("click");
  await disputed.$("review-looks-right-btn").fire("click");
  assert.equal(disputed.$("review-needs-review-checkbox").checked, true);
});

test("a page without doubtful parts says so, and leaves the tick-box alone", async () => {
  const app = await open({ ...PAGE, confidence_spans: [], needs_review: true });
  assert.equal(label(app), "Nothing doubtful on this page");
  assert.equal(app.$("review-needs-review-checkbox").checked, true);
  assert.equal(app.$("review-part-label").classList.contains("is-done"), false);
});

test("a new page starts its navigator afresh", async () => {
  const app = await open();
  await app.$("review-next-uncertain-btn").fire("click");
  await app.$("review-looks-right-btn").fire("click");
  app.eval(`showReviewPage(${JSON.stringify({ ...PAGE, page_number: 2 })})`);
  assert.equal(label(app), "3 doubtful parts to check", "confirmations don't carry over");
  assert.deepEqual(selection(app), [0, 0]);
  assert.match(app.$("review-markdown-confidence").innerHTML, /confidence-low/);
});

test("'Type it in…' shows only on an unreadable part, with its image, and replaces the image line", async () => {
  const app = await open(PAGE_WITH_UNREADABLE);
  const typeBtn = app.$("review-type-it-btn");
  await app.$("review-next-uncertain-btn").fire("click");
  assert.equal(typeBtn.classList.contains("hidden"), true, "not for an ordinary low-confidence part");

  await app.$("review-prev-uncertain-btn").fire("click");  // wraps to the unreadable one
  assert.equal(label(app), "Part 4 of 4 · couldn't be read");
  assert.equal(typeBtn.classList.contains("hidden"), false);

  await typeBtn.fire("click");
  const dialog = app.$("review-type-dialog");
  assert.equal(dialog.open, true);
  assert.equal(app.$("review-type-image").src, "/images/0123456789abcdef01234567.jpg");
  assert.equal(app.$("review-type-image").classList.contains("hidden"), false);

  app.$("review-type-input").value = "  ลายมือ เขียนว่า สวัสดี  ";
  await app.$("review-type-apply-btn").fire("click");
  assert.equal(dialog.open, false);
  assert.equal(app.$("review-markdown").value, `${PAGE.markdown}\n\nลายมือ เขียนว่า สวัสดี`);
  assert.ok(!app.$("review-badges").innerHTML.includes("unreadable"));
  assert.equal(label(app), "Part 1 of 3 · below 60% sure", "moved on to the next part");
});

test("if the kept image can't be loaded, 'Type it in…' shows that region cut from the scan", async () => {
  const app = await open(PAGE_WITH_UNREADABLE);
  Object.assign(app.$("review-image"), { naturalWidth: 1000, naturalHeight: 1400 });
  app.eval(`
    var drawn = [];
    const realCreate = document.createElement;
    document.createElement = (tag) => tag !== "canvas" ? realCreate(tag) : {
      getContext: () => ({ drawImage: (...args) => drawn.push(args.slice(1).map(Math.round)) }),
      toDataURL: () => "data:image/png;base64,CROP",
    };
  `);
  await app.$("review-prev-uncertain-btn").fire("click");
  await app.$("review-type-it-btn").fire("click");
  await app.$("review-type-image").fire("error");  // e.g. the image file went missing
  assert.equal(app.$("review-type-image").src, "data:image/png;base64,CROP");
  assert.equal(app.$("review-type-image").classList.contains("hidden"), false);
  // box [0.1, 0.6, 0.5, 0.7] of a 1000x1400 scan, with a 1% margin all round
  assert.equal(JSON.stringify(app.eval("drawn[0]")), JSON.stringify([90, 826, 420, 168, 0, 0, 420, 168]));

  await app.$("review-type-image").fire("error");  // the crop failed too: no broken image
  assert.equal(app.$("review-type-image").classList.contains("hidden"), true);
});

test("Ctrl+Enter in 'Type it in…' replaces the text rather than approving the page", async () => {
  const approvals = [];
  const app = await open(PAGE_WITH_UNREADABLE, {
    "POST /api/review/demo/approve": () => { approvals.push(1); return { done: true, total_saved: 1, category: "x", log: [] }; },
  });
  await app.$("review-prev-uncertain-btn").fire("click");
  await app.$("review-type-it-btn").fire("click");
  app.$("review-type-input").value = "typed text";
  await app.fireDocument("keydown", { key: "n", altKey: true });  // ignored while the dialog is up
  await app.fireDocument("keydown", { key: "Enter", ctrlKey: true });
  await app.settle();
  assert.equal(approvals.length, 0);
  assert.ok(app.$("review-markdown").value.endsWith("\n\ntyped text"));
  assert.equal(app.$("review-type-dialog").open, false);
});

test("'Keep as image' leaves the image line and marks the part checked", async () => {
  const app = await open(PAGE_WITH_UNREADABLE);
  await app.$("review-prev-uncertain-btn").fire("click");
  await app.$("review-type-it-btn").fire("click");
  await app.$("review-type-keep-btn").fire("click");
  assert.equal(app.$("review-type-dialog").open, false);
  assert.equal(app.$("review-markdown").value, PAGE_WITH_UNREADABLE.markdown);
  assert.ok(!app.$("review-markdown-confidence").innerHTML.includes("confidence-unread"));
  assert.equal(label(app), "Part 1 of 3 · below 60% sure");
});

test("Find & replace counts and marks the matches, then replaces them all", async () => {
  const app = await open();
  await app.$("review-find-btn").fire("click");
  assert.equal(app.$("review-find-bar").classList.contains("hidden"), false);

  app.$("review-find-input").value = "line";
  await app.$("review-find-input").fire("input");
  assert.equal(app.$("review-find-count").textContent, "3 found");
  const marks = app.$("review-markdown-highlight").innerHTML.match(/<mark class="find-match">line<\/mark>/g) || [];
  assert.equal(marks.length, 3);

  await app.$("review-find-input").fire("keydown", { key: "Enter" });
  assert.deepEqual(selection(app), [PAGE.markdown.indexOf("line"), PAGE.markdown.indexOf("line") + 4]);

  app.$("review-replace-input").value = "row";
  await app.$("review-replace-all-btn").fire("click");
  assert.equal(app.$("review-markdown").value, PAGE.markdown.split("line").join("row"));
  assert.equal(app.$("review-find-count").textContent, "Replaced 3");

  await app.fireDocument("keydown", { key: "Escape" });
  assert.equal(app.$("review-find-bar").classList.contains("hidden"), true);
  assert.ok(!app.$("review-markdown-highlight").innerHTML.includes("find-match"), "marks go with the bar");
});

test("Ctrl+H opens Find & replace with the selected text", async () => {
  const app = await open();
  const at = PAGE.markdown.indexOf("OCR");
  app.$("review-markdown").setSelectionRange(at, at + 3);
  await app.fireDocument("keydown", { key: "h", ctrlKey: true });
  assert.equal(app.$("review-find-bar").classList.contains("hidden"), false);
  assert.equal(app.$("review-find-input").value, "OCR");
  assert.equal(app.$("review-find-count").textContent, "2 found");
});

test("Find with no match says so and disables its buttons", async () => {
  const app = await open();
  await app.$("review-find-btn").fire("click");
  app.$("review-find-input").value = "absent";
  await app.$("review-find-input").fire("input");
  assert.equal(app.$("review-find-count").textContent, "Not found");
  assert.equal(app.$("review-replace-all-btn").disabled, true);
  assert.equal(app.$("review-find-next-btn").disabled, true);
});

test("edits go through the browser's undoable insertText when it has one", async () => {
  const app = await open();
  app.eval(`
    var execCalls = [];
    document.execCommand = (command, ui, text) => {
      execCalls.push([command, text === undefined ? null : text]);
      if (command !== "insertText") return true;
      const el = reviewMarkdown;
      el.value = el.value.slice(0, el.selectionStart) + text + el.value.slice(el.selectionEnd);
      return true;
    };
  `);
  await app.$("review-find-btn").fire("click");
  app.$("review-find-input").value = "OCR";
  app.$("review-replace-input").value = "scan";
  await app.$("review-replace-all-btn").fire("click");
  // Only the stretch from the first match to the end of the last is rewritten.
  const from = PAGE.markdown.indexOf("OCR"), to = PAGE.markdown.lastIndexOf("OCR") + 3;
  assert.equal(JSON.stringify(app.eval("execCalls")),
    JSON.stringify([["insertText", PAGE.markdown.slice(from, to).split("OCR").join("scan")]]));
  assert.equal(app.$("review-markdown").value, PAGE.markdown.split("OCR").join("scan"));

  await app.$("review-undo-btn").fire("click");
  await app.$("review-redo-btn").fire("click");
  assert.equal(JSON.stringify(app.eval("execCalls.slice(1).map((c) => c[0])")), JSON.stringify(["undo", "redo"]));
  assert.equal(app.$("review-status").textContent, "");
});

test("without that command, edits still apply and Undo points at the shortcut", async () => {
  const app = await open();
  await app.$("review-undo-btn").fire("click");
  assert.equal(app.$("review-status").textContent, "Press Ctrl+Z in the text to undo.");
});

test("a spelling suggestion replaces every copy of the word as one edit", async () => {
  const app = await open({ ...PAGE, typos: [{ word: "shaky", suggestions: ["shaken"] }] });
  app.eval(`showSpellcheckMenu(document.createElement("mark"), reviewTypos[0])`);
  const suggestionBtn = app.$("spellcheck-menu").children[0];
  assert.equal(suggestionBtn.textContent, "shaken");
  await suggestionBtn.fire("click");
  assert.equal(app.$("review-markdown").value, PAGE.markdown.split("shaky").join("shaken"));
});
