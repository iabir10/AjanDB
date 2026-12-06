// Run with: node --test webapp/tests/js
// (tests/test_frontend_js.py runs this as part of the normal pytest suite.)
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const {
  escapeHtml, renderHighlightedMarkdown, renderMarkdownWithImages, renderLabelChips,
  confidenceLevel, spanLevel, confidenceGroups, confidenceCounts, confidenceRanges,
  renderConfidenceLayer, scanRegions, countOccurrences, embeddedImageUrl,
  plural, formatBytes, fileKind, logProgress, cleanSnippet, renderMarkdownBlocks,
  bookMatches, bookStatusCounts, sortBooks,
} = require(path.join(__dirname, "..", "..", "frontend", "render.js"));

test("spanLevel treats unreadable regions as their own worst level", () => {
  assert.equal(spanLevel({ text: "![handwriting](/images/a.jpg)", confidence: null, kind: "handwriting" }), "unread");
  assert.equal(spanLevel({ text: "![low-confidence region](/images/b.jpg)", confidence: null, kind: "uncertain" }), "unread");
  assert.equal(spanLevel({ text: "x", confidence: 30, kind: "text" }), "low");
  assert.equal(spanLevel({ text: "x", confidence: 30 }), "low");  // older pages without kind
  assert.equal(spanLevel({ text: "", confidence: 30 }), "");
  assert.equal(spanLevel(null), "");
});

test("confidenceLevel only flags the genuinely weak scores", () => {
  assert.equal(confidenceLevel(12), "low");
  assert.equal(confidenceLevel(59.9), "low");
  assert.equal(confidenceLevel(60), "mid");
  assert.equal(confidenceLevel(84.9), "mid");
  assert.equal(confidenceLevel(85), "");   // ordinary clean OCR - no carpet of colour
  assert.equal(confidenceLevel(100), "");
  assert.equal(confidenceLevel(null), "");
  assert.equal(confidenceLevel("abc"), "");
});

test("confidenceGroups/Counts bucket a page's spans and skip the confident ones", () => {
  const spans = [
    { text: "shaky line", confidence: 40 }, { text: "so-so line", confidence: 70 },
    { text: "fine line", confidence: 93 }, { text: "", confidence: 10 }, null,
  ];
  assert.deepEqual(confidenceGroups(spans), [
    { snippets: [], className: "confidence-unread" },
    { snippets: ["shaky line"], className: "confidence-low" },
    { snippets: ["so-so line"], className: "confidence-mid" },
    { snippets: [], className: "confidence-check" },
  ]);
  assert.deepEqual(confidenceCounts("shaky line, so-so line, fine line, shaky line", spans),
    { unread: 0, low: 2, mid: 1, check: 0 });
  assert.deepEqual(confidenceCounts("none of those", spans), { unread: 0, low: 0, mid: 0, check: 0 });
  assert.deepEqual(confidenceCounts(undefined, undefined), { unread: 0, low: 0, mid: 0, check: 0 });
});

test("handwriting the vision model read is a part to compare with the scan, or weak if its score is", () => {
  assert.equal(spanLevel({ text: "ขอบพระคุณครับ", confidence: 97, kind: "handwriting-read" }), "check");
  assert.equal(spanLevel({ text: "ขอบพระคุณครับ", confidence: null, kind: "handwriting-read" }), "check");
  assert.equal(spanLevel({ text: "ขอบพระคุณครับ", confidence: 70, kind: "handwriting-read" }), "mid");
  assert.equal(spanLevel({ text: "ขอบพระคุณครับ", confidence: 40, kind: "handwriting-read" }), "low");
  assert.equal(spanLevel({ text: "typed text", confidence: 97, kind: "text" }), "", "ordinary confident text stays unmarked");
  const text = ["Dear teacher", "Thank you"].join("\n\n");
  assert.deepEqual(confidenceCounts(text, [{ text: "Dear teacher", confidence: 95, kind: "handwriting-read" }]),
    { unread: 0, low: 0, mid: 0, check: 1 });
});

test("weak spans render as a translucent tint, with the text still escaped", () => {
  const html = renderHighlightedMarkdown("ok <b>shaky</b> ok", confidenceGroups([{ text: "<b>shaky</b>", confidence: 30 }]));
  assert.equal(html, `ok <mark class="confidence-low">&lt;b&gt;shaky&lt;/b&gt;</mark> ok`);
});

test("confidenceRanges lists weak spans in document order, every occurrence, without nested repeats", () => {
  const text = "aaa WEAK bbb meh ccc WEAK";
  const ranges = confidenceRanges(text, [
    { text: "meh", confidence: 70, box: [0.1, 0.2, 0.3, 0.25] }, { text: "WEAK", confidence: 20 },
    { text: "EA", confidence: 10 },
  ]);
  assert.deepEqual(ranges, [
    { start: 4, end: 8, level: "low", box: null, boxes: [] },
    { start: 13, end: 16, level: "mid", box: [0.1, 0.2, 0.3, 0.25], boxes: [[0.1, 0.2, 0.3, 0.25]] },
    { start: 21, end: 25, level: "low", box: null, boxes: [] },
  ]);
  assert.deepEqual(confidenceRanges("edited away", [{ text: "WEAK", confidence: 20 }]), []);
  assert.equal(confidenceRanges("x", [{ text: "x", confidence: 1, box: [0.1, 0.2] }])[0].box, null);  // malformed
});

test("confidenceRanges keeps a phrase's own outline on each line it runs over", () => {
  // Placed letter by letter on the scan: the end of one line and the start
  // of the next, not one box over both lines' full width.
  const ends = [0.6, 0.30, 0.9, 0.33], starts = [0.1, 0.34, 0.3, 0.37];
  const span = { text: "WEAK", confidence: 20, box: [0.1, 0.30, 0.9, 0.37], boxes: [ends, starts] };
  assert.deepEqual(confidenceRanges("a WEAK", [span])[0].boxes, [ends, starts]);
  const odd = { ...span, boxes: [ends, [0.1, 0.2], "x"] };  // the malformed ones dropped
  assert.deepEqual(confidenceRanges("a WEAK", [odd])[0].boxes, [ends]);
  assert.deepEqual(confidenceRanges("a WEAK", [{ ...span, boxes: [] }])[0].boxes, [[0.1, 0.30, 0.9, 0.37]],
    "no exact place: the one box");
});

test("confidenceRanges keeps the worse level when the same text is listed twice", () => {
  const ranges = confidenceRanges("a meh b", [{ text: "meh", confidence: 70 }, { text: "meh", confidence: 20 }]);
  assert.deepEqual(ranges.map((r) => r.level), ["low"]);
});

test("renderConfidenceLayer tints each range, rings the current one, and escapes the text", () => {
  const text = "<i>x</i> WEAK & meh";
  const ranges = confidenceRanges(text, [{ text: "WEAK", confidence: 20 }, { text: "meh", confidence: 70 }]);
  assert.equal(renderConfidenceLayer(text, ranges),
    `&lt;i&gt;x&lt;/i&gt; <mark class="confidence-low">WEAK</mark> &amp; <mark class="confidence-mid">meh</mark>`);
  assert.equal(renderConfidenceLayer(text, ranges, 1),
    `&lt;i&gt;x&lt;/i&gt; <mark class="confidence-low">WEAK</mark> &amp; <mark class="confidence-mid is-current">meh</mark>`);
  assert.equal(renderConfidenceLayer(null, []), "");
});

test("countOccurrences counts non-overlapping copies; embeddedImageUrl reads a whole image line", () => {
  assert.equal(countOccurrences("aaa", "aa"), 1);
  assert.equal(countOccurrences("line, line", "line"), 2);
  assert.equal(countOccurrences("anything", ""), 0);
  assert.equal(embeddedImageUrl("  ![handwriting](/images/0123456789abcdef01234567.jpg) "),
    "/images/0123456789abcdef01234567.jpg");
  assert.equal(embeddedImageUrl("text ![handwriting](/images/0123456789abcdef01234567.jpg)"), "", "must be the whole line");
  assert.equal(embeddedImageUrl(`![x](/images/x" onerror="alert(1).jpg)`), "", "only the safe shape");
  assert.equal(embeddedImageUrl(null), "");
});

// Every real tag's attribute *names*, parsed the way a browser tokenizes
// them (quoted values consumed whole), so text like `onerror=` that sits
// harmlessly inside a quoted value isn't mistaken for an attribute.
function attributeNames(html) {
  const names = [];
  for (const [, , body] of html.matchAll(/<([a-zA-Z][^\s>/]*)([^>]*)>/g)) {
    for (const [, name] of body.matchAll(/([^\s"'>/=]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?/g)) {
      names.push(name.toLowerCase());
    }
  }
  return names;
}

function hasLiveHandler(html) {
  return attributeNames(html).some((n) => n.startsWith("on")) || /<script/i.test(html);
}

test("hasLiveHandler itself detects a real injected handler", () => {
  assert.ok(hasLiveHandler(`<img alt="" onerror="x">`));
  assert.ok(!hasLiveHandler(`<img alt="&quot; onerror=&quot;x">`));
});

test("escapeHtml escapes quotes as well as angle brackets", () => {
  assert.equal(escapeHtml(`<a href="x" title='y'>&`),
    "&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;");
  assert.equal(escapeHtml(null), "");
  assert.equal(escapeHtml(undefined), "");
  assert.equal(escapeHtml(42), "42");
});

test("renderHighlightedMarkdown escapes text inside and outside highlights", () => {
  const html = renderHighlightedMarkdown(`<b>bad</b> word <img onerror=x>`,
    [{ snippets: ["<b>bad</b>"], className: "typo" }]);
  assert.equal(html,
    `<mark class="typo">&lt;b&gt;bad&lt;/b&gt;</mark> word &lt;img onerror=x&gt;`);
});

test("generated image links still render as images", () => {
  const html = renderMarkdownWithImages("before ![figure 1](/images/0123456789abcdef01234567.jpg) after", []);
  assert.equal(html,
    `before <img class="embedded-page-image" alt="figure 1" src="/images/0123456789abcdef01234567.jpg"> after`);
});

test("legacy base64 image links still render", () => {
  const html = renderMarkdownWithImages("![x](data:image/png;base64,iVBORw0KGgo=)", []);
  assert.match(html, /^<img class="embedded-page-image" alt="x" src="data:image\/png;base64,iVBORw0KGgo=">$/);
});

test("an image path that breaks out of src= is left as escaped text", () => {
  const evil = `![x](/images/a.jpg" onerror="alert\`1\`)`;
  const html = renderMarkdownWithImages(evil, []);
  assert.ok(!html.includes("<img"), html);
  assert.ok(!hasLiveHandler(html), html);
});

test("alt text cannot break out of the alt attribute", () => {
  const html = renderMarkdownWithImages(`![" onerror="alert(1)](/images/abc123.jpg)`, []);
  assert.ok(html.includes(`alt="&quot; onerror=&quot;alert(1)"`), html);
  assert.ok(!hasLiveHandler(html), html);
});

test("label keys cannot break out of data-key or aria-label", () => {
  const html = renderLabelChips({ [`k" onmouseover="alert(1)`]: `<img src=x onerror=alert(2)>` });
  assert.ok(!hasLiveHandler(html), html);
  assert.ok(html.includes(`data-key="k&quot; onmouseover=&quot;alert(1)"`), html);
});

// --- The UI's own wording and the file it's given ---

test("plural says '1 page' and '3 pages', never 'page(s)'", () => {
  assert.equal(plural(1, "page"), "1 page");
  assert.equal(plural(3, "page"), "3 pages");
  assert.equal(plural(0, "book"), "0 books");
  assert.equal(plural("2", "part"), "2 parts");
  assert.equal(plural(2, "match", "matches"), "2 matches");
});

test("formatBytes gives a chosen file's size in B, KB or MB", () => {
  assert.equal(formatBytes(578), "578 B");
  assert.equal(formatBytes(2048), "2 KB");
  assert.equal(formatBytes(8063858), "7.7 MB");
  assert.equal(formatBytes(52 * 1024 * 1024), "52 MB");
  assert.equal(formatBytes(undefined), "0 B");
});

test("fileKind says whether a file has scanned pages to read", () => {
  assert.deepEqual(fileKind("Book.PDF"), { ext: "pdf", label: "PDF", scanned: true, supported: true });
  assert.equal(fileKind("notes.md").scanned, false);
  assert.equal(fileKind("talk.docx").label, "Word");
  assert.equal(fileKind("ภาษาไทย.txt").ext, "txt");
  assert.deepEqual(fileKind("photo.jpeg"), { ext: "jpeg", label: "JPEG", scanned: false, supported: false });
  assert.equal(fileKind("README").supported, false);
});

test("logProgress reads the furthest 'page N/M' a job has logged", () => {
  assert.equal(logProgress([]), null);
  assert.equal(logProgress(["Starting: book.pdf (engine=classical)"]), null);
  assert.deepEqual(logProgress(["Starting", "Converting page 1/52...", "Converting page 2/52..."]), { page: 2, total: 52 });
  assert.deepEqual(logProgress(["Converting page 1/3...", "Page 1/3 ready for review"]), { page: 1, total: 3 });
  assert.equal(logProgress(["Page 3: high confidence, 0 unsure word(s)"]), null);  // QnA's lines carry no total
});

test("cleanSnippet takes the markdown symbols out, and leaves the highlights", () => {
  assert.equal(cleanSnippet("# Raising Children with <mark>Patience</mark> ## Chapter 1 - Listening first A child…"),
    "Raising Children with <mark>Patience</mark> · Chapter 1 - Listening first A child…");
  assert.equal(cleanSnippet("…see ![handwriting](/images/0a1b.jpg) and **bold** text"), "…see [image] and bold text");
  assert.equal(cleanSnippet("8edc.jpg) then <mark>word</mark>"), "8edc.jpg) then <mark>word</mark>");
  assert.equal(cleanSnippet("it&#39;s #1 and C# too"), "it&#39;s #1 and C# too", "only heading markers go");
});

test("renderMarkdownBlocks formats headings, paragraphs and lists, keeping a paragraph's lines", () => {
  const html = renderMarkdownBlocks("# Title\n\nLine one\nline two\n\n- a\n- **b**\n\n3. third\n4. fourth\n\n> quoted\n\n---");
  assert.equal(html, [
    "<h2>Title</h2>",
    "<p>Line one<br>line two</p>",
    "<ul><li>a</li><li><strong>b</strong></li></ul>",
    '<ol start="3"><li>third</li><li>fourth</li></ol>',
    "<blockquote>quoted</blockquote>",
    "<hr>",
  ].join("\n"));
  assert.equal(renderMarkdownBlocks("*so* `x`"), "<p><em>so</em> <code>x</code></p>");
  assert.equal(renderMarkdownBlocks(""), "");
});

test("renderMarkdownBlocks escapes everything, and only shows the app's own page images", () => {
  assert.equal(renderMarkdownBlocks('<img src=x onerror="alert(1)">'),
    "<p>&lt;img src=x onerror=&quot;alert(1)&quot;&gt;</p>");
  assert.equal(renderMarkdownBlocks("![region](/images/0123456789abcdef.jpg)"),
    '<p><img class="embedded-page-image" alt="region" src="/images/0123456789abcdef.jpg"></p>');
  assert.equal(renderMarkdownBlocks("![x](https://evil.example/a.jpg)"), "<p>![x](https://evil.example/a.jpg)</p>");
  assert.equal(renderMarkdownBlocks('![x"onload="y](/images/a.jpg)'),
    '<p><img class="embedded-page-image" alt="x&quot;onload=&quot;y" src="/images/a.jpg"></p>', "quotes stay escaped");
});

// --- The library's filter and sort ---

const BOOKS = [
  { id: 1, source_filename: "คำสอน.txt", category: "Dharma Talks", labels: {}, needs_review_count: 0,
    pages_stored: 1, total_pages: 1, ready_for_publish: 1, resumable: false, last_uploaded_at: "2026-11-01" },
  { id: 2, source_filename: "Raising Children.md", category: "Parenting", labels: { author: "Ajahn Somchai" },
    needs_review_count: 0, pages_stored: 1, total_pages: 1, ready_for_publish: 0, resumable: false, last_uploaded_at: "2026-11-20" },
  { id: 3, source_filename: "Book 10.pdf", category: "Dharma Talks", labels: {}, needs_review_count: 4,
    pages_stored: 4, total_pages: 52, ready_for_publish: 0, resumable: true, last_uploaded_at: "2026-11-10" },
  { id: 4, source_filename: "Book 9.pdf", category: "Community", labels: {}, needs_review_count: 1,
    pages_stored: 3, total_pages: 3, ready_for_publish: 0, resumable: false, last_uploaded_at: "2026-11-10" },
];

test("bookMatches finds books by every word of the name, category or labels, and by status", () => {
  const names = (filter) => BOOKS.filter((b) => bookMatches(b, filter)).map((b) => b.id);
  assert.deepEqual(names({}), [1, 2, 3, 4]);
  assert.deepEqual(names({ text: "dharma" }), [1, 3]);
  assert.deepEqual(names({ text: "somchai" }), [2], "label values count");
  assert.deepEqual(names({ text: "  dharma   book " }), [3], "every word must match");
  assert.deepEqual(names({ text: "คำสอน" }), [1]);
  assert.deepEqual(names({ status: "review" }), [3, 4]);
  assert.deepEqual(names({ status: "incomplete" }), [3]);
  assert.deepEqual(names({ status: "ready" }), [1]);
  assert.deepEqual(names({ status: "review", text: "community" }), [4]);
});

test("bookStatusCounts counts each status chip", () => {
  assert.deepEqual(bookStatusCounts(BOOKS), { all: 4, review: 2, incomplete: 1, ready: 1 });
  assert.deepEqual(bookStatusCounts([]), { all: 0, review: 0, incomplete: 0, ready: 0 });
});

test("sortBooks: newest first, by name (numbers in order), or most to review first", () => {
  assert.deepEqual(sortBooks(BOOKS, "newest").map((b) => b.id), [2, 4, 3, 1], "a tie goes to the later upload");
  // Thai collation first (Thai titles before Latin ones, as a Thai index
  // would list them), and "9" before "10".
  assert.deepEqual(sortBooks(BOOKS, "name").map((b) => b.source_filename),
    ["คำสอน.txt", "Book 9.pdf", "Book 10.pdf", "Raising Children.md"]);
  assert.deepEqual(sortBooks(BOOKS, "review").map((b) => b.id), [3, 4, 2, 1]);
  assert.equal(sortBooks(BOOKS, "name")[1], BOOKS[3], "the same objects, in a new array");
  assert.deepEqual(BOOKS.map((b) => b.id), [1, 2, 3, 4], "the input isn't reordered");
});

test("scanRegions draws one outline per place, in the colour of its worst part", () => {
  const block = [0.1, 0.2, 0.9, 0.4];  // a handwritten block: its doubtful words all carry its box
  const parts = [
    { start: 0, end: 5, level: "unread", box: block },
    { start: 9, end: 14, level: "low", box: block },
    { start: 20, end: 25, level: "mid", box: [0.1, 0.5, 0.9, 0.6] },
    { start: 30, end: 35, level: "low", box: block.map((v) => v + 0.00001) },  // the same place, rounding aside
    { start: 40, end: 45, level: "low", box: null },  // no place on the page: no outline
  ];
  assert.deepEqual(scanRegions(parts), [
    { box: block, boxes: [block], level: "unread", indexes: [0, 1, 3] },
    { box: [0.1, 0.5, 0.9, 0.6], boxes: [[0.1, 0.5, 0.9, 0.6]], level: "mid", indexes: [2] },
  ]);
  assert.equal(scanRegions([{ level: "mid", box: block }, { level: "low", box: block }])[0].level, "low",
    "a worse part later in the block still sets the colour");
  assert.deepEqual(scanRegions([]), []);
  assert.deepEqual(scanRegions(null), []);
});

test("scanRegions keeps each line's outline of a phrase that runs on to the next line", () => {
  const ends = [0.6, 0.30, 0.9, 0.33], starts = [0.1, 0.34, 0.3, 0.37];
  const union = [0.1, 0.30, 0.9, 0.37];
  const regions = scanRegions([
    { start: 0, end: 5, level: "low", box: union, boxes: [ends, starts] },
    { start: 9, end: 14, level: "mid", box: union, boxes: [ends] },  // same union, another place
  ]);
  assert.deepEqual(regions.map((r) => [r.boxes, r.indexes]), [[[ends, starts], [0]], [[ends], [1]]]);
});
