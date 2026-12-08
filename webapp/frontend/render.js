// Pure helpers shared by app.js - text -> HTML rendering, plus the API key
// format check. Kept in their own file, with no DOM access, so they can be
// unit-tested under Node (see tests/js/render.test.js) - every string that
// reaches innerHTML anywhere in the app should come out of one of the
// renderers here, or be a constant.
//
// Loaded by index.html as a classic script before app.js, so the function
// declarations below are plain globals there; the module.exports block at
// the bottom only runs under Node.

// Escapes text for use both as element content and inside a double- or
// single-quoted attribute value. (The previous DOM-based version - set
// textContent, read innerHTML - left quotes alone, which is only safe for
// element content: a label key containing `"` could end a data-key="..."
// attribute and start an event-handler one.)
function escapeHtml(s) {
  if (s === null || s === undefined) return "";
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// Renders `text` as HTML with every occurrence of any snippet in `groups`
// wrapped in <mark> - shared between the read-only chunk-card preview
// and the review-mode editable-textarea overlay in app.js. `groups` is
// an array of {snippets, className} so more than one kind of highlight (a
// Thai spelling flag, a "currently being read aloud" segment) can render
// at once with different colours. Longest snippets are matched first so
// one snippet that happens to contain a shorter one doesn't get split into
// a smaller, misleading highlight. (Confidence/multi-signal flags used to
// be a group here too - dropped because highlighting large or near-whole-
// page spans wasn't a useful "look here" signal; the confidence % and
// "Needs review" badge above the editor still surface that a page needs
// scrutiny, without carpeting the text in colour.)
function renderHighlightedMarkdown(text, groups) {
  text = text === null || text === undefined ? "" : String(text);
  const classByText = new Map();
  (groups || []).forEach((g) => {
    (g.snippets || []).filter(Boolean).forEach((s) => {
      if (!classByText.has(s)) classByText.set(String(s), g.className || "");
    });
  });
  if (!classByText.size) return escapeHtml(text);

  const escapedForRegex = Array.from(classByText.keys())
    .sort((a, b) => b.length - a.length)
    .map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(escapedForRegex.join("|"), "g");
  let html = "";
  let lastIndex = 0;
  let match;
  while ((match = re.exec(text)) !== null) {
    html += escapeHtml(text.slice(lastIndex, match.index));
    const cls = classByText.get(match[0]) || "";
    html += `<mark${cls ? ` class="${escapeHtml(cls)}"` : ""}>${escapeHtml(match[0])}</mark>`;
    lastIndex = match.index + match[0].length;
  }
  html += escapeHtml(text.slice(lastIndex));
  return html;
}

// Same as renderHighlightedMarkdown, but also renders embedded
// ![alt](/images/<hash>.jpg) links (see convert.py's _save_image_as_jpg) as
// an actual <img> instead of raw markdown text - only safe for read-only
// display, since it changes the rendered layout and would break the
// review-mode overlay's need to mirror the textarea's text exactly (see
// updateReviewHighlight). Also matches the old inline base64 data URI
// format, in case the database still has rows saved before that changed.
//
// The path is matched against the exact shape convert.py generates (a hex
// digest + .jpg), not just an /images/ prefix: stored markdown can come from
// any uploaded document, and a looser pattern let `/images/x" onerror="...`
// through as a live attribute. Anything else stays as escaped text.
const EMBEDDED_IMAGE_LINK_RE =
  /!\[([^\]]*)\]\((\/images\/[A-Za-z0-9_-]{1,128}\.(?:jpg|jpeg|png)|data:image\/(?:png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=]+)\)/g;

// Alt texts convert.py gives a region it couldn't read and kept as a picture
// (see _IMAGE_ALT_TEXT there) - shown as a marked line-sized crop, not a photo.
const UNREAD_REGION_ALTS = new Set(["handwriting", "low-confidence region"]);

function renderMarkdownWithImages(text, groups) {
  text = text === null || text === undefined ? "" : String(text);
  const re = new RegExp(EMBEDDED_IMAGE_LINK_RE);
  let html = "";
  let lastIndex = 0;
  let match;
  while ((match = re.exec(text)) !== null) {
    html += renderHighlightedMarkdown(text.slice(lastIndex, match.index), groups);
    const cls = UNREAD_REGION_ALTS.has(match[1]) ? "embedded-page-image embedded-region-image" : "embedded-page-image";
    html += `<img class="${cls}" alt="${escapeHtml(match[1])}" src="${escapeHtml(match[2])}"` +
      (cls.includes("region") ? ` title="Couldn't be read - kept as a picture of the scan"` : "") + ">";
    lastIndex = match.index + match[0].length;
  }
  html += renderHighlightedMarkdown(text.slice(lastIndex), groups);
  return html;
}

// A book's {key: value} labels as removable chips. Keys and values are
// free text a user typed (custom label names included), so both are escaped
// for attribute context as well as element content.
function renderLabelChips(labels) {
  return Object.entries(labels || {}).map(([key, value]) =>
    `<span class="label-chip">${escapeHtml(key)}: ${escapeHtml(value)} ` +
    `<button class="label-remove-btn" type="button" data-key="${escapeHtml(key)}" ` +
    `aria-label="Remove ${escapeHtml(key)} label">&times;</button></span>`
  ).join("");
}

// What's wrong with a value typed into the API Keys panel, or "" if it
// looks usable. `kind`: "anthropic" | "openai" | "xai" | "azure-key" | "azure-region".
// Mirrors main.py's _check_client_key / tts.normalize_region, which enforce
// the same rules server-side - this just says so the moment it's pasted,
// instead of after a job fails with the provider's bare "401". A format
// check only: a well-formed key can still be revoked or lack billing.
function apiKeyProblem(kind, value) {
  const v = (value || "").trim();
  if (!v) return "";
  if (kind === "azure-region") {
    return /^[a-z0-9]{2,40}$/.test(v.toLowerCase().replace(/ /g, ""))
      ? "" : "Use the region id from your Speech resource, e.g. eastus or southeastasia.";
  }
  if (/[\s\x00-\x1f]/.test(v)) {
    return "This contains spaces or line breaks - other text was probably pasted with the key. " +
      "Clear the field and paste just the key.";
  }
  if (kind === "anthropic") {
    if (v.startsWith("sk-ant-")) return "";
    if (v.startsWith("sk-")) return "This looks like an OpenAI key - paste it into the OpenAI field.";
    return "Anthropic keys start with sk-ant- - this doesn't look like one.";
  }
  if (kind === "openai") {
    if (v.startsWith("sk-ant-")) return "This looks like an Anthropic key - paste it into the Anthropic field.";
    if (v.startsWith("sk-")) return "";
    return "OpenAI keys start with sk- - this doesn't look like one.";
  }
  if (kind === "xai") {
    // xAI's docs give no key format, so only another provider's key is caught.
    if (v.startsWith("sk-ant-")) return "This looks like an Anthropic key - paste it into the Anthropic field.";
    if (v.startsWith("sk-")) return "This looks like an OpenAI key - paste it into the OpenAI field.";
    return "";
  }
  return "";
}

// --- Per-part confidence ---
// A converted page carries `confidence_spans`: every OCR'd/transcribed span
// with the engine's own 0-100 score for it (see convert.items_to_chunks).
// Only the genuinely weak spans get a colour - clean OCR normally scores in
// the high 80s/90s, and tinting all of it would just carpet the page (which
// is why the earlier all-or-nothing flag highlighting was dropped).
const CONFIDENCE_LOW_BELOW = 60;   // red: probably wrong somewhere, read against the scan
const CONFIDENCE_MID_BELOW = 85;   // amber: worth a glance

function confidenceLevel(confidence) {
  if (confidence === null || confidence === undefined || Number.isNaN(Number(confidence))) return "";
  const c = Number(confidence);
  if (c < CONFIDENCE_LOW_BELOW) return "low";
  if (c < CONFIDENCE_MID_BELOW) return "mid";
  return "";
}

// A region the engine couldn't read at all (kept as an image for a human to
// transcribe) is its own level, "unread" - the most review-worthy kind.
// Handwriting the vision model did read (kind "handwriting-read", see
// convert._merge_transcribed_handwriting) is the least: a weak score still
// shows as low/mid, and otherwise it's "check" - compare it with the scan.
// Worst first.
const UNREADABLE_KINDS = new Set(["uncertain", "handwriting"]);
const CONFIDENCE_LEVELS = ["unread", "low", "mid", "check"];

function spanLevel(span) {
  if (!span || !span.text) return "";
  if (UNREADABLE_KINDS.has(span.kind)) return "unread";
  if (span.kind === "handwriting-read") return confidenceLevel(span.confidence) || "check";
  return confidenceLevel(span.confidence);
}

// Highlight groups (for renderHighlightedMarkdown) from a page's spans, one
// per level, worst first so a span listed twice can't be downgraded.
function confidenceGroups(spans) {
  const byLevel = { unread: [], low: [], mid: [], check: [] };
  for (const span of spans || []) {
    const level = spanLevel(span);
    if (level) byLevel[level].push(String(span.text));
  }
  return CONFIDENCE_LEVELS.map((level) => ({ snippets: byLevel[level], className: `confidence-${level}` }));
}

// {unread, low, mid, check} counts of the weak parts actually present in `text`,
// for the badges above the editor - counted by occurrence, the same way the
// "next uncertain part" button steps through them, so the two always agree.
function confidenceCounts(text, spans) {
  const counts = { unread: 0, low: 0, mid: 0, check: 0 };
  for (const range of confidenceRanges(text || "", spans)) counts[range.level] += 1;
  return counts;
}

// Where each weak span sits in `text` as [{start, end, level, box, boxes}],
// in document order - the "next uncertain part" button walks this list and
// the scan overlay outlines `boxes` (page fractions) for each: one box per
// line a doubtful phrase runs over when it was placed letter by letter
// (see pipeline/word_boxes.py), else just `box`, or none. A span that was
// edited away no longer matches and so drops out, same as the highlights.
function confidenceRanges(text, spans) {
  const ranges = [];
  for (const span of spans || []) {
    const level = spanLevel(span);
    if (!level) continue;
    const needle = String(span.text);
    const box = Array.isArray(span.box) && span.box.length === 4 ? span.box.map(Number) : null;
    const exact = Array.isArray(span.boxes)
      ? span.boxes.filter((b) => Array.isArray(b) && b.length === 4).map((b) => b.map(Number))
      : [];
    const boxes = exact.length ? exact : box ? [box] : [];
    let from = 0;
    for (;;) {
      const at = text.indexOf(needle, from);
      if (at === -1) break;
      ranges.push({ start: at, end: at + needle.length, level, box, boxes });
      from = at + needle.length;
    }
  }
  // Reading order; for the same stretch listed at two levels, the worse one.
  ranges.sort((a, b) => a.start - b.start || b.end - a.end ||
    CONFIDENCE_LEVELS.indexOf(a.level) - CONFIDENCE_LEVELS.indexOf(b.level));
  return ranges.filter((r, i) => i === 0 || r.start >= ranges[i - 1].end);  // drop nested repeats
}

// The review editor's tint layer: `text` with each of `ranges` (from
// confidenceRanges) in a <mark> of its level, and the one at `currentIndex`
// - the part the cursor is in - also marked "is-current". Drawn from the same
// list the navigator steps through, so what's tinted is exactly what's counted.
function renderConfidenceLayer(text, ranges, currentIndex = -1) {
  text = text === null || text === undefined ? "" : String(text);
  let html = "";
  let last = 0;
  (ranges || []).forEach((range, index) => {
    html += escapeHtml(text.slice(last, range.start));
    const cls = `confidence-${range.level}${index === currentIndex ? " is-current" : ""}`;
    html += `<mark class="${cls}">${escapeHtml(text.slice(range.start, range.end))}</mark>`;
    last = range.end;
  });
  return html + escapeHtml(text.slice(last));
}

// The outlines to draw on the scan for `parts` (from confidenceRanges): one
// per place, not one per part. The vision model's doubtful words each carry
// their whole block's box, and a see-through fill per word stacked up until
// a handwritten block was solid red - a tester couldn't read the slip
// underneath. Each region keeps the indexes (into `parts`) of the parts it
// covers, in reading order, and takes the colour of the worst of them. Its
// `boxes` are the outlines it's drawn as: one per line a phrase placed letter
// by letter runs over, else the one `box`.
function scanRegions(parts) {
  const regions = new Map();
  (parts || []).forEach((part, index) => {
    const boxes = Array.isArray(part.boxes) && part.boxes.length ? part.boxes
      : Array.isArray(part.box) && part.box.length === 4 ? [part.box] : [];
    if (!boxes.length) return;
    const key = boxes.map((box) => box.map((v) => Number(v).toFixed(4)).join(",")).join(";");
    const region = regions.get(key);
    if (!region) {
      regions.set(key, { box: part.box, boxes, level: part.level, indexes: [index] });
      return;
    }
    region.indexes.push(index);
    if (CONFIDENCE_LEVELS.indexOf(part.level) < CONFIDENCE_LEVELS.indexOf(region.level)) region.level = part.level;
  });
  return [...regions.values()];
}

// How many times `needle` occurs in `text` (non-overlapping), for Find &
// replace's count. Empty needle -> 0.
function countOccurrences(text, needle) {
  if (!needle) return 0;
  let count = 0;
  let from = 0;
  for (;;) {
    const at = String(text).indexOf(needle, from);
    if (at === -1) return count;
    count += 1;
    from = at + needle.length;
  }
}

// The image a line like "![handwriting](/images/<hash>.jpg)" shows, if the
// whole line is exactly one embedded-image link of the safe kind
// renderMarkdownWithImages renders - so "Type it in…" can show the
// unreadable region itself. Anything else -> "".
function embeddedImageUrl(line) {
  const re = new RegExp(`^${EMBEDDED_IMAGE_LINK_RE.source}$`);
  const match = re.exec(String(line || "").trim());
  return match ? match[2] : "";
}

// --- The UI's own wording ---

// "1 page" / "3 pages" - every count the UI shows goes through this rather
// than "page(s)".
function plural(count, one, many = `${one}s`) {
  const n = Number(count) || 0;
  return `${n} ${n === 1 ? one : many}`;
}

// "820 KB" / "2.4 MB" - a chosen file's size.
function formatBytes(bytes) {
  const n = Math.max(0, Number(bytes) || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  const mb = n / (1024 * 1024);
  return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
}

// What the Data Store form needs to know about a file from its name: a short
// label for its badge, and whether its pages are scanned images to be read
// (PDF) or text to store as it is. Same extensions as convert.py accepts.
const FILE_KINDS = {
  pdf: { label: "PDF", scanned: true },
  docx: { label: "Word", scanned: false },
  txt: { label: "Text", scanned: false },
  md: { label: "Markdown", scanned: false },
};

function fileKind(name) {
  const match = /\.([A-Za-z0-9]+)$/.exec(String(name || ""));
  const ext = match ? match[1].toLowerCase() : "";
  if (FILE_KINDS[ext]) return { ext, ...FILE_KINDS[ext], supported: true };
  return { ext, label: ext ? ext.toUpperCase() : "File", scanned: false, supported: false };
}

// The furthest "page N of M" a background job's log has reached
// ("Converting page 2/3...", "Page 2/3 ready for review"), as {page, total},
// or null before the first one - drives the progress bar instead of the raw log.
function logProgress(lines) {
  for (let i = (lines || []).length - 1; i >= 0; i -= 1) {
    const match = /\bpage (\d+)\/(\d+)\b/i.exec(String(lines[i]));
    if (match) return { page: Number(match[1]), total: Number(match[2]) };
  }
  return null;
}

// A search snippet - escaped HTML from db.search, its only markup the <mark>
// tags - without the markdown symbols the stored text carries: "# Title ##
// Chapter 1" reads "Title · Chapter 1", and an embedded image is "[image]".
function cleanSnippet(html) {
  return String(html || "")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "[image]")
    .replace(/\]\(\/images\/[^)\s]*\)/g, "]")   // the tail of one the excerpt cut into
    .replace(/^(\s*…?\s*)#{1,6}\s+/, "$1")
    .replace(/(\s)#{1,6}\s+/g, "$1· ")
    .replace(/\*\*|__/g, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

// Inline markdown in one line of already-escaped text: **bold**, *italic*,
// `code`, and embedded page images of the same safe shape
// renderMarkdownWithImages accepts. Only tags added here reach the page.
function renderInlineMarkdown(escaped) {
  return escaped
    .replace(/!\[([^\]]*)\]\((\/images\/[A-Za-z0-9_-]{1,128}\.(?:jpg|jpeg|png))\)/g,
      (_, alt, src) => `<img class="embedded-page-image" alt="${alt}" src="${src}">`)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*(\S(?:[^*]*?\S)?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*(\S(?:[^*]*?\S)?)\*(?!\*)/g, "$1<em>$2</em>");
}

// Markdown -> formatted HTML for reading (Data Generation's result):
// headings, paragraphs, lists, quotes and rules. Everything is escaped
// first. A paragraph keeps its line breaks - copy-paste output is the
// stored text verbatim, so it isn't reflowed.
function renderMarkdownBlocks(markdown) {
  const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let paragraph = [];
  let list = null;  // {tag, start, items}
  const inline = (s) => renderInlineMarkdown(escapeHtml(s));
  const flushParagraph = () => {
    if (paragraph.length) out.push(`<p>${paragraph.map(inline).join("<br>")}</p>`);
    paragraph = [];
  };
  const flushList = () => {
    if (!list) return;
    const start = list.tag === "ol" && list.start !== 1 ? ` start="${list.start}"` : "";
    out.push(`<${list.tag}${start}>${list.items.map((item) => `<li>${inline(item)}</li>`).join("")}</${list.tag}>`);
    list = null;
  };
  const flush = () => { flushParagraph(); flushList(); };
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, "");
    let m;
    if (!line.trim()) { flush(); continue; }
    if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) {
      flush();
      const level = Math.min(m[1].length + 1, 6);  // "#" -> h2: the page has its own h1
      out.push(`<h${level}>${inline(m[2])}</h${level}>`);
    } else if ((m = /^\s*[-*+]\s+(.*)$/.exec(line))) {
      flushParagraph();
      if (!list || list.tag !== "ul") { flushList(); list = { tag: "ul", start: 1, items: [] }; }
      list.items.push(m[1]);
    } else if ((m = /^\s*(\d+)[.)]\s+(.*)$/.exec(line))) {
      flushParagraph();
      if (!list || list.tag !== "ol") { flushList(); list = { tag: "ol", start: Number(m[1]), items: [] }; }
      list.items.push(m[2]);
    } else if ((m = /^>\s?(.*)$/.exec(line))) {
      flush();
      out.push(`<blockquote>${inline(m[1])}</blockquote>`);
    } else if (/^(-{3,}|\*{3,}|_{3,})$/.test(line.trim())) {
      flush();
      out.push("<hr>");
    } else {
      flushList();
      paragraph.push(line.trim());
    }
  }
  flush();
  return out.join("\n");
}

// --- Library filter and sort (Data Search) ---
// `status`: "all" | "review" (pages flagged) | "incomplete" (pages not yet
// converted) | "ready" (marked ready for publish).
const BOOK_STATUS_TESTS = {
  all: () => true,
  review: (book) => (book.needs_review_count || 0) > 0,
  incomplete: (book) => Boolean(book.resumable) || (book.pages_stored || 0) < (book.total_pages || 0),
  ready: (book) => Boolean(book.ready_for_publish),
};

// Every word typed must appear in the book's name, category or labels.
function bookMatches(book, { text = "", status = "all" } = {}) {
  if (!(BOOK_STATUS_TESTS[status] || BOOK_STATUS_TESTS.all)(book)) return false;
  const words = String(text).trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const haystack = [book.source_filename, book.category, ...Object.entries(book.labels || {}).flat()]
    .filter(Boolean).join("\n").toLowerCase();
  return words.every((word) => haystack.includes(word));
}

function bookStatusCounts(books) {
  const counts = {};
  for (const [status, test] of Object.entries(BOOK_STATUS_TESTS)) counts[status] = (books || []).filter(test).length;
  return counts;
}

// `order`: "newest" (default) | "name" | "review" (most flagged pages first).
function sortBooks(books, order) {
  const newest = (a, b) => String(b.last_uploaded_at || "").localeCompare(String(a.last_uploaded_at || "")) ||
    (Number(b.id) || 0) - (Number(a.id) || 0);
  const byName = (a, b) => String(a.source_filename || "").localeCompare(String(b.source_filename || ""),
    ["th", "en"], { numeric: true, sensitivity: "base" });
  const list = [...(books || [])];
  if (order === "name") list.sort(byName);
  else if (order === "review") list.sort((a, b) => (b.needs_review_count || 0) - (a.needs_review_count || 0) || newest(a, b));
  else list.sort(newest);
  return list;
}

// --- Second review: a finished book sent to someone else to double-check
// (see backend/second_review.py). The app sends no email itself: the sender
// gets a ready-written one for their own email app, and the link. ---

// The address the second reviewer opens: this site, with the request's token.
function secondReviewLink(origin, token) {
  return `${String(origin || "").replace(/\/+$/, "")}/?second-review=${encodeURIComponent(token)}`;
}

// The token a second-review link carries in its query string (location.search), or "".
function secondReviewTokenFrom(search) {
  const match = /[?&]second-review=([^&#]+)/.exec(String(search || ""));
  if (!match) return "";
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return "";
  }
}

// The email address in what someone typed as their name or email
// ("Malee <malee@example.com>", "malee@example.com"), or "" if there's none.
function emailIn(text) {
  const match = /[^\s<>()[\],;:"'@]+@[^\s<>()[\],;:"'@]+\.[^\s<>()[\],;:"'@]+/.exec(String(text || ""));
  return match ? match[0].replace(/\.+$/, "") : "";
}

// A mailto: link that opens an email to `to`, already written.
function mailtoLink(to, subject, lines) {
  const address = String(to || "").split("@").map(encodeURIComponent).join("@");
  return `mailto:${address}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(lines.join("\r\n"))}`;
}

// A note as it goes into one of those emails: some email apps cut a mailto:
// link off at about 2,000 characters, and each Thai letter takes nine there,
// so a long note is shortened - the whole of it is in AjanDB.
const MAILTO_NOTE_MAX = 150;
function noteForEmail(note) {
  const text = String(note || "").trim();
  return text.length > MAILTO_NOTE_MAX ? `${text.slice(0, MAILTO_NOTE_MAX)}… (the whole note is in AjanDB)` : text;
}

// The email asking someone for a second review. The site password never goes
// in it - that's shared separately.
function secondReviewEmail({ to, book, link, note = "", from = "" }) {
  return mailtoLink(to, `Second review: ${book}`, [
    "Hello,",
    "",
    `Could you give "${book}" a second review in AjanDB? Check each page against its scan, ` +
      "fix anything small, and leave a comment where something needs to be fixed by me.",
    ...(note ? ["", noteForEmail(note)] : []),
    "",
    `Open it here: ${link}`,
    "(If AjanDB asks for a password, use the one you were given for it.)",
    "",
    "Thank you",
    ...(from ? [from] : []),
  ]);
}

// The email telling the first reviewer how the second review went.
function secondReviewDecisionEmail({ to, book, approved, by, note = "", comments = 0, link }) {
  return mailtoLink(to,
    approved ? `Second review approved: ${book}` : `Second review: changes needed in ${book}`, [
      "Hello,",
      "",
      approved
        ? `I've checked "${book}" and approved it - it can be marked ready for publish now.`
        : `I've checked "${book}" and sent it back to you` +
          (comments ? ` with ${plural(comments, "comment")}. The pages to fix are marked "needs review" in the library.` : "."),
      ...(note ? ["", noteForEmail(note)] : []),
      "",
      `AjanDB: ${link}`,
      "",
      "Thank you",
      ...(by ? [by] : []),
    ]);
}

// Whether a book's second review still holds it up: with the second
// reviewer, or sent back to be fixed.
function secondReviewOpen(review) {
  return Boolean(review) && (review.status === "waiting" || review.status === "sent_back");
}

// The badge a book card shows for its second review, or "".
function secondReviewBadgeHtml(review) {
  if (!review) return "";
  if (review.status === "waiting") {
    return `<span class="badge badge-info" title="Sent to ${escapeHtml(review.reviewer_name || review.reviewer_email)} - ` +
      `publishing waits for their approval">Second review: waiting</span>`;
  }
  if (review.status === "sent_back") {
    return `<span class="badge badge-warn" title="${escapeHtml(review.decided_by || review.reviewer_email)} ` +
      `sent it back - fix the commented pages and send it again">Second review: sent back</span>`;
  }
  if (review.status === "approved") {
    return `<span class="badge badge-success" title="Approved by ${escapeHtml(review.decided_by || review.reviewer_email)}">` +
      `✓ Second review</span>`;
  }
  return "";
}

// Why a book's second review blocks publishing it, or "".
function secondReviewBlocker(review) {
  if (review && review.status === "waiting") {
    return `Waiting for the second review by ${review.reviewer_name || review.reviewer_email}.`;
  }
  if (review && review.status === "sent_back") {
    return "The second reviewer sent it back - fix the commented pages and send it again.";
  }
  return "";
}

// --- Who did what (user accounts - see backend/accounts.py). Work from
// before accounts has no names, and shows none. ---

// "Reviewed by Malee", "Reviewed by Malee, Somchai and 2 others" - who
// reviewed a book's pages, most pages first - or "".
function reviewersText(names) {
  const list = (names || []).filter(Boolean);
  if (!list.length) return "";
  const rest = list.length - 2;
  return `Reviewed by ${list.slice(0, 2).join(", ")}${rest > 0 ? ` and ${plural(rest, "other")}` : ""}`;
}

// What a page says about who: who approved it in a review (or, if it went
// in without one, who added it), and who last corrected it since.
// `formatDate` turns a stored date into how the page shows dates.
function pageWho(chunk, formatDate = (iso) => iso) {
  const when = (iso) => (iso ? ` · ${formatDate(iso)}` : "");
  const parts = [];
  if (chunk.reviewed_by_name) parts.push(`Reviewed by ${chunk.reviewed_by_name}${when(chunk.reviewed_at)}`);
  else if (chunk.added_by_name) parts.push(`Added by ${chunk.added_by_name}`);
  if (chunk.edited_by_name) parts.push(`Corrected by ${chunk.edited_by_name}${when(chunk.edited_at)}`);
  return parts;
}

// An account's role as the app says it: "Editor · admin", "Viewer".
function roleText(user) {
  if (!user) return "";
  const role = user.role === "viewer" ? "Viewer" : "Editor";
  return user.is_admin ? `${role} · admin` : role;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    escapeHtml, renderHighlightedMarkdown, renderMarkdownWithImages,
    renderLabelChips, EMBEDDED_IMAGE_LINK_RE, apiKeyProblem,
    CONFIDENCE_LOW_BELOW, CONFIDENCE_MID_BELOW, CONFIDENCE_LEVELS,
    confidenceLevel, spanLevel, confidenceGroups, confidenceCounts, confidenceRanges,
    renderConfidenceLayer, scanRegions, countOccurrences, embeddedImageUrl,
    plural, formatBytes, fileKind, logProgress, cleanSnippet, renderInlineMarkdown, renderMarkdownBlocks,
    bookMatches, bookStatusCounts, sortBooks,
    secondReviewLink, secondReviewTokenFrom, emailIn, mailtoLink, noteForEmail, secondReviewEmail, secondReviewDecisionEmail,
    secondReviewOpen, secondReviewBadgeHtml, secondReviewBlocker,
    reviewersText, pageWho, roleText,
  };
}
