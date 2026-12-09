// --- API keys: browser-local only, never sent anywhere but this page's own backend ---
const LS_ANTHROPIC_KEY = "ajandb_anthropic_key";
const LS_OPENAI_KEY = "ajandb_openai_key";
const LS_XAI_KEY = "ajandb_xai_key";
const LS_AZURE_SPEECH_KEY = "ajandb_azure_speech_key";
const LS_AZURE_SPEECH_REGION = "ajandb_azure_speech_region";
const anthropicKeyInput = document.getElementById("anthropic-key-input");
const openaiKeyInput = document.getElementById("openai-key-input");
const xaiKeyInput = document.getElementById("xai-key-input");
const azureSpeechKeyInput = document.getElementById("azure-speech-key-input");
const azureSpeechRegionInput = document.getElementById("azure-speech-region-input");
const keyStatus = document.getElementById("key-status");

function safeLocalStorage() {
  try {
    localStorage.setItem("__ajandb_test__", "1");
    localStorage.removeItem("__ajandb_test__");
    return localStorage;
  } catch {
    return null;
  }
}
const storage = safeLocalStorage();

// --- Who's signed in (see backend/accounts.py). The server puts it on <body>
// before this script runs. Before accounts are set up there's nobody, and
// everyone can do everything, as the app always could. ---
function readAccount() {
  const data = (typeof document !== "undefined" && document.body && document.body.dataset) || {};
  let user = null;
  try {
    user = data.user ? JSON.parse(data.user) : null;
  } catch {
    user = null;
  }
  return { on: data.accounts === "on" && Boolean(user), user, role: data.role === "viewer" ? "viewer" : "editor" };
}
const ACCOUNT = readAccount();
const isViewer = ACCOUNT.role === "viewer";

// API keys are kept in this browser per account: whoever signs in here next
// doesn't get them. (Never on the server - only sent with each request.)
function keyStorageName(base) {
  return ACCOUNT.user ? `${base}:u${ACCOUNT.user.id}` : base;
}

// [input, localStorage key (before keyStorageName), apiKeyProblem kind (see render.js)]
const KEY_FIELDS = [
  [anthropicKeyInput, LS_ANTHROPIC_KEY, "anthropic"],
  [openaiKeyInput, LS_OPENAI_KEY, "openai"],
  [xaiKeyInput, LS_XAI_KEY, "xai"],
  [azureSpeechKeyInput, LS_AZURE_SPEECH_KEY, "azure-key"],
  [azureSpeechRegionInput, LS_AZURE_SPEECH_REGION, "azure-region"],
];

// Shows what's wrong with a field's value (if anything) right under it.
// Returns the problem text, or "".
function checkKeyField(input, kind) {
  const problem = apiKeyProblem(kind, input.value);
  document.getElementById(`${input.id.replace(/-input$/, "")}-hint`).textContent = problem;
  input.setAttribute("aria-invalid", problem ? "true" : "false");
  return problem;
}

// The header's "API keys" menu says at a glance how many keys are set and
// whether one needs attention: a green dot once any key is set, red while a
// field holds something that can't be a key. (The region isn't a key, so it
// counts towards the problems but not the "set" total.)
function updateKeySummary() {
  const keyFields = KEY_FIELDS.filter(([, , kind]) => kind !== "azure-region");
  const set = keyFields.filter(([input, , kind]) => input.value.trim() && !apiKeyProblem(kind, input.value)).length;
  const problem = KEY_FIELDS.some(([input, , kind]) => apiKeyProblem(kind, input.value));
  document.getElementById("key-summary").textContent = problem ? "check" : (set ? `${set} set` : "");
  const dot = document.getElementById("key-summary-dot");
  dot.classList.toggle("has-problem", problem);
  dot.classList.toggle("is-set", !problem && set > 0);
}

function loadStoredKeys() {
  if (!storage) {
    keyStatus.textContent = "Browser storage unavailable — keys won't be remembered between visits.";
    return;
  }
  for (const [input, base, kind] of KEY_FIELDS) {
    const storageKey = keyStorageName(base);
    if (storageKey !== base && storage.getItem(base) !== null) {
      // Saved in this browser before accounts: theirs now, whoever signs in
      // here first - and nobody else's.
      if (storage.getItem(storageKey) === null) storage.setItem(storageKey, storage.getItem(base));
      storage.removeItem(base);
    }
    input.value = storage.getItem(storageKey) || "";
    checkKeyField(input, kind);  // flags a bad value remembered before this check existed
  }
}
loadStoredKeys();
updateKeySummary();

// Saved as typed, minus surrounding whitespace - except a value that plainly
// isn't a key (pasted terminal output, the other provider's key), which is
// flagged instead of remembered, so a refresh can't bring it back.
for (const [input, base, kind] of KEY_FIELDS) {
  const storageKey = keyStorageName(base);
  input.addEventListener("input", () => {
    const problem = checkKeyField(input, kind);
    updateKeySummary();
    if (!storage) return;
    const value = input.value.trim();
    if (value && !problem) storage.setItem(storageKey, value);
    else storage.removeItem(storageKey);
  });
}

// Drop-down menus (the API keys menu, each card's Export menu) are plain
// <details>: they open without script, and this closes them on a click
// elsewhere, on picking an item, or on Esc - the way a menu is expected to.
document.addEventListener("click", (e) => {
  for (const menu of document.querySelectorAll("details.menu[open], details.keys-menu[open]")) {
    const pickedItem = e.target.closest && e.target.closest(".menu-items a, .menu-items button, .user-menu-items button");
    if (!menu.contains(e.target) || (pickedItem && menu.contains(pickedItem))) menu.removeAttribute("open");
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  for (const menu of document.querySelectorAll("details.menu[open], details.keys-menu[open]")) {
    menu.removeAttribute("open");
  }
});

document.getElementById("clear-keys-btn").addEventListener("click", () => {
  for (const [input, base] of KEY_FIELDS) {
    input.value = "";
    if (storage) storage.removeItem(keyStorageName(base));
  }
  for (const [input, , kind] of KEY_FIELDS) checkKeyField(input, kind);
  updateKeySummary();
  keyStatus.textContent = "Cleared.";
  setTimeout(() => { keyStatus.textContent = ""; }, 2000);
});

function currentApiKeys() {
  return {
    anthropic_api_key: anthropicKeyInput.value.trim() || undefined,
    openai_api_key: openaiKeyInput.value.trim() || undefined,
    xai_api_key: xaiKeyInput.value.trim() || undefined,
  };
}

// Every key that's set, as form fields - the server uses the one for the
// provider the request names.
function appendApiKeys(formData) {
  for (const [field, value] of Object.entries(currentApiKeys())) {
    if (value) formData.append(field, value);
  }
}

function currentAzureKeys() {
  return {
    azure_speech_key: azureSpeechKeyInput.value.trim() || undefined,
    azure_speech_region: azureSpeechRegionInput.value.trim() || undefined,
  };
}

const tabButtons = document.querySelectorAll(".tab-btn");
const tabSections = document.querySelectorAll(".tab");

// The open tab lives in the address as a readable name (#search) and is
// remembered, so a refresh - or a link someone shares - opens the same tab.
const TAB_HASH = { upload: "store", search: "search", chat: "generate", qna: "qna" };
const LS_TAB = "ajandb_tab";

tabButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    tabButtons.forEach((b) => { b.classList.remove("active"); b.removeAttribute("aria-current"); });
    tabSections.forEach((s) => s.classList.remove("active"));
    btn.classList.add("active");
    btn.setAttribute("aria-current", "page");
    document.getElementById(btn.dataset.tab).classList.add("active");
    if (storage) storage.setItem(LS_TAB, btn.dataset.tab);
    const hash = `#${TAB_HASH[btn.dataset.tab] || btn.dataset.tab}`;
    if (typeof location !== "undefined" && location.hash !== hash && typeof history !== "undefined") {
      history.replaceState(null, "", hash);
    }
  });
});

function showTab(tab) {
  document.querySelector(`.tab-btn[data-tab="${tab}"]`).click();
}

// The tabs this person can use: a viewer has no Data Store (adding to the
// library) or QnA (checking slips) - they read, from Data Search.
function tabAllowed(tab) {
  return !isViewer || (tab !== "upload" && tab !== "qna");
}

// The tab a #hash names, or null.
function tabFromHash(hash) {
  return Object.keys(TAB_HASH).find((tab) => `#${TAB_HASH[tab]}` === hash || `#${tab}` === hash) || null;
}

// --- Toast: a short confirmation that fades by itself, for things that
// happen without anything else on screen changing (copied, label added). ---
let toastTimer = null;
function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.add("is-visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("is-visible"), 2600);
}

// --- Job cards: one per background job (an upload, a generation, a QnA
// transcription) - what it's doing, how far it's got and for how long, then
// how it ended, with the raw log tucked under "Details". `prefix` names the
// card's elements in index.html (upload-job, upload-job-title, ...). ---
function makeJobView(prefix) {
  const card = document.getElementById(`${prefix}-job`);
  const titleEl = document.getElementById(`${prefix}-job-title`);
  const metaEl = document.getElementById(`${prefix}-job-meta`);
  const actionsEl = document.getElementById(`${prefix}-job-actions`);
  const progressEl = document.getElementById(`${prefix}-job-progress`);
  const bar = document.getElementById(`${prefix}-job-bar`);
  let startedAt = 0;
  let timer = null;
  let detail = "";

  const elapsedText = () => {
    const seconds = Math.round((Date.now() - startedAt) / 1000);
    return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  };
  const renderMeta = () => { metaEl.textContent = [detail, elapsedText()].filter(Boolean).join(" · "); };
  const stopTimer = () => { clearInterval(timer); timer = null; };
  const setState = (state) => {
    for (const s of ["is-running", "is-done", "is-error", "is-info"]) card.classList.remove(s);
    card.classList.add(state);
  };
  const setActions = (actions) => {
    actionsEl.innerHTML = "";
    for (const action of actions || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = action.primary ? "btn-sm" : "ghost btn-sm";
      btn.textContent = action.label;
      btn.addEventListener("click", action.onClick);
      actionsEl.appendChild(btn);
    }
  };

  return {
    // A new job: `title` says what's happening ("Converting scan.pdf").
    start(title, startDetail = "Starting…") {
      startedAt = Date.now();
      detail = startDetail;
      titleEl.textContent = title;
      setState("is-running");
      setActions([]);
      progressEl.classList.remove("hidden");
      progressEl.classList.add("is-indeterminate");
      bar.style.width = "";
      card.classList.remove("hidden");
      renderMeta();
      stopTimer();
      timer = setInterval(renderMeta, 1000);
    },
    // Progress so far, from the job's log lines (page N of M), or `text`.
    update(lines, text) {
      const progress = logProgress(lines);
      if (progress && progress.total) {
        progressEl.classList.remove("is-indeterminate");
        // The page named is the one being worked on, so it isn't done yet.
        const done = progress.page - 1;
        bar.style.width = `${Math.max(4, Math.round((done / progress.total) * 100))}%`;
        detail = text || `Page ${progress.page} of ${progress.total}`;
        // Once a couple of pages have gone through, how long the rest should take.
        const seconds = (Date.now() - startedAt) / 1000;
        if (!text && done >= 2 && seconds > 10) {
          const left = (seconds / done) * (progress.total - done);
          detail += left < 60 ? " · under a minute left" : ` · about ${Math.round(left / 60)} min left`;
        }
      } else if (text) {
        detail = text;
      }
      renderMeta();
    },
    // How it ended - `state` "done", "error" or "info" (stopped, nothing
    // wrong) - what to say, and what to do next.
    finish({ state = "done", title, meta = "", actions = [] } = {}) {
      stopTimer();
      setState({ error: "is-error", info: "is-info" }[state] || "is-done");
      if (title) titleEl.textContent = title;
      metaEl.textContent = meta;
      progressEl.classList.add("hidden");
      setActions(actions);
      card.classList.remove("hidden");
    },
    hide() {
      stopTimer();
      card.classList.add("hidden");
    },
    // How long the current (or last) job took, e.g. "14 s".
    elapsed: elapsedText,
  };
}

// The two ways to read a scanned page, as choice cards (radio buttons).
const engineClassicalRadio = document.getElementById("engine-classical");
const engineVisionRadio = document.getElementById("engine-vision");
function currentEngine() {
  return engineVisionRadio.checked ? "vision" : "classical";
}
const uploadProviderSelect = document.getElementById("upload-provider-select");
const uploadModelSelect = document.getElementById("upload-model-select");
const uploadModelCustom = document.getElementById("upload-model-custom");
const uploadModelHint = document.getElementById("upload-model-hint");
const uploadHandwritingNote = document.getElementById("upload-handwriting-note");
const uploadDpiInput = document.getElementById("upload-dpi-input");
const visionSettings = document.getElementById("vision-settings");

// --- Model picker: which model the vision engine sends each page to. The
// list comes from the backend's one catalog (GET /api/models) so the
// defaults here can never drift from what the server would use; "Custom"
// lets a model id that isn't listed yet be typed in. The last choice per
// provider is remembered in this browser. ---
const LS_MODEL_PREFIX = "ajandb_model_";
const CUSTOM_MODEL = "__custom__";
let modelCatalog = { providers: [], models: {}, defaults: {}, retiring: [] };
// Set when a remembered choice was dropped because its provider is shutting
// it down - shown under the picker until another model is picked.
let modelNotice = "";

// Same rule as models.is_retiring(): a family covers its dated/sized
// variants ("gpt-4o" -> "gpt-4o-mini") but not another version.
function isRetiringModel(id) {
  const model = (id || "").trim().toLowerCase();
  return (modelCatalog.retiring || []).some((family) => model === family || model.startsWith(`${family}-`));
}

// The vision model's settings only show (and only count) when it's chosen.
function syncUploadEngineControls() {
  const vision = currentEngine() === "vision";
  uploadProviderSelect.disabled = !vision;
  uploadModelSelect.disabled = !vision;
  uploadModelCustom.disabled = !vision;
  uploadDpiInput.disabled = !vision;
  visionSettings.classList.toggle("is-off", !vision);
  renderModelHint();
  syncUploadForm();
}

// Handwriting needs a strong model: the catalog marks the ones to read it
// with (`handwriting: true` - each provider's recommended and most capable,
// see models.py), and picking another listed model names them. Nothing
// shows for a typed-in id (nothing is known about it), or when the list
// marks none.
function renderHandwritingNote() {
  const provider = uploadProviderSelect.value;
  const chosen = uploadModelSelect.value;
  const strong = (modelCatalog.models[provider] || []).filter((e) => e.handwriting);
  const show = currentEngine() === "vision" && chosen !== CUSTOM_MODEL && strong.length > 0 &&
    !strong.some((e) => e.id === chosen);
  uploadHandwritingNote.textContent = show
    ? `For handwritten pages, pick ${strong.map((e) => modelDisplayName(provider, e.id)).join(" or ")} - ` +
      "other models may skip the handwriting and keep only a picture of it."
    : "";
  uploadHandwritingNote.classList.toggle("hidden", !show);
}

// One line under the picker saying when to pick the chosen model (from the
// catalog's `description`). Empty while the picker is hidden.
function renderModelHint() {
  renderHandwritingNote();
  if (currentEngine() !== "vision") {
    uploadModelHint.textContent = "";
    return;
  }
  if (uploadModelSelect.value === CUSTOM_MODEL) {
    const typed = currentModelId();
    uploadModelHint.textContent = isRetiringModel(typed)
      ? `${typed} is being shut down by its provider - pick a current model from the list.`
      : "Any model id the provider's API accepts - it's passed through unchanged.";
    return;
  }
  const entries = modelCatalog.models[uploadProviderSelect.value] || [];
  const entry = entries.find((e) => e.id === uploadModelSelect.value);
  if (!entry || !entry.description) {
    uploadModelHint.textContent = modelNotice;
    return;
  }
  // The list's age stays visible, so a stale list is noticed (it once
  // offered GPT-4o after OpenAI had scheduled its shutdown).
  const checked = catalogCheckedLabel();
  uploadModelHint.textContent = (modelNotice ? `${modelNotice} ` : "") + entry.description +
    (checked ? ` (prices per million tokens in / out; model list checked ${checked})` : "");
}

// "28 Nov 2026" from the catalog's "2026-11-28", read as a local date (a bare
// ISO date would be parsed as UTC midnight and can show the day before).
function catalogCheckedLabel() {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(modelCatalog.checked || "");
  if (!match) return "";
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

// Rebuilds a provider list (the Data Store form's, or the review's "Verify
// with second model" one) from the catalog, keeping the current choice, so
// the HTML's own options can never disagree with the backend's.
function renderProviderOptions(select = uploadProviderSelect) {
  const providers = modelCatalog.providers || [];
  if (!providers.length) return;
  const current = select.value;
  select.innerHTML = "";
  for (const provider of providers) {
    const option = document.createElement("option");
    option.value = provider.id;
    option.textContent = provider.label;
    select.appendChild(option);
  }
  select.value = providers.some((p) => p.id === current) ? current : providers[0].id;
}

// Fills a model <select> with one provider's catalog entries, plus "Custom
// model id…" for one that isn't listed yet.
function fillModelOptions(select, entries) {
  select.innerHTML = "";
  for (const entry of entries) {
    const option = document.createElement("option");
    option.value = entry.id;
    option.textContent = entry.label;
    select.appendChild(option);
  }
  const custom = document.createElement("option");
  custom.value = CUSTOM_MODEL;
  custom.textContent = "Custom model id…";
  select.appendChild(custom);
}

// A model's short name ("Claude Sonnet 5.5" for the entry labelled "Claude
// Sonnet 5.5 (faster)"), or the id itself if the catalog doesn't list it.
function modelDisplayName(provider, id) {
  const entry = (modelCatalog.models[provider] || []).find((e) => e.id === id);
  return entry ? entry.label.replace(/\s*\([^)]*\)\s*$/, "") : id;
}

function renderModelOptions() {
  const provider = uploadProviderSelect.value || (modelCatalog.providers[0] || {}).id || "anthropic";
  const entries = modelCatalog.models[provider] || [];
  let remembered = storage ? storage.getItem(LS_MODEL_PREFIX + provider) : null;
  if (remembered && isRetiringModel(remembered)) {
    // e.g. "gpt-4o" saved before the list moved on - don't keep using a
    // model its provider is shutting down without saying so.
    storage.removeItem(LS_MODEL_PREFIX + provider);
    modelNotice = `Your saved model ${remembered} is being shut down by its provider, so the ` +
      "recommended model is selected instead.";
    remembered = null;
  }
  fillModelOptions(uploadModelSelect, entries);
  if (remembered && entries.some((e) => e.id === remembered)) {
    uploadModelSelect.value = remembered;
  } else if (remembered) {
    uploadModelSelect.value = CUSTOM_MODEL;
    uploadModelCustom.value = remembered;
  } else {
    uploadModelSelect.value = modelCatalog.defaults[provider] || (entries[0] && entries[0].id) || CUSTOM_MODEL;
  }
  uploadModelCustom.classList.toggle("hidden", uploadModelSelect.value !== CUSTOM_MODEL);
  renderModelHint();
}

// The model id to send with an upload/review, or "" for the server default.
function currentModelId() {
  const chosen = uploadModelSelect.value === CUSTOM_MODEL ? uploadModelCustom.value : uploadModelSelect.value;
  return (chosen || "").trim();
}

function rememberModelChoice() {
  if (!storage) return;
  const key = LS_MODEL_PREFIX + (uploadProviderSelect.value || "anthropic");
  const id = currentModelId();
  if (id) storage.setItem(key, id);
  else storage.removeItem(key);
}

async function loadModelCatalog() {
  try {
    const res = await fetch("/api/models");
    if (res.ok) modelCatalog = await res.json();
  } catch {
    // Offline or an old backend: the picker just offers "Custom".
  }
  renderProviderOptions();
  renderModelOptions();
  applyOfferedEngines(modelCatalog.engines);  // also re-syncs the form (the footer names the model)
  // (Defined with the review and Data Generation code below; this runs
  // after the fetch, by when the whole script has loaded.)
  renderProviderOptions(verifyProviderSelect);
  renderVerifyModelOptions();
  renderProviderOptions(chatProviderSelect);
  renderChatModelOptions();
  renderQnaProviderOptions();
  // QnA's document cards name the model that read them - from this list.
  if (document.getElementById("qna").classList.contains("active")) loadQnaDocuments();
}

// The engines this server offers (its AJANDB_ENGINES setting): a deployment
// that reads every scan with a vision model hides Classical OCR altogether.
// Otherwise the engine picked last in this browser is picked again.
const LS_ENGINE = "ajandb_engine";

function applyOfferedEngines(engines) {
  const offered = Array.isArray(engines) && engines.length ? engines : ["classical", "vision"];
  document.getElementById("engine-classical-card").classList.toggle("hidden", !offered.includes("classical"));
  document.getElementById("engine-vision-card").classList.toggle("hidden", !offered.includes("vision"));
  const remembered = storage ? storage.getItem(LS_ENGINE) : null;
  const pick = offered.includes(remembered) ? remembered : offered[0];
  engineClassicalRadio.checked = pick === "classical";
  engineVisionRadio.checked = pick === "vision";
  syncUploadEngineControls();
}

for (const radio of [engineClassicalRadio, engineVisionRadio]) {
  radio.addEventListener("change", () => {
    if (storage) storage.setItem(LS_ENGINE, currentEngine());
    syncUploadEngineControls();
  });
}
uploadProviderSelect.addEventListener("change", () => {
  renderModelOptions();
  syncUploadForm();
});
uploadModelSelect.addEventListener("change", () => {
  uploadModelCustom.classList.toggle("hidden", uploadModelSelect.value !== CUSTOM_MODEL);
  if (uploadModelSelect.value === CUSTOM_MODEL) uploadModelCustom.focus();
  modelNotice = "";  // a deliberate choice replaces the "switched you over" note
  rememberModelChoice();
  renderModelHint();
  syncUploadForm();
});
uploadModelCustom.addEventListener("input", () => {
  rememberModelChoice();
  renderModelHint();
  syncUploadForm();
});

const reviewModeCheckbox = document.getElementById("review-mode-checkbox");
const autoValidateCheckbox = document.getElementById("auto-validate-checkbox");
const ensembleVerifyCheckbox = document.getElementById("ensemble-verify-checkbox");
const enableReadAloudCheckbox = document.getElementById("enable-read-aloud-checkbox");
const reviewSuboptions = document.getElementById("review-suboptions");
const fileInput = document.getElementById("file-input");
const uploadBtn = document.getElementById("upload-btn");
const categoryInput = document.getElementById("category-input");
const uploadJob = makeJobView("upload");
// True while a review session holds the form (see setReviewControlsEnabled).
let uploadFormLocked = false;
// The file a plain (not page-by-page) upload is converting, or "". Its card,
// and its pages once done, show on this screen - so a review or a second
// review waits for it instead of having them land around its own pages.
let uploadConverting = "";

// Second-model validation, ensemble verification, and Read aloud only mean
// anything inside a review session, so they only appear (and only count)
// once review mode itself is turned on. Second-model validation and
// ensemble verification are independent opt-ins - either, both, or neither
// can be on at once.
function syncReviewSuboptions() {
  const on = reviewModeCheckbox.checked && !reviewModeCheckbox.disabled;
  autoValidateCheckbox.disabled = !on;
  ensembleVerifyCheckbox.disabled = !on;
  enableReadAloudCheckbox.disabled = !on;
  reviewSuboptions.classList.toggle("hidden", !on);
}
reviewModeCheckbox.addEventListener("change", () => {
  syncReviewSuboptions();
  syncUploadForm();
});

// --- Choosing a file: a drop zone that shows what's chosen. Used by the
// Data Store form and the QnA upload; `accept` lists the extensions taken. ---
function setupDropzone({ zone, input, badge, nameEl, metaEl, clearBtn, errorEl, accept, describe, onChange }) {
  const show = () => {
    const file = input.files && input.files[0];
    zone.classList.toggle("has-file", Boolean(file));
    if (file) {
      const kind = fileKind(file.name);
      badge.textContent = kind.ext.toUpperCase() || "FILE";
      badge.className = `file-badge file-badge-${kind.ext || "file"}`;
      nameEl.textContent = file.name;
      metaEl.textContent = describe(file);
    }
    onChange(file || null);
  };
  const setError = (message) => {
    errorEl.textContent = message;
    errorEl.classList.toggle("hidden", !message);
    zone.classList.toggle("is-error", Boolean(message));
  };
  const accepts = (file) => accept.includes(fileKind(file.name).ext);
  input.addEventListener("change", () => {
    const file = input.files && input.files[0];
    if (file && !accepts(file)) {
      setError(`${file.name} can't be added here - choose a ${acceptText(accept)} file.`);
      input.value = "";
    } else {
      setError("");
    }
    show();
  });
  clearBtn.addEventListener("click", (e) => {
    e.preventDefault();  // a button inside the label: don't also open the file picker
    input.value = "";
    setError("");
    show();
  });
  for (const type of ["dragenter", "dragover"]) {
    zone.addEventListener(type, (e) => {
      e.preventDefault();
      zone.classList.add("is-dragover");
    });
  }
  zone.addEventListener("dragleave", (e) => {
    if (!zone.contains(e.relatedTarget)) zone.classList.remove("is-dragover");
  });
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("is-dragover");
    const files = [...((e.dataTransfer && e.dataTransfer.files) || [])];
    if (!files.length) return;
    const file = files.find(accepts);
    if (!file) {
      setError(`${files[0].name} can't be added here - choose a ${acceptText(accept)} file.`);
      return;
    }
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    setError(files.length > 1 ? `One file at a time - added ${file.name}.` : "");
    show();
  });
  return { setError, refresh: show };
}

function acceptText(exts) {
  const labels = [...new Set(exts.map((ext) => FILE_KINDS[ext].label))];
  return labels.length > 1 ? `${labels.slice(0, -1).join(", ")} or ${labels[labels.length - 1]}` : labels[0];
}

// A file dropped anywhere else would make the browser open it in place of
// the app - and lose a review in progress. Only the drop zones take drops.
window.addEventListener("dragover", (e) => {
  if (e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files")) e.preventDefault();
});
window.addEventListener("drop", (e) => {
  if (e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files")) e.preventDefault();
});

const uploadDropzone = setupDropzone({
  zone: document.getElementById("file-dropzone"),
  input: fileInput,
  badge: document.getElementById("file-chosen-badge"),
  nameEl: document.getElementById("file-chosen-name"),
  metaEl: document.getElementById("file-chosen-meta"),
  clearBtn: document.getElementById("file-clear-btn"),
  errorEl: document.getElementById("file-error"),
  accept: Object.keys(FILE_KINDS),
  describe: (file) => `${formatBytes(file.size)} · ` +
    (fileKind(file.name).scanned ? "its pages are read as set below" : "stored as it is - nothing to read"),
  onChange: () => syncUploadForm(),
});

function chosenUploadFile() {
  return (fileInput.files && fileInput.files[0]) || null;
}

// The form follows the file: a Word, text or Markdown file has no pages to
// read or review, so those sections step aside and say why; the footer says
// what the button will do; the button says it too.
function syncUploadForm() {
  const file = chosenUploadFile();
  const kind = file ? fileKind(file.name) : null;
  const scanned = !kind || kind.scanned;  // nothing chosen yet: show every option
  document.getElementById("engine-choices").classList.toggle("hidden", !scanned);
  visionSettings.classList.toggle("hidden", !scanned);
  const scanNote = document.getElementById("scan-section-note");
  scanNote.textContent = scanned ? "" : `${kind.label} files are stored as they are - there are no scanned pages to read.`;
  scanNote.classList.toggle("hidden", scanned);

  if (!uploadFormLocked) reviewModeCheckbox.disabled = !scanned;
  document.getElementById("review-mode-help").textContent = scanned
    ? "See each scanned page beside its text, correct it, then approve it."
    : "Only for PDFs - this file is saved straight away.";
  syncReviewSuboptions();

  const reviewing = scanned && reviewModeCheckbox.checked;
  uploadBtn.textContent = reviewing ? "Start review" : (kind && !kind.scanned ? "Add to library" : "Upload & convert");
  let hint;
  if (!file) {
    hint = "Choose a file to begin.";
  } else if (!scanned) {
    hint = "Saved as it is - ready to search straight away.";
  } else if (currentEngine() === "vision") {
    const provider = uploadProviderSelect.value;
    hint = `Each page goes to ${modelDisplayName(provider, currentModelId()) || "the provider's default model"}, ` +
      "with your key from API keys (top right) or the server's own.";
  } else {
    hint = "Pages are read on this computer - free.";
  }
  if (file && reviewing) hint += " You'll check each page before it's saved.";
  document.getElementById("upload-footer-hint").textContent = hint;
}

// The categories already in the library, offered as you type one.
function renderCategoryOptions(books) {
  const categories = [...new Set((books || []).map((b) => (b.category || "").trim()).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, ["th", "en"], { sensitivity: "base" }));
  const list = document.getElementById("category-options");
  list.innerHTML = categories.map((c) => `<option value="${escapeHtml(c)}"></option>`).join("");
}

syncUploadEngineControls();
loadModelCatalog();

uploadBtn.addEventListener("click", async () => {
  const chunksEl = document.getElementById("upload-chunks");
  const file = chosenUploadFile();

  if (!file) {
    uploadDropzone.setError("Choose a file first - click the box above, or drag a file onto it.");
    return;
  }
  const kind = fileKind(file.name);

  if (reviewModeCheckbox.checked && kind.scanned) {
    await startReview(file);
    return;
  }

  const engine = currentEngine();
  const formData = new FormData();
  formData.append("file", file);
  formData.append("engine", engine);
  if (engine === "vision") {
    formData.append("provider", uploadProviderSelect.value);
    if (currentModelId()) formData.append("model", currentModelId());
    formData.append("dpi", uploadDpiInput.value);
  }
  if (categoryInput.value.trim()) formData.append("category", categoryInput.value.trim());
  appendApiKeys(formData);

  chunksEl.innerHTML = "";
  renderConsole([]);
  document.getElementById("upload-status").textContent = "";
  uploadBtn.disabled = true;
  uploadConverting = file.name;
  uploadJob.start(kind.scanned ? `Converting ${file.name}` : `Adding ${file.name}`,
    kind.scanned && engine === "vision" ? "Sending the pages to the model…" : "Starting…");

  try {
    const res = await fetch("/api/upload", { method: "POST", body: formData });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Upload failed");

    // Conversion runs in the background and can take a long time for
    // scanned PDFs (real OCR, not instant) - poll for the result instead of
    // waiting on one long-lived request, which tunnels/proxies tend to cut
    // off after a few minutes. Each poll also carries the log lines
    // accumulated so far (page 1 converting, page 2 converting, ... saved),
    // which drive the progress bar, with the raw log under "Details".
    while (true) {
      await new Promise((r) => setTimeout(r, 1500));

      const pollRes = await fetch(`/api/upload/${data.job_id}`);
      const pollData = await pollRes.json();
      if (!pollRes.ok) throw new Error(pollData.detail || "Conversion failed");
      renderConsole(pollData.log);
      uploadJob.update(pollData.log);
      if (pollData.status === "processing") continue;

      const pages = pollData.chunks.length;
      const flagged = pollData.chunks.filter((c) => c.needs_review).length;
      uploadJob.finish({
        title: `Saved ${pollData.source_filename}`,
        meta: [plural(pages, "page"), pollData.category,
          flagged ? `${plural(flagged, "page")} to check` : ""].filter(Boolean).join(" · "),
        actions: [
          { label: "Show in library", primary: true, onClick: () => showBookInLibrary(pollData.source_filename) },
          { label: "Add another file", onClick: resetUploadForm },
        ],
      });
      categoryInput.value = pollData.category;
      renderChunks(chunksEl, pollData.chunks);
      loadBooks();
      break;
    }
  } catch (err) {
    uploadJob.finish({ state: "error", title: `Couldn't add ${file.name}`, meta: err.message });
  } finally {
    uploadBtn.disabled = false;
    uploadConverting = "";
  }
});

// Back to an empty form for the next file, keeping the chosen settings.
function resetUploadForm() {
  fileInput.value = "";
  uploadDropzone.setError("");
  uploadDropzone.refresh();
  uploadJob.hide();
  renderConsole([]);
  document.getElementById("upload-chunks").innerHTML = "";
  document.getElementById("upload-status").textContent = "";
  document.getElementById("upload-form-card").scrollIntoView({ behavior: "smooth", block: "start" });
}

// The raw log of a job, under its card's "Details" (or on its own, where an
// element has no such wrapper).
function renderConsole(lines, elId = "upload-console") {
  const el = document.getElementById(elId);
  const box = (el.closest && el.closest("details")) || el;
  if (!lines || !lines.length) {
    box.classList.add("hidden");
    el.textContent = "";
    return;
  }
  box.classList.remove("hidden");
  el.textContent = lines.join("\n");
  el.scrollTop = el.scrollHeight;
}

// escapeHtml, renderHighlightedMarkdown, renderMarkdownWithImages and
// renderLabelChips live in render.js (loaded first by index.html) so they
// can be unit-tested without a browser.

// `comments`: {page number: comment} from a second reviewer who sent the
// book back - what to fix, shown on each page it's about.
function renderChunks(container, chunks, comments = {}) {
  container.innerHTML = "";
  chunks.forEach((chunk) => {
    const card = document.createElement("div");
    card.className = "chunk-card" + (chunk.needs_review ? " needs-review" : "");
    const confidence = confidenceText(chunk.confidence);
    // Weak spans tinted in the preview too, so a bulk (non-review) upload's
    // result cards show *where* a page is doubtful, not just its average.
    const body = renderMarkdownWithImages(chunk.markdown, confidenceGroups(chunk.confidence_spans));
    const comment = comments && comments[chunk.page_number];
    card.innerHTML =
      `<div class="chunk-meta">` +
      `<span class="chunk-page">Page ${escapeHtml(chunk.page_number)}</span>` +
      (confidence ? `<span>${confidence}</span>` : "") +
      renderConfidenceBadges(chunk.markdown, chunk.confidence_spans) +
      `<span class="badge badge-warn chunk-needs-review-badge${chunk.needs_review ? "" : " hidden"}">Needs review</span>` +
      pageWho(chunk, formatShortDate).map((who) => `<span class="chunk-who">${escapeHtml(who)}</span>`).join("") +
      `<button class="ghost edit-chunk-btn" type="button">Edit</button>` +
      `</div>` +
      (comment ? `<p class="chunk-review-comment"><strong>Second reviewer:</strong> ${escapeHtml(comment)}</p>` : "") +
      `<pre class="markdown-preview chunk-markdown-view">${body}</pre>` +
      `<div class="chunk-edit-form hidden">` +
      `<textarea class="chunk-edit-textarea" rows="14" spellcheck="false"></textarea>` +
      `<div class="row chunk-edit-row">` +
      `<label class="checkbox-label">` +
      `<input type="checkbox" class="chunk-needs-review-checkbox"> Needs review` +
      `</label>` +
      `<button class="chunk-save-btn" type="button">Save</button>` +
      `<button class="ghost chunk-cancel-btn" type="button">Cancel</button>` +
      `<span class="status chunk-edit-status"></span>` +
      `</div>` +
      `</div>`;
    container.appendChild(card);
    wireChunkEditControls(card, chunk);
  });
}

// Lets an already-saved page's converted text (and its "Needs review"
// flag) be corrected from Data Search's per-book "View pages" list, not
// just during the original page-by-page review - a typo noticed later, or
// a flagged page that's now been checked, otherwise has no way to be
// fixed once the book is saved. `chunk` is mutated in place on a
// successful save so re-opening Edit afterward starts from the latest text.
function wireChunkEditControls(card, chunk) {
  const editBtn = card.querySelector(".edit-chunk-btn");
  const viewEl = card.querySelector(".chunk-markdown-view");
  const formEl = card.querySelector(".chunk-edit-form");
  const textarea = card.querySelector(".chunk-edit-textarea");
  const needsReviewCheckbox = card.querySelector(".chunk-needs-review-checkbox");
  const needsReviewBadge = card.querySelector(".chunk-needs-review-badge");
  const saveBtn = card.querySelector(".chunk-save-btn");
  const cancelBtn = card.querySelector(".chunk-cancel-btn");
  const statusEl = card.querySelector(".chunk-edit-status");

  function closeEditor() {
    formEl.classList.add("hidden");
    viewEl.classList.remove("hidden");
    editBtn.classList.remove("hidden");
    statusEl.textContent = "";
  }

  editBtn.addEventListener("click", () => {
    textarea.value = chunk.markdown;
    needsReviewCheckbox.checked = !!chunk.needs_review;
    saveBtn.disabled = false;
    viewEl.classList.add("hidden");
    editBtn.classList.add("hidden");
    formEl.classList.remove("hidden");
    textarea.focus();
  });

  cancelBtn.addEventListener("click", closeEditor);

  saveBtn.addEventListener("click", async () => {
    saveBtn.disabled = true;
    statusEl.textContent = "Saving…";
    try {
      const res = await fetch(`/api/documents/${chunk.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        // What it said when opened: refused if someone else (a second
        // reviewer, say) has changed it since, rather than overwriting them.
        body: JSON.stringify({ markdown: textarea.value, needs_review: needsReviewCheckbox.checked,
          base_markdown: chunk.markdown }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to save");
      const wasFlagged = Boolean(chunk.needs_review);
      chunk.markdown = data.markdown;
      chunk.needs_review = data.needs_review;
      if (wasFlagged !== Boolean(chunk.needs_review)) {
        // Lets the book card this page sits in update its "need review" count
        // (and its Export .docx button) without waiting for a list refresh.
        card.dispatchEvent(new CustomEvent("chunk-review-changed", {
          bubbles: true, detail: { delta: chunk.needs_review ? 1 : -1 },
        }));
      }
      viewEl.innerHTML = renderMarkdownWithImages(chunk.markdown, []);
      card.classList.toggle("needs-review", chunk.needs_review);
      needsReviewBadge.classList.toggle("hidden", !chunk.needs_review);
      closeEditor();
      showToast(`Page ${chunk.page_number} saved`);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
      saveBtn.disabled = false;
    }
  });
}

// --- Page-by-page review mode: convert one page at a time, show the scan
// next to the editable converted text, and save only on explicit approval. ---
const reviewPanel = document.getElementById("review-panel");
const reviewProgress = document.getElementById("review-progress");
const reviewBadges = document.getElementById("review-badges");
const reviewImage = document.getElementById("review-image");
const reviewImageStage = document.getElementById("review-image-stage");
const reviewMarkdown = document.getElementById("review-markdown");
const reviewMarkdownHighlight = document.getElementById("review-markdown-highlight");
const reviewMarkdownConfidence = document.getElementById("review-markdown-confidence");
const reviewNextUncertainBtn = document.getElementById("review-next-uncertain-btn");
const reviewImageViewport = document.getElementById("review-image-viewport");
const reviewScanBoxes = document.getElementById("review-scan-boxes");
const reviewNeedsReviewCheckbox = document.getElementById("review-needs-review-checkbox");
const spellcheckMenu = document.getElementById("spellcheck-menu");
const reviewApproveBtn = document.getElementById("review-approve-btn");
const reviewSkipBtn = document.getElementById("review-skip-btn");
const reviewRetryBtn = document.getElementById("review-retry-btn");
const reviewCancelBtn = document.getElementById("review-cancel-btn");
const reviewSendSecondBtn = document.getElementById("review-send-second-btn");
const reviewStatus = document.getElementById("review-status");
const reviewVerifyBtn = document.getElementById("review-verify-btn");
const verifyProviderSelect = document.getElementById("verify-provider-select");
const verifyStatus = document.getElementById("verify-status");
const verifyPanel = document.getElementById("verify-panel");
const verifyAgreementLabel = document.getElementById("verify-agreement-label");
const verifyDiffEl = document.getElementById("verify-diff");
const verifySuggestionHint = document.getElementById("verify-suggestion-hint");
const ensemblePanel = document.getElementById("ensemble-panel");
const ensembleAgreementLabel = document.getElementById("ensemble-agreement-label");
const ensembleDiffEl = document.getElementById("ensemble-diff");
const reviewMarkdownEditor = document.querySelector(".markdown-editor");
const reviewZoomOutBtn = document.getElementById("review-zoom-out-btn");
const reviewZoomInBtn = document.getElementById("review-zoom-in-btn");
const reviewZoomResetBtn = document.getElementById("review-zoom-reset-btn");
const reviewZoomLevelEl = document.getElementById("review-zoom-level");

let reviewSessionId = null;
let reviewTotalPages = 0;
let reviewTypos = [];
let reviewEnsembleSpans = [];
let reviewConfidenceSpans = [];  // [{text, confidence}] for the page shown - see confidenceGroups

const CONFIDENCE_LEVEL_LABEL = {
  unread: "couldn't be read - type it in from the scan",
  low: `below ${CONFIDENCE_LOW_BELOW}% sure`,
  mid: `${CONFIDENCE_LOW_BELOW}–${CONFIDENCE_MID_BELOW - 1}% sure`,
  check: "handwriting the AI read - compare it with the scan",
};

// "N parts unreadable / below 60% / 60-84%" badges for the weak spans found
// in `text`, or "".
function renderConfidenceBadges(text, spans) {
  const counts = confidenceCounts(text, spans);
  return (counts.unread ? ` <span class="badge badge-confidence-unread">${plural(counts.unread, "part")} unreadable - image kept</span>` : "") +
    (counts.low ? ` <span class="badge badge-confidence-low">${plural(counts.low, "part")} ${CONFIDENCE_LEVEL_LABEL.low}</span>` : "") +
    (counts.mid ? ` <span class="badge badge-confidence-mid">${plural(counts.mid, "part")} ${CONFIDENCE_LEVEL_LABEL.mid}</span>` : "") +
    (counts.check ? ` <span class="badge badge-confidence-check">${plural(counts.check, "handwritten part")} to compare with the scan</span>` : "");
}

// "94% confidence", or "" when the engine gave none (text files, Word).
function confidenceText(confidence) {
  return confidence === null || confidence === undefined || confidence === "" ? ""
    : `${Math.round(Number(confidence))}% confidence`;
}

// --- Doubtful parts: step through them and settle each one ---
// The navigator in the action bar walks the page's doubtful parts one at a
// time (◀ / Next part ▶, Alt+P / Alt+N). Each is settled by correcting it,
// by typing in an unreadable region ("✎ Type it in…"), or by confirming it's
// right ("✓ Looks right", Alt+Y). A settled part loses its tint, its outline
// on the scan and its badge count, so the page visibly clears as the review
// goes. When none is left, "Still needs review" is unticked - unless the
// reviewer set it by hand, or two models disagreed somewhere on the page.
const reviewPrevUncertainBtn = document.getElementById("review-prev-uncertain-btn");
const reviewLooksRightBtn = document.getElementById("review-looks-right-btn");
const reviewTypeItBtn = document.getElementById("review-type-it-btn");
const reviewPartLabel = document.getElementById("review-part-label");

let reviewDismissed = new Set();      // partKey()s confirmed with "Looks right" on this page
let reviewHadParts = false;           // whether this page started with any doubtful part
let reviewNeedsReviewTouched = false; // the reviewer set "Still needs review" by hand on this page
let reviewAutoUnticked = false;       // the navigator (not the reviewer) unticked it on this page
let reviewPageInfo = { confidenceText: "n/a", agreementPct: null };

// The navigator's short labels - the buttons beside it say what to do.
const PART_NAV_LABEL = {
  unread: "couldn't be read", low: CONFIDENCE_LEVEL_LABEL.low, mid: CONFIDENCE_LEVEL_LABEL.mid,
  check: "handwriting - compare with the scan",
};

function partKey(level, text) {
  return `${level}\u0001${text}`;
}

// The page's doubtful spans that haven't been confirmed. (An edited-away
// span needs no bookkeeping: it simply stops matching the text.)
function activeConfidenceSpans() {
  return reviewConfidenceSpans.filter(
    (s) => !reviewDismissed.has(partKey(spanLevel(s), String((s && s.text) || ""))));
}

// The doubtful parts still to settle, in reading order (see confidenceRanges).
function remainingParts() {
  return confidenceRanges(reviewMarkdown.value, activeConfidenceSpans());
}

// The part the editor's cursor or selection is inside - what "Looks right"
// and "Type it in…" act on, so clicking into a tinted part is enough - or -1.
function currentPartIndex(parts) {
  const start = reviewMarkdown.selectionStart, end = reviewMarkdown.selectionEnd;
  // A bare cursor counts only strictly inside: one on a part's edge - like
  // a new page's cursor at the very start of a page that opens with a
  // doubtful line - hasn't picked that part.
  if (start === end) return parts.findIndex((p) => p.start < start && start < p.end);
  return parts.findIndex((p) => p.start <= start && end <= p.end);
}

function hasEnsembleDisagreement() {
  return reviewEnsembleSpans.some((s) => s.agreement === "none");
}

// The badges above the panes count only the parts still to settle, and
// "Needs review" shows what will be saved: the tick-box, which starts from
// the engine's verdict.
function renderReviewBadges() {
  reviewBadges.innerHTML =
    `Confidence: ${escapeHtml(reviewPageInfo.confidenceText)}` +
    renderConfidenceBadges(reviewMarkdown.value, activeConfidenceSpans()) +
    (reviewNeedsReviewCheckbox.checked ? ` <span class="badge badge-warn">Needs review</span>` : "") +
    (reviewPageInfo.agreementPct !== null && reviewPageInfo.agreementPct !== undefined
      ? ` <span class="badge badge-resumable">Ensemble agreement: ${escapeHtml(reviewPageInfo.agreementPct)}%</span>`
      : "");
}

// Brings the tint layer, the navigator's label and its buttons up to date
// with the text and the editor's cursor.
function updatePartNavigator() {
  const parts = remainingParts();
  const current = currentPartIndex(parts);
  const part = current >= 0 ? parts[current] : null;
  // The weak parts' tint lives on its own layer under the text (see
  // index.html), so a typo inside a low-confidence line keeps its underline.
  // Drawn from the list being stepped through, with the current part ringed
  // in its own colour - like its pulsing outline on the scan.
  reviewMarkdownConfidence.innerHTML = renderConfidenceLayer(reviewMarkdown.value, parts, current) + "\n";
  reviewMarkdownConfidence.scrollTop = reviewMarkdown.scrollTop;
  reviewPrevUncertainBtn.disabled = !parts.length;
  reviewNextUncertainBtn.disabled = !parts.length;
  reviewLooksRightBtn.disabled = !part;
  reviewTypeItBtn.classList.toggle("hidden", !(part && part.level === "unread"));
  reviewPartLabel.classList.toggle("is-done", !parts.length && reviewHadParts);
  syncNeedsReviewTick(parts);
  renderReviewBadges();  // after the tick-box may have changed
  markCurrentScanBox();
  if (!parts.length) {
    reviewPartLabel.textContent = !reviewHadParts ? "Nothing doubtful on this page"
      : `✓ All doubtful parts checked${reviewAutoUnticked ? " - “Still needs review” unticked" : ""}`;
  } else if (part) {
    reviewPartLabel.textContent = `Part ${current + 1} of ${parts.length} · ${PART_NAV_LABEL[part.level]}`;
  } else {
    reviewPartLabel.textContent = `${parts.length} doubtful part${parts.length === 1 ? "" : "s"} to check`;
  }
}

// "Still needs review" follows the doubtful parts until the reviewer sets it
// by hand: unticked once every part is settled (unless two models disagreed
// somewhere on the page), and ticked again if one comes back - an undo, say.
function syncNeedsReviewTick(parts) {
  if (reviewNeedsReviewTouched || !reviewHadParts) return;
  if (!parts.length && reviewNeedsReviewCheckbox.checked && !hasEnsembleDisagreement()) {
    reviewNeedsReviewCheckbox.checked = false;
    reviewAutoUnticked = true;
  } else if (parts.length && reviewAutoUnticked) {
    reviewNeedsReviewCheckbox.checked = true;
    reviewAutoUnticked = false;
  }
}
reviewNeedsReviewCheckbox.addEventListener("change", () => {
  reviewNeedsReviewTouched = true;
  reviewAutoUnticked = false;
  updatePartNavigator();
});

// Draws one outline per part still to settle over the scan, in the editor's
// colours. The overlay is first fitted to the part of the stage the image
// actually occupies (object-fit: contain letterboxes it), then each box goes
// in by page-fraction percentages - so zoom and resize only need this called
// again.
function layoutScanBoxes() {
  const imageW = reviewImage.naturalWidth, imageH = reviewImage.naturalHeight;
  const stageW = reviewImageStage.clientWidth, stageH = reviewImageStage.clientHeight;
  reviewScanBoxes.innerHTML = "";
  if (!imageW || !imageH || !stageW || !stageH) return;
  const scale = Math.min(stageW / imageW, stageH / imageH);
  const width = imageW * scale, height = imageH * scale;
  Object.assign(reviewScanBoxes.style, {
    left: `${(stageW - width) / 2}px`, top: `${(stageH - height) / 2}px`,
    width: `${width}px`, height: `${height}px`,
  });
  // One outline per place on the scan, never a fill: the handwriting under
  // a doubtful part has to stay readable (see scanRegions in render.js).
  // A phrase running on from one line to the next is outlined on each line,
  // not with one box over both lines' full width.
  scanRegions(remainingParts()).forEach((region) => {
    for (const [x0, y0, x1, y1] of region.boxes) {
      const el = document.createElement("div");
      el.className = `scan-box scan-box-${region.level}`;
      el.dataset.indexes = region.indexes.join(",");
      el.title = region.indexes.length > 1
        ? `${region.indexes.length} doubtful parts here - click to step through them`
        : `${CONFIDENCE_LEVEL_LABEL[region.level]} - click to select its text`;
      Object.assign(el.style, {
        left: `${(x0 * 100).toFixed(2)}%`, top: `${(y0 * 100).toFixed(2)}%`,
        width: `${((x1 - x0) * 100).toFixed(2)}%`, height: `${((y1 - y0) * 100).toFixed(2)}%`,
      });
      reviewScanBoxes.appendChild(el);
    }
  });
  markCurrentScanBox();
}

// The outline holding the doubtful part the cursor is in, drawn thicker.
function markCurrentScanBox() {
  const current = String(currentPartIndex(remainingParts()));
  for (const el of reviewScanBoxes.children) {
    el.classList.toggle("is-current", scanBoxIndexes(el).includes(current));
  }
}

function scanBoxIndexes(el) {
  return (el.dataset.indexes || "").split(",").filter(Boolean);
}
reviewImage.addEventListener("load", layoutScanBoxes);
window.addEventListener("resize", layoutScanBoxes);

// Scrolls the editor so the line holding character `offset` sits a third of
// the way down - measured from the hidden copy of the text the line numbers
// use (see updateReviewLineNumbers), which is laid out exactly like it.
function scrollEditorTo(offset) {
  const measure = document.getElementById("review-line-measure");
  const lineIndex = reviewMarkdown.value.slice(0, offset).split("\n").length - 1;
  const row = measure.children[lineIndex];
  if (!row) return;
  reviewMarkdown.scrollTop = Math.max(0, row.offsetTop - reviewMarkdown.clientHeight / 3);
}

// Selects doubtful part `index` (of `ranges`) in the editor and brings its
// outline into view on the scan, so both sides point at the same spot.
function focusUncertainPart(ranges, index) {
  const part = ranges[index];
  reviewMarkdown.focus();
  reviewMarkdown.setSelectionRange(part.start, part.end);
  scrollEditorTo(part.start);
  // Every outline of the part: one per line, when it runs on to the next.
  const boxEls = Array.from(reviewScanBoxes.children).filter((c) => scanBoxIndexes(c).includes(String(index)));
  if (boxEls.length) {
    // Measured on screen rather than summed from offsets, so the centring
    // (zoomed out below 100%) and the letterboxing in whole-page mode are
    // both accounted for.
    const rects = boxEls.map((el) => el.getBoundingClientRect());
    const left = Math.min(...rects.map((r) => r.left)), right = Math.max(...rects.map((r) => r.right));
    const top = Math.min(...rects.map((r) => r.top)), bottom = Math.max(...rects.map((r) => r.bottom));
    const viewRect = reviewImageViewport.getBoundingClientRect();
    reviewImageViewport.scrollTo({
      left: reviewImageViewport.scrollLeft + (left - viewRect.left) + (right - left) / 2 -
        reviewImageViewport.clientWidth / 2,
      top: reviewImageViewport.scrollTop + (top - viewRect.top) + (bottom - top) / 2 -
        reviewImageViewport.clientHeight / 2,
      behavior: "smooth",
    });
    for (const boxEl of boxEls) {
      boxEl.classList.remove("pulse");
      void boxEl.offsetWidth;  // restart the animation if it was already running
      boxEl.classList.add("pulse");
    }
  }
  updatePartNavigator();
}

// Steps to the next (direction 1) or previous (-1) part from the selection,
// wrapping round - a reviewer walks exactly the doubtful parts instead of
// hunting for colour.
function stepUncertainPart(direction) {
  const parts = remainingParts();
  if (!parts.length) {
    updatePartNavigator();
    return;
  }
  const selStart = reviewMarkdown.selectionStart || 0, selEnd = reviewMarkdown.selectionEnd || 0;
  let index;
  if (direction > 0) {
    index = parts.findIndex((p) => p.start >= selEnd);
    if (index === -1) index = 0;
  } else {
    index = -1;
    for (let i = parts.length - 1; i >= 0; i -= 1) {
      if (parts[i].end <= selStart) {
        index = i;
        break;
      }
    }
    if (index === -1) index = parts.length - 1;
  }
  focusUncertainPart(parts, index);
}
function selectNextUncertainPart() { stepUncertainPart(1); }

// "✓ Looks right": the selected part is fine as it is - clear it and move on.
// Confirms every copy of the same text at once (the same doubt).
function confirmCurrentPart() {
  const parts = remainingParts();
  const current = currentPartIndex(parts);
  if (current < 0) return;
  const part = parts[current];
  reviewDismissed.add(partKey(part.level, reviewMarkdown.value.slice(part.start, part.end)));
  reviewMarkdown.setSelectionRange(part.end, part.end);
  updateReviewHighlight();
  if (remainingParts().length) stepUncertainPart(1);
}

reviewPrevUncertainBtn.addEventListener("click", () => stepUncertainPart(-1));
reviewNextUncertainBtn.addEventListener("click", () => stepUncertainPart(1));
reviewLooksRightBtn.addEventListener("click", confirmCurrentPart);
// The navigator follows the cursor: clicking or moving off a part, or
// selecting one by hand, updates what "Looks right" would apply to.
for (const type of ["mouseup", "keyup", "select"]) reviewMarkdown.addEventListener(type, updatePartNavigator);

// Clicking an outline on the scan selects that part's text.
// Clicking an outline selects its doubtful part - or, where one outline
// covers several (the doubtful words of one handwritten block), the next of
// them after the one selected, round and round.
function selectScanBoxPart(boxEl) {
  const parts = remainingParts();
  const indexes = scanBoxIndexes(boxEl).map(Number);
  if (!indexes.length) return;
  const at = indexes.indexOf(currentPartIndex(parts));
  const index = indexes[(at + 1) % indexes.length];
  if (parts[index]) focusUncertainPart(parts, index);
}

reviewScanBoxes.addEventListener("click", (e) => {
  const boxEl = e.target.closest(".scan-box");
  if (boxEl) selectScanBoxPart(boxEl);
});

// "Hide marks": the scan exactly as it was scanned, with no outlines on it.
// Remembered in this browser.
const LS_SCAN_MARKS = "ajandb_scan_marks";
const reviewMarksBtn = document.getElementById("review-marks-btn");
let scanMarksHidden = Boolean(storage) && storage.getItem(LS_SCAN_MARKS) === "hidden";
function applyScanMarks() {
  document.getElementById("review-image-viewport").classList.toggle("marks-hidden", scanMarksHidden);
  reviewMarksBtn.textContent = scanMarksHidden ? "Show marks" : "Hide marks";
  reviewMarksBtn.setAttribute("aria-pressed", scanMarksHidden ? "true" : "false");
}
applyScanMarks();
reviewMarksBtn.addEventListener("click", () => {
  scanMarksHidden = !scanMarksHidden;
  applyScanMarks();
  if (storage) storage.setItem(LS_SCAN_MARKS, scanMarksHidden ? "hidden" : "shown");
});

// --- Edits the browser can undo ---
// execCommand("insertText") on a selection is the one way to change a
// textarea's text that joins its own undo history - setting .value wipes
// that history, which made a mistaken spelling fix or "replace" permanent.
// Falls back to setting .value where the command isn't available.
function replaceInEditor(start, end, text) {
  const scrollTop = reviewMarkdown.scrollTop;
  reviewMarkdown.focus();
  reviewMarkdown.setSelectionRange(start, end);
  let done = false;
  try {
    done = typeof document.execCommand === "function" && document.execCommand("insertText", false, text);
  } catch {
    done = false;
  }
  if (!done) {
    const value = reviewMarkdown.value;
    reviewMarkdown.value = value.slice(0, start) + text + value.slice(end);
    reviewMarkdown.setSelectionRange(start + text.length, start + text.length);
  }
  reviewMarkdown.scrollTop = scrollTop;
  updateReviewHighlight();
}

// Replaces every copy of `find` as one undoable edit; returns how many. Only
// the stretch from the first copy to the end of the last is rewritten (the
// same result as rewriting it all - nothing outside it can match), so the
// cursor ends up by the change instead of at the end of the page.
function replaceAllInEditor(find, replacement) {
  const value = reviewMarkdown.value;
  const count = countOccurrences(value, find);
  if (!count) return 0;
  const from = value.indexOf(find);
  const to = value.lastIndexOf(find) + find.length;
  replaceInEditor(from, to, value.slice(from, to).split(find).join(replacement));
  return count;
}

function editorHistory(command) {
  reviewMarkdown.focus();
  let done = false;
  try {
    done = typeof document.execCommand === "function" && document.execCommand(command);
  } catch {
    done = false;
  }
  if (!done) {
    reviewStatus.textContent = command === "undo"
      ? "Press Ctrl+Z in the text to undo." : "Press Ctrl+Y in the text to redo.";
  }
  updateReviewHighlight();
}
document.getElementById("review-undo-btn").addEventListener("click", () => editorHistory("undo"));
document.getElementById("review-redo-btn").addEventListener("click", () => editorHistory("redo"));

// --- Find & replace (Ctrl+H) ---
// For the misreading OCR makes again and again on a page: fix it everywhere
// in one step (and undo it in one step). Matches are marked in the editor
// while the bar is open.
const reviewFindBar = document.getElementById("review-find-bar");
const reviewFindInput = document.getElementById("review-find-input");
const reviewReplaceInput = document.getElementById("review-replace-input");
const reviewFindCount = document.getElementById("review-find-count");
const reviewFindNextBtn = document.getElementById("review-find-next-btn");
const reviewReplaceAllBtn = document.getElementById("review-replace-all-btn");

function findBarOpen() {
  return !reviewFindBar.classList.contains("hidden");
}

// What the editor marks as find matches: the find text, while the bar is open.
function currentFindText() {
  return findBarOpen() ? reviewFindInput.value : "";
}

function refreshFindCount() {
  if (!findBarOpen()) return;
  const needle = reviewFindInput.value;
  const count = countOccurrences(reviewMarkdown.value, needle);
  reviewFindCount.textContent = needle ? (count ? `${count} found` : "Not found") : "";
  reviewFindNextBtn.disabled = !count;
  reviewReplaceAllBtn.disabled = !count;
}

function openFindBar() {
  const selected = reviewMarkdown.value.slice(reviewMarkdown.selectionStart, reviewMarkdown.selectionEnd);
  if (selected && !selected.includes("\n")) reviewFindInput.value = selected;
  reviewFindBar.classList.remove("hidden");
  reviewFindInput.focus();
  if (typeof reviewFindInput.select === "function") reviewFindInput.select();
  updateReviewHighlight();
}

function closeFindBar() {
  reviewFindBar.classList.add("hidden");
  updateReviewHighlight();
  reviewMarkdown.focus();
}

function findNextMatch() {
  const needle = reviewFindInput.value;
  if (!needle) return;
  const value = reviewMarkdown.value;
  let at = value.indexOf(needle, reviewMarkdown.selectionEnd || 0);
  if (at === -1) at = value.indexOf(needle);
  if (at === -1) return;
  reviewMarkdown.focus();
  reviewMarkdown.setSelectionRange(at, at + needle.length);
  scrollEditorTo(at);
  updatePartNavigator();
}

function replaceAllMatches() {
  const count = replaceAllInEditor(reviewFindInput.value, reviewReplaceInput.value);
  reviewFindCount.textContent = count ? `Replaced ${count}` : "Not found";
}

document.getElementById("review-find-btn").addEventListener("click", openFindBar);
document.getElementById("review-find-close-btn").addEventListener("click", closeFindBar);
reviewFindNextBtn.addEventListener("click", findNextMatch);
reviewReplaceAllBtn.addEventListener("click", replaceAllMatches);
reviewFindInput.addEventListener("input", updateReviewHighlight);
reviewFindInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    findNextMatch();
  }
});
reviewReplaceInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    replaceAllMatches();
  }
});

// --- "✎ Type it in…": transcribe an unreadable region ---
// Shows the region's own image (the crop the engine kept) with a box to type
// what it says; the text then replaces the image line, as one undoable edit -
// no editing of markdown image links by hand.
const reviewTypeDialog = document.getElementById("review-type-dialog");
const reviewTypeImage = document.getElementById("review-type-image");
const reviewTypeInput = document.getElementById("review-type-input");
let reviewTypeTarget = null;  // {start, text, box} of the image line being replaced

function typeDialogOpen() {
  return Boolean(reviewTypeDialog.open);
}

// The part of the scan inside `box` (page fractions), with a little margin,
// as a data: URL - or "" if it can't be cut. Stands in for the kept image
// when that can't be shown.
function cropScanRegion(box) {
  const w = reviewImage.naturalWidth, h = reviewImage.naturalHeight;
  if (!box || !w || !h) return "";
  const margin = 0.01;
  const sx = Math.max(0, (box[0] - margin) * w), sy = Math.max(0, (box[1] - margin) * h);
  const sw = Math.min(w, (box[2] + margin) * w) - sx, sh = Math.min(h, (box[3] + margin) * h) - sy;
  if (!(sw > 0 && sh > 0)) return "";
  const canvas = document.createElement("canvas");
  const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
  if (!ctx) return "";
  canvas.width = Math.round(sw);
  canvas.height = Math.round(sh);
  try {
    ctx.drawImage(reviewImage, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/png");
  } catch {
    return "";
  }
}

function showTypeImage(src) {
  reviewTypeImage.classList.toggle("hidden", !src);
  if (src) reviewTypeImage.src = src;
}
// The kept image didn't load: show the region cut from the scan instead.
reviewTypeImage.addEventListener("error", () => {
  const crop = reviewTypeTarget ? cropScanRegion(reviewTypeTarget.box) : "";
  showTypeImage(crop && reviewTypeImage.src !== crop ? crop : "");
});

function openTypeItIn() {
  const parts = remainingParts();
  const current = currentPartIndex(parts);
  const part = current >= 0 ? parts[current] : null;
  if (!part || part.level !== "unread") return;
  const line = reviewMarkdown.value.slice(part.start, part.end);
  reviewTypeTarget = { start: part.start, text: line, box: part.box };
  showTypeImage(embeddedImageUrl(line) || cropScanRegion(part.box));
  reviewTypeInput.value = "";
  if (typeof reviewTypeDialog.showModal === "function") reviewTypeDialog.showModal();
  else reviewTypeDialog.open = true;
  reviewTypeInput.focus();
}

function closeTypeItIn() {
  if (typeof reviewTypeDialog.close === "function") reviewTypeDialog.close();
  else reviewTypeDialog.open = false;
}

// Where the target image line is now (the text may have changed meanwhile),
// or -1 if it's gone.
function typeTargetStart() {
  const target = reviewTypeTarget;
  if (!target) return -1;
  const value = reviewMarkdown.value;
  if (value.slice(target.start, target.start + target.text.length) === target.text) return target.start;
  return value.indexOf(target.text);
}

function applyTypeItIn() {
  const typed = reviewTypeInput.value.trim();
  const start = typeTargetStart();
  const target = reviewTypeTarget;
  closeTypeItIn();
  if (!typed || start < 0) return;
  replaceInEditor(start, start + target.text.length, typed);
  if (remainingParts().length) stepUncertainPart(1);
}

function keepTypeTargetAsImage() {
  const start = typeTargetStart();
  const target = reviewTypeTarget;
  closeTypeItIn();
  if (start < 0) return;
  reviewMarkdown.focus();
  reviewMarkdown.setSelectionRange(start, start + target.text.length);
  confirmCurrentPart();
}

reviewTypeItBtn.addEventListener("click", openTypeItIn);
document.getElementById("review-type-apply-btn").addEventListener("click", applyTypeItIn);
document.getElementById("review-type-cancel-btn").addEventListener("click", closeTypeItIn);
document.getElementById("review-type-keep-btn").addEventListener("click", keepTypeTargetAsImage);

// Keyboard: Ctrl+Enter approves the page; Alt+N / Alt+P step through the
// doubtful parts and Alt+Y confirms one; Ctrl+H opens Find & replace - a
// reviewer working through a long book shouldn't need the mouse for the
// things they do on every page. While "Type it in…" is open it owns the
// keyboard (Ctrl+Enter there replaces; Esc closes it natively).
//
// Letters are read from the physical key (e.code) where the browser gives
// it: with a Thai keyboard layout active, Alt+N types "ื" as e.key, and on a
// Mac Option+N is a dead key - the shortcut should work regardless.
function shortcutLetter(e) {
  if (typeof e.code === "string" && /^Key[A-Z]$/.test(e.code)) return e.code.slice(3).toLowerCase();
  return (e.key || "").toLowerCase();
}
document.addEventListener("keydown", (e) => {
  // Only while the review is actually on screen - not from another tab
  // mid-review (offsetParent is null under a display:none tab).
  if (reviewPanel.classList.contains("hidden") || reviewPanel.offsetParent === null ||
      (!reviewSessionId && !checkReview)) return;
  if (typeDialogOpen()) {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      applyTypeItIn();
    }
    return;
  }
  if (secondReviewDialogsOpen()) return;  // their own buttons, not the page behind
  const key = shortcutLetter(e);
  // On a page saved earlier (see openSavedPage) Ctrl+Enter saves that page -
  // it must never approve the page waiting behind it. In a second review it
  // marks the page checked.
  const enterTarget = checkReview ? checkDoneBtn : reviewRevisit ? reviewSaveSavedBtn : reviewApproveBtn;
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !enterTarget.disabled) {
    e.preventDefault();
    enterTarget.click();
  } else if (e.altKey && key === "n") {
    e.preventDefault();
    stepUncertainPart(1);
  } else if (e.altKey && key === "p") {
    e.preventDefault();
    stepUncertainPart(-1);
  } else if (e.altKey && key === "y") {
    e.preventDefault();
    confirmCurrentPart();
  } else if ((e.ctrlKey || e.metaKey) && key === "h") {
    e.preventDefault();
    openFindBar();
  } else if (e.key === "Escape" && findBarOpen()) {
    closeFindBar();
  }
});

// One shared zoom level for both sides of the comparison (scanned image +
// editable text) rather than two independent controls, since the point is
// magnifying the same spot on both at once for an easier side-by-side
// check. The image is zoomed by growing/shrinking its "stage" div's own
// width/height percentage (see .review-image-stage in style.css - a real
// layout-size change, not a transform, so the viewport's overflow:auto
// reliably picks it up for scrolling/panning once zoomed past 100%); the
// text is zoomed by scaling the shared --zoom-font-size CSS variable both
// the highlight overlay and the textarea read, which is required to keep
// their font metrics identical (see markdown-editor's comment in
// style.css) - scaling only one of the two would break the overlay's
// alignment with the real text.
const REVIEW_ZOOM_MIN = 0.5;
const REVIEW_ZOOM_MAX = 2.5;
const REVIEW_ZOOM_STEP = 0.1;
const REVIEW_BASE_FONT_REM = 1.05;  // the proportional UI font reads best a bit larger (see style.css)
let reviewZoom = 1;

// How the scan is shown: false = "fit width" (default - the scan fills the
// column and you scroll down it, big enough to read against the text),
// true = "whole page" (the page fits the box, for seeing the layout at a
// glance). Remembered in this browser.
const LS_REVIEW_FIT = "ajandb_review_fit";
const reviewFitBtn = document.getElementById("review-fit-btn");
let reviewFitWholePage = Boolean(storage && storage.getItem(LS_REVIEW_FIT) === "page");

function applyReviewZoom() {
  const percent = `${Math.round(reviewZoom * 100)}%`;
  reviewImageViewport.classList.toggle("fit-page", reviewFitWholePage);
  reviewImageStage.style.width = percent;
  // Fit width: height follows the image. Whole page: the stage is a box the
  // page is fitted into (object-fit: contain - see style.css).
  reviewImageStage.style.height = reviewFitWholePage ? percent : "";
  reviewFitBtn.textContent = reviewFitWholePage ? "Fit width" : "Whole page";
  reviewMarkdownEditor.style.setProperty("--zoom-font-size", `${REVIEW_BASE_FONT_REM * reviewZoom}rem`);
  reviewZoomLevelEl.textContent = percent;
  updateReviewLineNumbers();  // a new font size re-wraps the lines
  layoutScanBoxes();  // the stage changed size, so the outlines move with it
}

reviewFitBtn.addEventListener("click", () => {
  reviewFitWholePage = !reviewFitWholePage;
  if (storage) storage.setItem(LS_REVIEW_FIT, reviewFitWholePage ? "page" : "width");
  applyReviewZoom();
});

function setReviewZoom(nextZoom) {
  reviewZoom = Math.min(REVIEW_ZOOM_MAX, Math.max(REVIEW_ZOOM_MIN, nextZoom));
  applyReviewZoom();
}

reviewZoomInBtn.addEventListener("click", () => setReviewZoom(reviewZoom + REVIEW_ZOOM_STEP));
reviewZoomOutBtn.addEventListener("click", () => setReviewZoom(reviewZoom - REVIEW_ZOOM_STEP));
reviewZoomResetBtn.addEventListener("click", () => setReviewZoom(1));
applyReviewZoom();

// Re-renders the highlight overlay from the textarea's *current* value, so
// fixing a misspelled word makes its underline disappear the moment the
// edit no longer matches the original - a natural "you fixed it" signal
// without any extra bookkeeping. Also shows which paragraph "Read aloud"
// (below) is currently speaking, in a different colour, and (see
// ensemble-disagreement below) which spans two independent vision models
// disagreed on when ensemble verification was on for this page. Confidence/
// multi-signal flags are deliberately NOT a group here - see
// renderHighlightedMarkdown's comment for why.
function updateReviewHighlight() {
  const text = reviewMarkdown.value;
  const stillPresentTypos = reviewTypos.filter((t) => text.includes(t.word));
  // Only "none"-agreement spans are highlightable at all, and only using
  // whichever provider's text is first in that span's `providers` object -
  // see review.py's _run_ensemble_verification for why that's specifically
  // the text also shown in this textarea for a vision-engine session (and
  // why, for a classical-engine session, that often won't be found in
  // `text` at all - the ensemble panel below the editor is what covers
  // that case, not this overlay).
  const disagreements = reviewEnsembleSpans.filter((s) => s.agreement === "none");
  const ensembleSnippets = disagreements
    .filter((s) => !s.high_divergence)
    .map((s) => Object.values(s.providers || {})[0])
    .filter(Boolean);
  const highDivergenceSnippets = disagreements
    .filter((s) => s.high_divergence)
    .map((s) => Object.values(s.providers || {})[0])
    .filter(Boolean);
  const findText = currentFindText();
  const groups = [
    { snippets: reviewSpeakingSegment ? [reviewSpeakingSegment] : [], className: "speaking" },
    { snippets: stillPresentTypos.map((t) => t.word), className: "typo" },
    { snippets: ensembleSnippets, className: "ensemble-disagreement" },
    { snippets: highDivergenceSnippets, className: "ensemble-disagreement-high" },
    { snippets: findText ? [findText] : [], className: "find-match" },
  ];
  reviewMarkdownHighlight.innerHTML = renderHighlightedMarkdown(text, groups) + "\n";
  layoutScanBoxes();  // an edited-away part loses its outline too
  updateReviewLineNumbers();
  hideSpellcheckMenu();  // stale menu could point at a word/position that no longer matches
  // Redraws the tint layer and the badges too. Same rule as the typos: a weak
  // part edited away no longer matches, and its tint goes - as does one
  // confirmed with "Looks right".
  updatePartNavigator();
  refreshFindCount();
}
reviewMarkdown.addEventListener("input", updateReviewHighlight);
reviewMarkdown.addEventListener("scroll", () => {
  for (const layer of [reviewMarkdownHighlight, reviewMarkdownConfidence]) {
    layer.scrollTop = reviewMarkdown.scrollTop;
    layer.scrollLeft = reviewMarkdown.scrollLeft;
  }
  updateReviewLineNumbers();
  hideSpellcheckMenu();
});

// --- Line numbers beside the review editor, so a line can be referred to by
// number. Only lines with text are numbered (the blank lines between
// paragraphs aren't lines on the page), and a number sits beside where its
// line *starts*: this editor wraps long lines, so line N isn't simply row N.
// Where each line starts is measured from a hidden copy of the text laid out
// exactly like the textarea (same font, padding, width, wrapping). ---
function updateReviewLineNumbers() {
  // Looked up here rather than in module-level consts: applyReviewZoom (above)
  // already calls this while the page is still loading, before code down here
  // has run.
  const reviewLineNumbers = document.getElementById("review-line-numbers");
  const reviewLineMeasure = document.getElementById("review-line-measure");
  reviewLineMeasure.style.width = `${reviewMarkdown.clientWidth}px`;  // excludes the scrollbar, like the text itself
  reviewLineMeasure.replaceChildren(...reviewMarkdown.value.split("\n").map((line) => {
    const row = document.createElement("div");
    row.textContent = line || "\u200b";  // an empty div would have no height
    return row;
  }));
  const fontSize = getComputedStyle(reviewMarkdown).fontSize;
  const numbers = [];
  let lineNumber = 0;
  for (const row of reviewLineMeasure.children) {
    if (!row.textContent.trim() || row.textContent === "\u200b") continue;
    lineNumber += 1;
    const top = row.offsetTop + reviewMarkdown.clientTop - reviewMarkdown.scrollTop;
    numbers.push(`<span style="top:${top}px;font-size:${fontSize}">${lineNumber}</span>`);
  }
  reviewLineNumbers.innerHTML = numbers.join("");
}
window.addEventListener("resize", updateReviewLineNumbers);

// --- Inline spell-check corrections: click a red-underlined word for a
// dropdown of pythainlp's suggestions (see spellcheck.py), word-processor
// style, instead of a separate list of typos to cross-reference by hand.
// The overlay div is pointer-events:none everywhere except mark.typo
// itself (see style.css) - only clicks that land exactly on a flagged
// word are intercepted here; everything else falls through to the
// textarea underneath for normal editing. ---
function hideSpellcheckMenu() {
  spellcheckMenu.classList.add("hidden");
  spellcheckMenu.innerHTML = "";
}

// `applySuggestion` defaults to the Data Store review editor; the QnA tab
// passes its own, since it has two editors of its own (see the QnA section).
function showSpellcheckMenu(markEl, typoEntry, applySuggestion = (suggestion) => {
  // Every occurrence of this exact word, not just the one clicked - an
  // OCR/vision-LLM typo is normally the same mistake wherever it recurs, and
  // flagged_snippets-style matching is already by exact string throughout
  // this app, not by position. One edit, so Ctrl+Z (or Undo) takes it back.
  replaceAllInEditor(typoEntry.word, suggestion);
}) {
  spellcheckMenu.innerHTML = "";
  const suggestions = (typoEntry.suggestions || []).slice(0, 5);
  if (!suggestions.length) {
    const empty = document.createElement("div");
    empty.className = "spellcheck-menu-empty";
    empty.textContent = "No suggestions";
    spellcheckMenu.appendChild(empty);
  } else {
    suggestions.forEach((suggestion) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = suggestion;
      btn.addEventListener("click", () => {
        hideSpellcheckMenu();
        applySuggestion(suggestion);
      });
      spellcheckMenu.appendChild(btn);
    });
  }
  const rect = markEl.getBoundingClientRect();
  spellcheckMenu.style.left = `${Math.round(rect.left)}px`;
  spellcheckMenu.style.top = `${Math.round(rect.bottom + 4)}px`;
  spellcheckMenu.classList.remove("hidden");
}

reviewMarkdownHighlight.addEventListener("click", (e) => {
  const markEl = e.target.closest("mark.typo");
  if (!markEl) return;
  const typoEntry = reviewTypos.find((t) => t.word === markEl.textContent);
  if (typoEntry) showSpellcheckMenu(markEl, typoEntry);
});
document.addEventListener("click", (e) => {
  if (!spellcheckMenu.classList.contains("hidden") &&
      !spellcheckMenu.contains(e.target) && !e.target.closest("mark.typo")) {
    hideSpellcheckMenu();
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") hideSpellcheckMenu();
});

// --- Read aloud: speaks the converted text paragraph by paragraph via the
// backend's /api/tts endpoint (server-side Azure Speech - see tts.py),
// highlighting each paragraph in the overlay above as it's spoken. Server-
// side rather than the browser's own speechSynthesis: native voice
// availability/quality varies wildly by OS/browser, especially for Thai,
// so this way every tester hears the same voice. Embedded images (see
// convert.py) are skipped entirely - there's nothing to read there.
// Paragraph, not word-level, granularity: reliable word-boundary timing
// from streamed audio would need a whole different (word-timestamp) API
// response; a whole paragraph highlighted at a time is a simple, robust
// "follow along" signal without that complexity. ---
const reviewReadAloudBtn = document.getElementById("review-read-aloud-btn");
const _EMBEDDED_IMAGE_LINE_RE = /^!\[[^\]]*\]\((\/images\/[^)]+|data:image\/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+)\)$/;

let reviewSpeakingSegment = null;
let ttsSegments = [];
let ttsIndex = -1;
let ttsSpeaking = false;
let reviewAudioEl = null;

async function speakNextSegment() {
  ttsIndex++;
  if (!ttsSpeaking || ttsIndex >= ttsSegments.length) {
    stopReadAloud();
    return;
  }
  reviewSpeakingSegment = ttsSegments[ttsIndex];
  updateReviewHighlight();
  try {
    const res = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: reviewSpeakingSegment, ...currentAzureKeys() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Text-to-speech request failed");
    if (!ttsSpeaking) return;  // stopped while that request was in flight
    reviewAudioEl = new Audio(data.audio_url);
    reviewAudioEl.onended = speakNextSegment;
    reviewAudioEl.onerror = speakNextSegment;
    await reviewAudioEl.play();
  } catch (err) {
    reviewStatus.textContent = `Read aloud error: ${err.message}`;
    stopReadAloud();
  }
}

function startReadAloud() {
  ttsSegments = reviewMarkdown.value
    .split("\n\n")
    .map((seg) => seg.trim())
    .filter((seg) => seg && !_EMBEDDED_IMAGE_LINE_RE.test(seg));
  if (!ttsSegments.length) {
    reviewStatus.textContent = "Nothing readable on this page (only image content).";
    return;
  }
  ttsIndex = -1;
  ttsSpeaking = true;
  reviewReadAloudBtn.textContent = "⏸ Stop reading";
  speakNextSegment();
}

function stopReadAloud() {
  ttsSpeaking = false;
  reviewSpeakingSegment = null;
  if (reviewAudioEl) {
    reviewAudioEl.pause();
    reviewAudioEl = null;
  }
  reviewReadAloudBtn.textContent = "🔊 Read aloud";
  updateReviewHighlight();
}

reviewReadAloudBtn.addEventListener("click", () => {
  if (ttsSpeaking) stopReadAloud();
  else startReadAloud();
});

// --- Verify with a second model: cross-checks the pending page against a
// vision-LLM call independent of whatever engine/provider produced it, and
// shows a word-level diff. Neither engine's own confidence score is fully
// trustworthy alone (a vision-LLM's is just the model guessing how sure it
// is) - agreement between two independently-run models is a much stronger
// signal, and the diff points at exactly which words to check if they
// don't agree. Costs a real API call, so this is opt-in, not automatic -
// but the page's own confidence/needs_review flags are exactly the case
// this is most worth doing for, so that's called out with a hint. ---
function renderWordDiff(segments) {
  return segments.map((seg) => {
    if (seg.tag === "equal") return escapeHtml(seg.text);
    let html = "";
    if (seg.a) html += `<span class="diff-del">${escapeHtml(seg.a)}</span>`;
    if (seg.b) html += `<span class="diff-ins">${escapeHtml(seg.b)}</span>`;
    return html;
  }).join("");
}

// --- Ensemble verification: same diff-rendering idea as renderWordDiff
// above, adapted to ensemble_verify.diff_ensemble's {text/providers,
// agreement} span shape instead of word_diff's {tag, a, b} shape - see
// review.py's "Ensemble verification" section for how a page ends up with
// this (proactive, session-level opt-in, not this manual per-click check). ---
function renderEnsembleSpans(spans) {
  return (spans || []).map((span) => {
    if (span.agreement === "full") return escapeHtml(span.text);
    const texts = Object.values(span.providers || {});
    const cls = span.high_divergence ? "diff-del diff-high-divergence" : "diff-del";
    let html = "";
    if (texts[0]) html += `<span class="${cls}">${escapeHtml(texts[0])}</span>`;
    if (texts[1]) html += `<span class="diff-ins">${escapeHtml(texts[1])}</span>`;
    return html;
  }).join("");
}

// --- "Verify with second model": which provider AND which of its models
// to ask, from the same catalog as the Data Store form's picker. Remembered
// per provider separately from the conversion choice - a reviewer may
// convert with one model and cross-check with a cheaper or a stronger one.
// The default is never the model that produced the text: asking it again
// isn't an independent check. ---
const verifyModelSelect = document.getElementById("verify-model-select");
const verifyModelCustom = document.getElementById("verify-model-custom");
const verifyModelHint = document.getElementById("verify-model-hint");
const LS_VERIFY_MODEL_PREFIX = "ajandb_verify_model_";
// {engine, provider, model} that transcribed the session under review, as
// the server reports it (see review.converted_with), or null.
let reviewConvertedWith = null;

function isConversionModel(provider, model) {
  const used = reviewConvertedWith;
  return Boolean(used && used.engine === "vision" && used.model && used.provider === provider &&
    (model || "").trim().toLowerCase() === used.model.toLowerCase());
}

function renderVerifyModelOptions() {
  const provider = verifyProviderSelect.value || "anthropic";
  const entries = modelCatalog.models[provider] || [];
  let remembered = storage ? storage.getItem(LS_VERIFY_MODEL_PREFIX + provider) : null;
  if (remembered && isRetiringModel(remembered)) {
    storage.removeItem(LS_VERIFY_MODEL_PREFIX + provider);
    remembered = null;
  }
  fillModelOptions(verifyModelSelect, entries);
  if (remembered && entries.some((e) => e.id === remembered)) {
    verifyModelSelect.value = remembered;
  } else if (remembered) {
    verifyModelSelect.value = CUSTOM_MODEL;
    verifyModelCustom.value = remembered;
  } else {
    // The provider's recommended model - or, if that's the one that
    // converted this book, the next one listed.
    const preferred = modelCatalog.defaults[provider] || (entries[0] && entries[0].id);
    const independent = isConversionModel(provider, preferred)
      ? (entries.find((e) => !isConversionModel(provider, e.id)) || {}).id
      : preferred;
    verifyModelSelect.value = independent || preferred || CUSTOM_MODEL;
  }
  verifyModelCustom.classList.toggle("hidden", verifyModelSelect.value !== CUSTOM_MODEL);
  renderVerifyModelHint();
}

// The model id to verify with, or "" for the provider's default.
function verifyModelId() {
  const chosen = verifyModelSelect.value === CUSTOM_MODEL ? verifyModelCustom.value : verifyModelSelect.value;
  return (chosen || "").trim();
}

// One line under the row: a warning if the choice can't give an independent
// opinion, else when to pick that model (and its price).
function renderVerifyModelHint() {
  const provider = verifyProviderSelect.value;
  const id = verifyModelId();
  if (id && isConversionModel(provider, id)) {
    verifyModelHint.textContent =
      "That's the model that converted this page - pick another one for an independent check.";
  } else if (verifyModelSelect.value === CUSTOM_MODEL) {
    verifyModelHint.textContent = isRetiringModel(id)
      ? `${id} is being shut down by its provider - pick a current model from the list.`
      : "Any model id the provider's API accepts - it's passed through unchanged.";
  } else {
    const entry = (modelCatalog.models[provider] || []).find((e) => e.id === id);
    verifyModelHint.textContent = entry && entry.description ? `Second opinion: ${entry.description}` : "";
  }
}

function rememberVerifyModel() {
  if (!storage) return;
  const key = LS_VERIFY_MODEL_PREFIX + (verifyProviderSelect.value || "anthropic");
  const id = verifyModelId();
  if (id) storage.setItem(key, id);
  else storage.removeItem(key);
}

verifyProviderSelect.addEventListener("change", renderVerifyModelOptions);
verifyModelSelect.addEventListener("change", () => {
  verifyModelCustom.classList.toggle("hidden", verifyModelSelect.value !== CUSTOM_MODEL);
  if (verifyModelSelect.value === CUSTOM_MODEL) verifyModelCustom.focus();
  rememberVerifyModel();
  renderVerifyModelHint();
});
verifyModelCustom.addEventListener("input", () => {
  rememberVerifyModel();
  renderVerifyModelHint();
});

// When a review starts or resumes: point the cross-check at the provider
// that *didn't* convert the book, so one click gets a genuinely independent
// second opinion, and pick its model.
function setReviewConvertedWith(info) {
  reviewConvertedWith = info || null;
  if (reviewConvertedWith && reviewConvertedWith.engine === "vision") {
    const ids = (modelCatalog.providers || []).map((p) => p.id);
    const other = (ids.length ? ids : ["anthropic", "openai"]).find((id) => id !== reviewConvertedWith.provider);
    if (other) verifyProviderSelect.value = other;
  }
  renderVerifyModelOptions();
}

function providerDisplayName(provider) {
  const entry = (modelCatalog.providers || []).find((p) => p.id === provider);
  return entry ? entry.label : ({ openai: "GPT", xai: "Grok" }[provider] || "Claude");
}

reviewVerifyBtn.addEventListener("click", async () => {
  if (!reviewSessionId) return;
  const provider = verifyProviderSelect.value;
  const model = verifyModelId();
  const asked = model ? modelDisplayName(provider, model) : providerDisplayName(provider);
  verifyStatus.textContent = `Asking ${asked} for a second opinion…`;
  verifyPanel.classList.add("hidden");
  reviewVerifyBtn.disabled = true;
  const askedFor = reviewPendingPage;  // the page waiting - the one the server compares
  try {
    const res = await fetch(`/api/review/${reviewSessionId}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, ...(model ? { model } : {}), ...currentApiKeys() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Verification failed");
    renderConsole(data.log);
    if (reviewPendingPage !== askedFor) return;  // that page was dealt with meanwhile
    // Named by what the server says it asked (a blank choice resolves to the
    // provider's default there).
    const answered = data.model ? modelDisplayName(data.provider || provider, data.model) : asked;
    verifyAgreementLabel.textContent = `${data.agreement_ratio}% word-level agreement with ${answered}`;
    verifyDiffEl.innerHTML = renderWordDiff(data.diff);
    verifyStatus.textContent = "";
    // While a saved page is open the answer waits for the page it's about
    // (see returnToWaitingPage) rather than showing over another page.
    if (reviewRevisit) reviewRevisit.back.verifyShown = true;
    else verifyPanel.classList.remove("hidden");
  } catch (err) {
    verifyStatus.textContent = `Error: ${err.message}`;
  } finally {
    reviewVerifyBtn.disabled = false;
  }
});

function setReviewControlsEnabled(enabled) {
  uploadFormLocked = !enabled;
  fileInput.disabled = !enabled;
  uploadBtn.disabled = !enabled;
  reviewModeCheckbox.disabled = !enabled;
  if (enabled) syncUploadForm();  // back to what the chosen file allows
}

// --- Review focus mode: while a page-by-page review is on screen, the
// upload form folds away so the scan and its text get the screen; it comes
// back, with how the review went, when the session ends. ---
let reviewFileName = "";
let reviewCurrentPage = 0;

function setReviewFocus(on) {
  document.getElementById("upload-form-card").classList.toggle("hidden", on);
  if (on) {
    uploadJob.hide();
    document.getElementById("unfinished-card").classList.add("hidden");
    document.getElementById("second-reviews-card").classList.add("hidden");
  }
}

// Which engine reads this book's pages, for the session header.
function reviewEngineLabel() {
  const used = reviewConvertedWith;
  if (!used) return "";
  if (used.engine !== "vision") return "Classical OCR";
  return modelDisplayName(used.provider, used.model) || providerDisplayName(used.provider);
}

// Covers both panes while the next page converts (`text`), or says why it
// couldn't (`error`, with Try again); neither clears it.
function setReviewLoading(text, { error = false } = {}) {
  const overlay = document.getElementById("review-loading");
  overlay.classList.toggle("hidden", !text);
  overlay.classList.toggle("is-error", Boolean(text) && error);
  document.getElementById("review-loading-text").textContent = text || "";
  document.getElementById("review-loading-retry-btn").classList.toggle("hidden", !error);
  reviewMarkdown.readOnly = Boolean(text);
}

document.getElementById("review-loading-retry-btn").addEventListener("click", () => reviewRetryBtn.click());

async function startReview(file) {
  const engine = currentEngine();
  const formData = new FormData();
  formData.append("file", file);
  formData.append("engine", engine);
  if (engine === "vision") {
    formData.append("provider", uploadProviderSelect.value);
    if (currentModelId()) formData.append("model", currentModelId());
    formData.append("dpi", uploadDpiInput.value);
  }
  if (categoryInput.value.trim()) formData.append("category", categoryInput.value.trim());
  formData.append("auto_validate", autoValidateCheckbox.checked);
  formData.append("ensemble_verify", ensembleVerifyCheckbox.checked);
  appendApiKeys(formData);

  document.getElementById("upload-chunks").innerHTML = "";
  document.getElementById("upload-status").textContent = "";
  renderConsole([]);
  setReviewControlsEnabled(false);
  uploadJob.start(`Reading the first page of ${file.name}`,
    engine === "vision" ? "Sending it to the model…" : "Reading it on this computer…");
  try {
    const res = await fetch("/api/review/start", { method: "POST", body: formData });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to start review");
    reviewSessionId = data.session_id;
    reviewTotalPages = data.total_pages;
    reviewFileName = file.name;
    renderConsole(data.log);

    setReviewConvertedWith(data.converted_with);
    setReviewFocus(true);
    showReviewPage(data.page);
    // Bring the panel up so the scan and the text are both on screen
    // without hunting for them.
    reviewPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    uploadJob.finish({ state: "error", title: `Couldn't start the review of ${file.name}`, meta: err.message });
    setReviewControlsEnabled(true);
  }
}

// Continues a review session that was finished later or abandoned partway
// through (see backend/sources.py) - called from a book card's "Resume
// conversion" button in the Data Search tab, or from Data Store's
// Unfinished reviews (`unfinished`: that list's entry, which may not have
// a book yet). Switches to the Data Store tab so the review panel (which
// lives there) is actually visible.
async function resumeReview(bookId, fileName = "", unfinished = null) {
  // One thing at a time on the review screen.
  if (checkReview) throw new Error("Close the second review on screen first - the pages you've checked stay checked.");
  if (uploadConverting) throw new Error(`${uploadConverting} is still being converted - resume this once it's done.`);
  const keys = currentApiKeys();
  const res = await fetch(unfinished ? "/api/reviews/resume" : `/api/books/${bookId}/resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(unfinished
      ? { source_filename: unfinished.source_filename, total_pages: unfinished.total_pages, ...keys }
      : keys),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Failed to resume review");

  showTab("upload");
  reviewSessionId = data.session_id;
  reviewTotalPages = data.total_pages;
  reviewFileName = fileName;
  reviewModeCheckbox.checked = true;
  document.getElementById("upload-status").textContent = "";
  document.getElementById("upload-chunks").innerHTML = "";
  renderConsole(data.log);
  setReviewControlsEnabled(false);
  setReviewConvertedWith(data.converted_with);
  setReviewFocus(true);
  showReviewPage(data.page);
  if (data.page && data.page.from_draft) showToast(`Page ${data.page.page_number} is as you left it`);
  reviewPanel.scrollIntoView({ behavior: "smooth", block: "start" });
}

// `saved`: a page saved earlier, opened again to look at or correct (see
// openSavedPage) - the page waiting for approval keeps its place. `check`: a
// page of a second review (see openCheck), shown with that mode's controls.
function showReviewPage(page, { saved = false, check = false } = {}) {
  stopReadAloud();  // a new page replaced whatever was being read - don't keep reading the old one
  setReviewLoading("");
  reviewPanel.classList.remove("hidden");
  reviewReadAloudBtn.classList.toggle("hidden", !enableReadAloudCheckbox.checked);
  reviewRetryBtn.classList.add("hidden");
  reviewApproveBtn.disabled = false;
  reviewSkipBtn.disabled = false;
  reviewSendSecondBtn.disabled = false;
  if (!saved && !check) {
    reviewPendingPage = page;
    reviewRevisit = null;
    reviewCurrentPage = Number(page.page_number) || 0;
  }
  reviewProgress.textContent = `Page ${page.page_number} of ${reviewTotalPages}${saved ? " · saved earlier" : ""}`;
  // The session header: which file, read how, and how far through it is -
  // every page before this one has been approved or skipped.
  document.getElementById("review-file-name").textContent = reviewFileName || "this file";
  const engineTag = document.getElementById("review-engine-tag");
  engineTag.textContent = reviewEngineLabel();
  engineTag.classList.toggle("hidden", !engineTag.textContent);
  const done = Math.max(0, reviewCurrentPage - 1);
  document.getElementById("review-pages-bar").style.width =
    `${reviewTotalPages ? Math.round((done / reviewTotalPages) * 100) : 0}%`;
  document.getElementById("review-pages-text").textContent =
    `${done} of ${plural(reviewTotalPages, "page")} done`;
  // The badges are drawn by renderReviewBadges (via updateReviewHighlight
  // below), so their counts follow the parts still to settle.
  reviewPageInfo = {
    confidenceText: page.confidence === null || page.confidence === undefined ? "n/a" : `${page.confidence}%`,
    agreementPct: page.agreement_pct,
  };
  // A second review of a book whose original wasn't a PDF has no scan: the
  // note says so, in place of an empty viewer.
  const noScan = check && !page.image_base64;
  reviewImage.classList.toggle("hidden", noScan);
  reviewImageViewport.classList.toggle("hidden", noScan);
  document.getElementById("review-no-scan").classList.toggle("hidden", !noScan);
  if (!noScan) reviewImage.src = `data:image/png;base64,${page.image_base64}`;
  reviewMarkdown.value = page.markdown;
  // A new page starts at its top on both sides (in fit-width mode the scan
  // scrolls, and the previous page may have been left scrolled down).
  reviewImageViewport.scrollTo({ left: 0, top: 0 });
  reviewMarkdown.setSelectionRange(0, 0);  // so "Next part" starts from the first one
  reviewMarkdown.scrollTop = 0;
  for (const layer of [reviewMarkdownHighlight, reviewMarkdownConfidence]) layer.scrollTop = 0;
  reviewTypos = page.typos || [];
  reviewEnsembleSpans = page.ensemble_diff || [];
  reviewConfidenceSpans = page.confidence_spans || [];
  reviewDismissed = new Set();
  reviewNeedsReviewTouched = false;
  reviewAutoUnticked = false;
  reviewHadParts = confidenceRanges(reviewMarkdown.value, reviewConfidenceSpans).length > 0;
  if (typeDialogOpen()) closeTypeItIn();  // it pointed at the previous page's text
  reviewTypeTarget = null;
  // Pre-ticked from the engine's own verdict; unticked by the navigator once
  // every doubtful part is settled (or by the reviewer), so a fixed page
  // doesn't stay flagged forever. (Find & replace stays open across pages:
  // the same misreading tends to recur through a book.)
  reviewNeedsReviewCheckbox.checked = Boolean(page.needs_review);
  updateReviewHighlight();
  reviewStatus.textContent = "";

  verifyPanel.classList.add("hidden");
  verifyStatus.textContent = "";
  verifySuggestionHint.classList.toggle("hidden", !page.needs_review);

  if (page.ensemble_diff && page.ensemble_diff.length) {
    ensembleAgreementLabel.textContent =
      `${page.agreement_pct}% ensemble agreement (2 independent models)`;
    ensembleDiffEl.innerHTML = renderEnsembleSpans(page.ensemble_diff);
    ensemblePanel.classList.remove("hidden");
  } else {
    ensemblePanel.classList.add("hidden");
  }
  // A check this review has on that didn't run on this page - said here,
  // not just left out (it used to skip without a word when a key was missing).
  const notes = !saved && !check && Array.isArray(page.check_notes) ? page.check_notes : [];
  const notesEl = document.getElementById("review-check-notes");
  notesEl.textContent = notes.join(" ");
  notesEl.classList.toggle("hidden", !notes.length);
  setRevisitMode(saved && !check);
  setCheckMode(check);
}

// --- Going back to a page already saved ---
// Approving moves on for good, so a page approved by mistake was out of
// reach until the review ended (a tester's report). "Previous page" opens
// the last page saved before the one on screen - its scan and its text as
// stored - to look at or correct. The page waiting for approval waits,
// unsaved edits and all, and "Back" returns to it as it was left.
let reviewPendingPage = null;  // the page waiting for Approve/Skip, as the server sent it
let reviewRevisit = null;      // while a saved page is open: {docId, pageNumber, back}
const reviewPrevPageBtn = document.getElementById("review-prev-page-btn");
const reviewBackBtn = document.getElementById("review-back-btn");
const reviewSaveSavedBtn = document.getElementById("review-save-saved-btn");

// Swaps the action bar between reviewing (Skip, Cancel, Approve) and
// correcting a saved page (Back, Save changes); the second-model tools only
// work on the page waiting, so they step aside meanwhile.
function setRevisitMode(on) {
  reviewPanel.classList.toggle("is-revisiting", on);
  for (const el of [reviewApproveBtn, reviewSkipBtn, reviewCancelBtn, document.getElementById("verify-row")]) {
    el.classList.toggle("hidden", on);
  }
  document.getElementById("verify-model-hint").classList.toggle("hidden", on);
  // Only on the last page: saving it finishes the book, ready to hand on.
  reviewSendSecondBtn.classList.toggle("hidden", on || !(reviewTotalPages > 0 && reviewCurrentPage >= reviewTotalPages));
  reviewBackBtn.classList.toggle("hidden", !on);
  reviewSaveSavedBtn.classList.toggle("hidden", !on);
  reviewSaveSavedBtn.disabled = false;
  const note = document.getElementById("review-revisit-note");
  note.classList.toggle("hidden", !on);
  if (on) {
    reviewApproveBtn.disabled = true;
    reviewSkipBtn.disabled = true;
    reviewRetryBtn.classList.add("hidden");
    verifySuggestionHint.classList.add("hidden");
    ensemblePanel.classList.add("hidden");
    const waiting = reviewRevisit.back.page.page_number;
    note.textContent = `Page ${reviewRevisit.pageNumber} is already saved - correct it here and press ` +
      `Save changes. Page ${waiting} is waiting for you, just as you left it.`;
    reviewBackBtn.textContent = `Back to page ${waiting}`;
  }
  reviewPrevPageBtn.disabled = (on ? reviewRevisit.pageNumber : reviewCurrentPage) <= 1;
}

// True while Approve/Skip/Retry is in flight or has failed - the page waiting
// is then no longer the one the server is waiting on.
function reviewActionBusy() {
  return !reviewRevisit && reviewApproveBtn.disabled;
}

// Leaving a saved page with corrections not yet saved loses them - ask first.
function discardSavedPageEdits() {
  if (!reviewRevisit || !reviewRevisit.docId) return true;
  const unchanged = reviewMarkdown.value === reviewRevisit.loadedMarkdown &&
    reviewNeedsReviewCheckbox.checked === reviewRevisit.loadedNeedsReview;
  return unchanged || confirm(`Leave page ${reviewRevisit.pageNumber} without saving your changes to it?`);
}

async function openSavedPage() {
  if (!reviewSessionId || reviewActionBusy() || !discardSavedPageEdits()) return;
  const before = reviewRevisit ? reviewRevisit.pageNumber : reviewCurrentPage;
  const pending = reviewPendingPage;
  reviewPrevPageBtn.disabled = true;
  reviewApproveBtn.disabled = true;  // no approving the page waiting while it's being set aside
  reviewSkipBtn.disabled = true;
  try {
    const res = await fetch(`/api/review/${reviewSessionId}/saved-page?before=${before}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't open the previous page");
    if (reviewPendingPage !== pending || !reviewSessionId) return;  // the session moved on meanwhile
    if (!reviewRevisit) {
      // The page being reviewed, exactly as it is now - unsaved edits included.
      reviewRevisit = { back: {
        page: reviewPendingPage, value: reviewMarkdown.value, needsReview: reviewNeedsReviewCheckbox.checked,
        touched: reviewNeedsReviewTouched, auto: reviewAutoUnticked, dismissed: new Set(reviewDismissed),
        verifyShown: !verifyPanel.classList.contains("hidden"),  // a second opinion already asked for
      } };
    }
    reviewRevisit.docId = data.doc_id;
    reviewRevisit.pageNumber = data.page_number;
    showReviewPage({ ...data, confidence_spans: [], flagged_snippets: [], ensemble_diff: null, agreement_pct: null },
      { saved: true });
    // As the editor holds it (a textarea normalises line endings).
    reviewRevisit.loadedMarkdown = reviewMarkdown.value;
    reviewRevisit.loadedNeedsReview = reviewNeedsReviewCheckbox.checked;
    // ...and as stored, so saving can tell whether someone else (a second
    // reviewer, say) changed it meanwhile.
    reviewRevisit.serverMarkdown = data.markdown;
  } catch (err) {
    showToast(err.message);  // e.g. "Nothing before page 2 has been saved yet."
    reviewPrevPageBtn.disabled = (reviewRevisit ? reviewRevisit.pageNumber : reviewCurrentPage) <= 1;
    if (!reviewRevisit) {
      reviewApproveBtn.disabled = false;
      reviewSkipBtn.disabled = false;
    }
  }
}

function returnToWaitingPage() {
  const back = reviewRevisit && reviewRevisit.back;
  if (!back || !back.page) return;
  showReviewPage(back.page);
  // ...with the edits and settled parts it had.
  reviewMarkdown.value = back.value;
  reviewDismissed = back.dismissed;
  reviewNeedsReviewTouched = back.touched;
  reviewAutoUnticked = back.auto;
  reviewNeedsReviewCheckbox.checked = back.needsReview;
  // The second opinion's panel keeps its contents while hidden.
  verifyPanel.classList.toggle("hidden", !back.verifyShown);
  updateReviewHighlight();
}

async function saveSavedPage() {
  const { docId, pageNumber } = reviewRevisit;
  reviewSaveSavedBtn.disabled = true;
  try {
    const res = await fetch(`/api/documents/${docId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ markdown: reviewMarkdown.value, needs_review: reviewNeedsReviewCheckbox.checked,
        base_markdown: reviewRevisit.serverMarkdown }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't save the page");
    showToast(`Page ${pageNumber} saved`);
    returnToWaitingPage();
  } catch (err) {
    reviewStatus.textContent = `Error: ${err.message}`;
    reviewSaveSavedBtn.disabled = false;
  }
}

// In a second review it steps back through the book being checked instead.
reviewPrevPageBtn.addEventListener("click", () => (checkReview ? moveCheck(-1) : openSavedPage()));
reviewBackBtn.addEventListener("click", () => {
  if (discardSavedPageEdits()) returnToWaitingPage();
});
reviewSaveSavedBtn.addEventListener("click", saveSavedPage);

// Ends the session on screen: the form comes back, with a card saying how
// the review went and where to go next.
function endReviewSession({ state = "done", title, meta = "", book = null }) {
  stopReadAloud();
  if (typeDialogOpen()) closeTypeItIn();
  setReviewLoading("");
  reviewRevisit = null;
  reviewPendingPage = null;
  reviewPanel.classList.remove("is-revisiting");
  reviewPanel.classList.add("hidden");
  verifyPanel.classList.add("hidden");
  ensemblePanel.classList.add("hidden");
  reviewSessionId = null;
  setReviewControlsEnabled(true);
  setReviewFocus(false);
  const name = book ? book.source_filename : reviewFileName;
  uploadJob.finish({
    state, title, meta,
    actions: [
      ...(name ? [{ label: "Show in library", primary: true, onClick: () => showBookInLibrary(name) }] : []),
      // A finished book can go to someone else to double-check.
      ...(book && state === "done" ? [{ label: "Send for second review…", onClick: () => openSecondReviewDialog(book) }] : []),
      { label: "Add another file", onClick: resetUploadForm },
    ],
  });
  loadBooks();
  loadUnfinishedReviews();
  loadSecondReviews();
}

// The Approve / Skip / Retry request under way, if any - "Finish later"
// waits for it, so the page it brings in is the one kept for later.
let reviewInFlight = null;

async function reviewAction(path, body) {
  const request = runReviewAction(reviewSessionId, path, body);
  reviewInFlight = request;
  try {
    await request;
  } finally {
    if (reviewInFlight === request) reviewInFlight = null;
  }
}

// `sessionId`: the review this action belongs to - an answer arriving after
// that review has ended (Finish later, or another file started) is dropped.
async function runReviewAction(sessionId, path, body) {
  reviewApproveBtn.disabled = true;
  reviewSkipBtn.disabled = true;
  reviewSendSecondBtn.disabled = true;
  // The page on screen is being dealt with: going back to a saved page now
  // would later "return" to it with Approve live again. showReviewPage turns
  // this back on (via setRevisitMode) once the next page is in.
  reviewPrevPageBtn.disabled = true;
  reviewRetryBtn.classList.add("hidden");
  reviewStatus.textContent = "";
  const next = reviewCurrentPage + 1;
  const last = next > reviewTotalPages;
  setReviewLoading({
    approve: last ? `Saving page ${reviewCurrentPage}…` : `Page ${reviewCurrentPage} saved - reading page ${next} of ${reviewTotalPages}…`,
    skip: last ? "Finishing…" : `Page ${reviewCurrentPage} skipped - reading page ${next} of ${reviewTotalPages}…`,
    retry: `Trying page ${next} of ${reviewTotalPages} again…`,
  }[path] || "Working…");
  try {
    const res = await fetch(`/api/review/${sessionId}/${path}`, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await res.json();
    if (reviewSessionId !== sessionId) return;  // that review has ended meanwhile
    if (!res.ok) throw new Error(data.detail || "Request failed");
    renderConsole(data.log);
    if (data.done) {
      // The book as the library names it (it can differ from the file's name).
      const book = data.source_filename
        ? { source_filename: data.source_filename, total_pages: data.total_pages } : null;
      endReviewSession({
        title: `Review complete - ${reviewFileName || "the file"}`,
        meta: `${plural(data.total_saved, "page")} saved · ${data.category}`,
        book,
      });
      if (book && reviewThenSecond) openSecondReviewDialog(book);
    } else {
      showReviewPage(data.page);
    }
  } catch (err) {
    if (reviewSessionId !== sessionId) return;
    // The page on screen was already dealt with; what failed is reading the
    // next one - say so over the panes, with Try again right there.
    setReviewLoading(`Couldn't read page ${next}: ${err.message}`, { error: true });
    reviewStatus.textContent = `Error: ${err.message}`;
    reviewRetryBtn.classList.remove("hidden");
    reviewApproveBtn.disabled = true;
    reviewSkipBtn.disabled = true;
    reviewPrevPageBtn.disabled = true;  // until Try again brings the next page in
  }
}

reviewApproveBtn.addEventListener("click", () => {
  reviewAction("approve", { markdown: reviewMarkdown.value, needs_review: reviewNeedsReviewCheckbox.checked });
});
// "Approve & send for second review…" (last page only): the page is saved as
// Approve & Save does it, and the finished book goes to someone else to check.
let reviewThenSecond = false;
reviewSendSecondBtn.addEventListener("click", async () => {
  reviewThenSecond = true;
  try {
    await reviewAction("approve", { markdown: reviewMarkdown.value, needs_review: reviewNeedsReviewCheckbox.checked });
  } finally {
    reviewThenSecond = false;
  }
});
reviewSkipBtn.addEventListener("click", () => {
  reviewAction("skip", null);
});
reviewRetryBtn.addEventListener("click", () => {
  reviewAction("retry", null);
});
// "Finish later": approved pages are already saved; the page waiting for a
// decision is kept as it is on screen (edits and tick included), and the
// review is listed under Unfinished reviews at the top of Data Store.
reviewCancelBtn.addEventListener("click", async () => {
  if (!reviewSessionId) return;
  // An earlier, saved page is open with corrections not yet saved - say so.
  if (reviewRevisit && !discardSavedPageEdits()) return;
  if (reviewInFlight) {
    // The page just approved is being saved and the next one read: wait for
    // it, so that page - read and paid for - is what's kept for later.
    reviewCancelBtn.disabled = true;
    reviewCancelBtn.textContent = "Finishing…";
    try {
      await reviewInFlight;
    } finally {
      reviewCancelBtn.disabled = false;
      reviewCancelBtn.textContent = "Finish later";
    }
    if (!reviewSessionId) return;  // that was the last page - the review is complete
  }
  // After a failed read nothing is waiting on the server, so there's no
  // page of it to keep.
  const waiting = reviewRevisit ? reviewRevisit.back : null;
  const draft = reviewActionBusy() ? {}
    : waiting ? { markdown: waiting.value, needs_review: waiting.needsReview }
      : { markdown: reviewMarkdown.value, needs_review: reviewNeedsReviewCheckbox.checked };
  const pageNumber = reviewPendingPage ? reviewPendingPage.page_number : null;
  try {
    const res = await fetch(`/api/review/${reviewSessionId}/cancel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Request failed");
    renderConsole(data.log);
    endReviewSession({
      state: "info",
      title: `Saved for later - ${reviewFileName || "the file"}`,
      meta: `${plural(data.total_saved, "page")} saved` +
        (data.draft_kept && pageNumber ? `, and page ${pageNumber} kept as you left it` : "") +
        ". Carry on any time from Unfinished reviews at the top of this tab.",
    });
  } catch (err) {
    // Review sessions live only in the server's memory, so this is almost
    // always the server having restarted (deploy.sh re-run, Ctrl+C) or a
    // shared tunnel link that has since changed - "Failed to fetch" / "Unknown
    // review session" on their own don't tell anyone what to do next.
    endReviewSession({
      state: "error",
      title: "Review closed, but the server couldn't confirm it",
      meta: `${err.message} - it probably restarted. Every page you approved is already saved; ` +
        "carry on from Unfinished reviews at the top of this tab.",
    });
  }
});

// --- Unfinished reviews: every page-by-page review that was finished later
// (or just left) - carry on with one, or let it go. ---
const unfinishedCard = document.getElementById("unfinished-card");
const unfinishedList = document.getElementById("unfinished-list");

async function loadUnfinishedReviews() {
  let entries = [];
  try {
    const res = await fetch("/api/reviews/unfinished");
    if (res.ok) entries = await res.json();
  } catch {
    return;  // offline: keep whatever is shown
  }
  renderUnfinishedReviews(Array.isArray(entries) ? entries : []);
}

function renderUnfinishedReviews(entries) {
  unfinishedList.innerHTML = "";
  for (const entry of entries) {
    const item = document.createElement("li");
    item.className = "unfinished-item";
    const saved = entry.pages_saved ? `${entry.pages_saved} of ${entry.total_pages} saved` : "nothing saved yet";
    const kept = entry.has_draft ? ` · page ${entry.next_page} kept as you left it` : "";
    const when = entry.updated_at ? ` · ${formatShortDate(entry.updated_at)}` : "";
    // Still open somewhere - most often this browser before a reload, but it
    // could be someone else's window.
    const open = entry.open_now
      ? ` · open right now${entry.open_by ? ` by ${entry.open_by}` : ""} - Resume moves it here`
      : entry.user_name ? ` · by ${entry.user_name}` : "";
    item.innerHTML = `
      <div class="unfinished-text">
        <strong class="unfinished-name">${escapeHtml(entry.source_filename)}</strong>
        <span class="chunk-meta">Next: page ${entry.next_page} of ${entry.total_pages} · ${escapeHtml(saved)}` +
          `${escapeHtml(kept)} · ${escapeHtml(entry.model_name || "")}${escapeHtml(when)}${escapeHtml(open)}</span>
        <span class="field-error unfinished-error hidden" role="alert"></span>
      </div>
      <div class="unfinished-actions">
        <button type="button" class="btn-sm" data-action="resume">Resume</button>
        <button type="button" class="ghost btn-sm" data-action="discard">Discard…</button>
      </div>`;
    const resumeBtn = item.querySelector('[data-action="resume"]');
    const errorEl = item.querySelector(".unfinished-error");
    resumeBtn.addEventListener("click", async () => {
      // Taking over closes it wherever it's open: say so, in case that's
      // someone else at work on it (their key is never used either way).
      if (entry.open_now && !confirm(entry.open_by && entry.open_by !== (ACCOUNT.user && ACCOUNT.user.name)
        ? `${entry.open_by} has ${entry.source_filename} open right now. Take it over? They'll be told, and ` +
          "the pages they've approved stay saved - changes not yet saved on the page open there would be lost."
        : `${entry.source_filename} is open right now - in another window, or someone else may be ` +
          "working on it. Take it over here? Changes not yet saved on the page open there would be lost.")) return;
      resumeBtn.disabled = true;
      resumeBtn.textContent = "Resuming…";
      errorEl.classList.add("hidden");
      try {
        await resumeReview(null, entry.source_filename, entry);
      } catch (err) {
        // Kept on the item (a toast fades): e.g. the API key it needs isn't set.
        errorEl.textContent = `Couldn't resume: ${err.message}`;
        errorEl.classList.remove("hidden");
        resumeBtn.disabled = false;
        resumeBtn.textContent = "Resume";
      }
    });
    item.querySelector('[data-action="discard"]').addEventListener("click", async () => {
      const keeps = entry.pages_saved ? ` The ${plural(entry.pages_saved, "page")} already saved stay in the library.` : "";
      if (!confirm(`Stop reviewing ${entry.source_filename} for good?${keeps}`)) return;
      const res = await fetch("/api/reviews/discard", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_filename: entry.source_filename, total_pages: entry.total_pages }),
      });
      if (res.ok) showToast(`${entry.source_filename} removed from Unfinished reviews`);
      loadUnfinishedReviews();
      loadBooks();  // its book card no longer offers "Resume conversion"
    });
    unfinishedList.appendChild(item);
  }
  unfinishedCard.classList.toggle("hidden", !entries.length || Boolean(reviewSessionId) || Boolean(checkReview));
}

// "3 Dec, 14:05" - when an unfinished review was last worked on.
function formatShortDate(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

document.getElementById("slips-to-qna-link").addEventListener("click", (e) => {
  e.preventDefault();
  showTab("qna");
});

// --- Second review: a finished book handed to someone else to double-check
// before it's final (see backend/second_review.py). The first reviewer sends
// it from the review's last page, the finished-review card or the book's
// card; the app writes the email for their own email app (it sends none
// itself) and gives them the link. The second reviewer opens the link, or
// the book under Second reviews, and checks it on the review screen in
// "check mode": page by page, the scan beside the text, fixing small things
// and leaving comments - then approves it or sends it back. ---
const LS_REVIEWER_NAME = "ajandb_reviewer_name";  // the sender's "Your name or email", for next time
const LS_CHECKER_NAME = "ajandb_checker_name";    // the second reviewer's, likewise

function siteOrigin() {
  return typeof location !== "undefined" ? location.origin : "";
}

// Copies `text` - by selecting it, where the clipboard API isn't allowed
// (plain http, an old browser).
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const scratch = document.createElement("textarea");
    scratch.value = text;
    document.body.appendChild(scratch);
    if (typeof scratch.select === "function") scratch.select();
    if (typeof document.execCommand === "function") document.execCommand("copy");
    scratch.remove();
  }
}

function openMailto(url) {
  if (typeof location !== "undefined") location.href = url;
}

function showDialog(dialog) {
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.open = true;
}

function closeDialog(dialog) {
  if (typeof dialog.close === "function") dialog.close();
  else dialog.open = false;
}

const secondReviewDialog = document.getElementById("second-review-dialog");
const secondReviewEmailInput = document.getElementById("second-review-email");
const secondReviewFromInput = document.getElementById("second-review-from");
const secondReviewNoteInput = document.getElementById("second-review-note");
const secondReviewError = document.getElementById("second-review-error");
const secondReviewSendBtn = document.getElementById("second-review-send-btn");
const secondReviewCancelBtn = document.getElementById("second-review-cancel-btn");
const secondReviewCopyBtn = document.getElementById("second-review-copy-btn");
const secondReviewMailBtn = document.getElementById("second-review-mail-btn");
const secondReviewDoneBtn = document.getElementById("second-review-done-btn");
const checkFinishDialog = document.getElementById("check-finish-dialog");
let secondReviewBook = null;  // {source_filename, total_pages} the dialog is sending
const secondReviewToSelect = document.getElementById("second-review-to");
let secondReviewEditors = [];  // with accounts: who it can go to ({id, name, email}), not counting you

// With accounts, the second reviewer is one of the editors - anyone but you.
let secondReviewEditorsLoad = 0;  // the latest load: an earlier one answering late is dropped
async function loadSecondReviewEditors(again) {
  const load = ++secondReviewEditorsLoad;
  secondReviewToSelect.innerHTML = "";
  secondReviewEditors = [];
  secondReviewSendBtn.disabled = true;
  let editors = [];
  let failed = false;
  try {
    const res = await fetch("/api/editors");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    editors = (await res.json()).filter((e) => e.id !== ACCOUNT.user.id);
  } catch {
    failed = true;
  }
  if (load !== secondReviewEditorsLoad) return;
  secondReviewEditors = editors;
  if (failed) showSecondReviewError("Couldn't load the list of editors - close this and try again.");
  for (const editor of secondReviewEditors) {
    const option = document.createElement("option");
    option.value = String(editor.id);
    option.textContent = `${editor.name} (${editor.email})`;
    secondReviewToSelect.appendChild(option);
  }
  const previous = again && secondReviewEditors.find((e) => e.email === again.reviewer_email);
  if (previous) secondReviewToSelect.value = String(previous.id);
  document.getElementById("second-review-no-editors").classList.toggle("hidden", failed || secondReviewEditors.length > 0);
  secondReviewSendBtn.disabled = !secondReviewEditors.length;
}

// A dialog of this app's is open over the review screen: the keys belong
// to it, never to the page behind (Ctrl+Enter mustn't approve that page).
function secondReviewDialogsOpen() {
  return Boolean(secondReviewDialog.open || checkFinishDialog.open || usersDialog.open || passwordDialog.open);
}

// `again`: the second review it was sent back on - sent again, it goes to the
// same reviewer unless changed here.
function openSecondReviewDialog(book, { again = null } = {}) {
  secondReviewBook = { source_filename: book.source_filename, total_pages: book.total_pages };
  document.getElementById("second-review-title").textContent =
    again ? "Send it again for the second review" : "Send for a second review";
  document.getElementById("second-review-book").textContent = book.source_filename;
  secondReviewEmailInput.value = again ? again.reviewer_email : "";
  secondReviewFromInput.value = (storage && storage.getItem(LS_REVIEWER_NAME)) || (again && again.requested_by) || "";
  secondReviewNoteInput.value = "";
  secondReviewNoteInput.placeholder = again
    ? "e.g. Fixed the pages you commented on" : "e.g. Please look closely at pages 3 and 7";
  setSecondReviewSent(false);
  showSecondReviewError("");
  showDialog(secondReviewDialog);
  if (ACCOUNT.on) {
    loadSecondReviewEditors(again);
    (again ? secondReviewNoteInput : secondReviewToSelect).focus();
  } else {
    (again ? secondReviewNoteInput : secondReviewEmailInput).focus();
  }
}

// The form, or - once sent - how to let the second reviewer know.
function setSecondReviewSent(sent) {
  document.getElementById("second-review-fields").classList.toggle("hidden", sent);
  document.getElementById("second-review-sent").classList.toggle("hidden", !sent);
  secondReviewSendBtn.classList.toggle("hidden", sent);
  secondReviewCancelBtn.classList.toggle("hidden", sent);
  for (const el of [secondReviewCopyBtn, secondReviewMailBtn, secondReviewDoneBtn]) el.classList.toggle("hidden", !sent);
}

function showSecondReviewError(message) {
  secondReviewError.textContent = message;
  secondReviewError.classList.toggle("hidden", !message);
}

async function sendForSecondReview() {
  // With accounts: the editor picked, and you as yourself.
  const picked = ACCOUNT.on ? secondReviewEditors.find((e) => String(e.id) === secondReviewToSelect.value) : null;
  const email = picked ? picked.email : secondReviewEmailInput.value.trim();
  const from = ACCOUNT.on ? ACCOUNT.user.name : secondReviewFromInput.value.trim();
  const note = secondReviewNoteInput.value.trim();
  if (ACCOUNT.on && !picked) {
    showSecondReviewError("Pick who should do the second review.");
    return;
  }
  if (!email) {
    showSecondReviewError("Type the second reviewer's email.");
    secondReviewEmailInput.focus();
    return;
  }
  if (storage && !ACCOUNT.on) {
    if (from) storage.setItem(LS_REVIEWER_NAME, from);
    else storage.removeItem(LS_REVIEWER_NAME);
  }
  showSecondReviewError("");
  secondReviewSendBtn.disabled = true;
  secondReviewSendBtn.textContent = "Sending…";
  try {
    const res = await fetch("/api/second-reviews", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...secondReviewBook, reviewer_email: email, requested_by: from, note,
        ...(picked ? { reviewer_user_id: picked.id } : {}) }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't send it");
    const link = secondReviewLink(siteOrigin(), data.token);
    document.getElementById("second-review-sent-text").textContent =
      `Done - ${data.source_filename} now waits for ${picked ? picked.name : email} to approve it before it can be published. ` +
      "Let them know: open the ready-written email, or copy the link into a chat.";
    document.getElementById("second-review-link").value = link;
    secondReviewMailBtn.href = secondReviewEmail({ to: email, book: data.source_filename, link, note, from });
    setSecondReviewSent(true);
    loadBooks();
    loadSecondReviews();
  } catch (err) {
    showSecondReviewError(err.message);
  } finally {
    secondReviewSendBtn.disabled = false;
    secondReviewSendBtn.textContent = "Send";
  }
}

secondReviewSendBtn.addEventListener("click", sendForSecondReview);
for (const input of [secondReviewEmailInput, secondReviewFromInput]) {
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || secondReviewSendBtn.disabled) return;
    e.preventDefault();
    sendForSecondReview();
  });
}
secondReviewCancelBtn.addEventListener("click", () => closeDialog(secondReviewDialog));
secondReviewDoneBtn.addEventListener("click", () => closeDialog(secondReviewDialog));
secondReviewCopyBtn.addEventListener("click", async () => {
  await copyText(document.getElementById("second-review-link").value);
  showToast("Link copied");
});

// The first reviewer takes it back: publishing is unlocked again.
async function cancelSecondReview(request, onError = showToast) {
  if (!confirm(`Cancel the second review of ${request.source_filename}? ${request.reviewer_email} won't be able ` +
    "to check it any more, and it can be published without their approval.")) return;
  try {
    const res = await fetch(`/api/second-reviews/${encodeURIComponent(request.token)}/cancel`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't cancel it");
    showToast(`Second review of ${request.source_filename} cancelled`);
  } catch (err) {
    onError(err.message);
  }
  loadBooks();
  loadSecondReviews();
}

// Data Store's Second reviews: every book with a second reviewer, or sent
// back to be fixed.
const secondReviewsCard = document.getElementById("second-reviews-card");
const secondReviewsList = document.getElementById("second-reviews-list");

async function loadSecondReviews() {
  let entries = [];
  try {
    const res = await fetch("/api/second-reviews");
    if (res.ok) entries = await res.json();
  } catch {
    return;  // offline: keep whatever is shown
  }
  renderSecondReviews(Array.isArray(entries) ? entries : []);
}

function renderSecondReviews(entries) {
  secondReviewsList.innerHTML = "";
  for (const entry of entries) {
    const item = document.createElement("li");
    item.className = "unfinished-item";
    const waiting = entry.status === "waiting";
    const meta = waiting
      ? `With ${entry.reviewer_name || entry.reviewer_email}` + (entry.requested_by ? ` · from ${entry.requested_by}` : "") +
        ` · ${entry.round > 1 ? "sent again" : "sent"} ${formatShortDate(entry.sent_at || entry.created_at)}` +
        ` · ${entry.pages_checked} of ${plural(entry.pages_stored, "page")} checked`
      : `Sent back by ${entry.decided_by || entry.reviewer_email} · ${formatShortDate(entry.decided_at || entry.updated_at)}` +
        ` · ${plural(entry.comments, "comment")} to fix`;
    const note = waiting ? entry.note : entry.decision_note;
    item.innerHTML = `
      <div class="unfinished-text">
        <strong class="unfinished-name">${escapeHtml(entry.source_filename)}</strong>
        <span class="chunk-meta">${escapeHtml(meta)}</span>` +
        (note ? `<span class="second-review-note">“${escapeHtml(note)}”</span>` : "") + `
        <span class="field-error unfinished-error hidden" role="alert"></span>
      </div>
      <div class="unfinished-actions">` +
        (waiting
          ? (entry.can_check !== false
            ? `<button type="button" class="btn-sm" data-action="open" title="Check it page by page">Open</button>` : "") +
            `<button type="button" class="ghost btn-sm" data-action="copy">Copy link</button>`
          : `<button type="button" class="btn-sm" data-action="again">Send again…</button>
             <button type="button" class="ghost btn-sm" data-action="library">Show in library</button>`) +
        (entry.can_cancel !== false ? `<button type="button" class="ghost btn-sm" data-action="cancel">Cancel…</button>` : "") + `
      </div>`;
    const errorEl = item.querySelector(".unfinished-error");
    const on = (action, handler) => {
      const button = item.querySelector(`[data-action="${action}"]`);
      if (button) button.addEventListener("click", handler);
    };
    on("open", () => openCheck(entry.token));
    on("copy", async () => {
      await copyText(secondReviewLink(siteOrigin(), entry.token));
      showToast("Link copied");
    });
    on("again", () => openSecondReviewDialog(entry, { again: entry }));
    on("library", () => showBookInLibrary(entry.source_filename));
    on("cancel", () => cancelSecondReview(entry, (message) => {
      errorEl.textContent = message;
      errorEl.classList.remove("hidden");
    }));
    secondReviewsList.appendChild(item);
  }
  secondReviewsCard.classList.toggle("hidden", !entries.length || Boolean(reviewSessionId) || Boolean(checkReview));
}

// Check mode: the second reviewer's pass, on the review screen. One page at
// a time, the editor and its tools as in a review; what they change, their
// comment and the tick are saved as they move on (saveCheckPage).
const checkCommentRow = document.getElementById("check-comment-row");
const checkCommentInput = document.getElementById("check-comment-input");
const checkCloseBtn = document.getElementById("check-close-btn");
const checkNextBtn = document.getElementById("check-next-btn");
const checkFinishBtn = document.getElementById("check-finish-btn");
const checkDoneBtn = document.getElementById("check-done-btn");
const checkSendBackBtn = document.getElementById("check-send-back-btn");
const checkApproveBtn = document.getElementById("check-approve-btn");
// The second review on screen, or null: {token, info (as GET
// /api/second-reviews/{token} gave it), pages (each page's state), index (of
// the page shown), page (as the server sent it), serverMarkdown (its text as
// stored), loadedMarkdown (as the editor first held it)}.
let checkReview = null;
let checkBusy = false;  // a page being opened or saved

// Swaps the review screen's controls for a check's, or back. Going back,
// setRevisitMode and showReviewPage put a review's own controls right.
function setCheckMode(on) {
  reviewPanel.classList.toggle("is-checking", on);
  document.getElementById("review-session-label").textContent = on ? "Second review" : "Reviewing";
  for (const el of [checkCommentRow, checkCloseBtn, checkNextBtn, checkFinishBtn, checkDoneBtn]) {
    el.classList.toggle("hidden", !on);
  }
  // A review's own: the doubtful parts and their outlines (a saved page has
  // neither), and the tick-box (checking a page clears the flag).
  for (const el of [document.getElementById("review-part-nav"), document.getElementById("review-needs-review-label"),
    document.getElementById("review-legend"), reviewMarksBtn]) {
    el.classList.toggle("hidden", on);
  }
  if (!on) return;
  for (const el of [reviewApproveBtn, reviewSkipBtn, reviewRetryBtn, reviewCancelBtn, reviewSendSecondBtn,
    reviewBackBtn, reviewSaveSavedBtn, verifySuggestionHint, verifyPanel, ensemblePanel,
    document.getElementById("verify-row"), document.getElementById("verify-model-hint"),
    document.getElementById("review-engine-tag")]) {
    el.classList.add("hidden");
  }
}

function syncCheckButtons() {
  if (!checkReview) return;
  for (const el of [checkCloseBtn, checkFinishBtn, checkDoneBtn]) el.disabled = checkBusy;
  checkNextBtn.disabled = checkBusy || checkReview.index >= checkReview.pages.length - 1;
  reviewPrevPageBtn.disabled = checkBusy || checkReview.index <= 0;
  // Nothing typed while a page is saved or opened: it would be taken as saved.
  reviewMarkdown.readOnly = checkBusy;
  checkCommentInput.readOnly = checkBusy;
}

// Whether the page on screen has an edit or a comment not saved yet.
function checkPageChanged() {
  if (!checkReview || !checkReview.page) return false;
  const entry = checkReview.pages[checkReview.index];
  return reviewMarkdown.value !== checkReview.loadedMarkdown ||
    checkCommentInput.value.trim() !== (entry.comment || "");
}

// Closing the tab mid-check: the browser asks first if this page has
// something not saved yet (moving between pages saves it).
window.addEventListener("beforeunload", (e) => {
  if (!checkPageChanged()) return;
  e.preventDefault();
  e.returnValue = "";
});

// An Error with the HTTP status of the refusal it reports.
function httpError(res, message) {
  const error = new Error(message);
  error.status = res.status;
  return error;
}

// Whether a refusal means this second review can't go on here: approved,
// sent back or cancelled meanwhile (409 - not "someone else changed" it,
// which is about one page), or gone with its book (404).
function checkGone(err) {
  // 403: no longer yours to check (your role or admin tick changed meanwhile).
  return err.status === 404 || err.status === 403 ||
    (err.status === 409 && !/^Someone else changed/.test(err.message));
}

// Why a second review can't be checked any more.
function checkClosedText(info) {
  const by = info.decided_by || info.reviewer_email;
  if (info.status === "approved") {
    return `${by} approved it${info.decided_at ? ` on ${formatDay(info.decided_at)}` : ""} - there's nothing left to check.`;
  }
  if (info.status === "sent_back") {
    return `${by} sent it back to ${info.requested_by || "the first reviewer"} to fix. It comes back to ` +
      "Second reviews on Data Store when they send it again.";
  }
  return "Its second review was cancelled - there's nothing to check.";
}

// Opens a second review on the review screen - from its link, Second reviews
// or a book's card - at the first page not yet checked.
let checkOpening = null;  // the token being opened, against a double click

async function openCheck(token) {
  if (reviewSessionId) {
    showToast("Finish the review on screen first - or press Finish later and come back to it.");
    return;
  }
  if (uploadConverting) {
    showToast(`${uploadConverting} is still being converted - open the second review once it's done.`);
    return;
  }
  if (isViewer) {
    showToast("Second reviews are for editors - ask an admin if you should be doing this one.");
    return;
  }
  if (checkOpening === token) return;
  if (checkReview && checkReview.token === token) {
    // Already open (on Data Store): bring it into view.
    showTab("upload");
    reviewPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  if (checkReview) {
    // Another book's check: its page on screen saved, then it makes way.
    if (checkBusy || !(await saveCheckPage()) || !checkReview) return;
    leaveCheckScreen();
  }
  checkOpening = token;
  try {
    await loadCheck(token);
  } finally {
    checkOpening = null;
  }
}

async function loadCheck(token) {
  showTab("upload");
  uploadJob.start("Opening the second review…", "");
  // Nothing to show after all: the form and lists come back (another book's
  // check may have just made way).
  const notOpened = () => {
    setReviewFocus(false);
    loadUnfinishedReviews();
    loadSecondReviews();
  };
  let info;
  try {
    const res = await fetch(`/api/second-reviews/${encodeURIComponent(token)}`);
    info = await res.json();
    if (!res.ok) throw new Error(info.detail || "Couldn't open the second review");
  } catch (err) {
    notOpened();
    uploadJob.finish({ state: "error", title: "Couldn't open the second review", meta: err.message, actions: [] });
    return;
  }
  if (info.status !== "waiting" || !info.pages.length || info.can_check === false) {
    notOpened();
    uploadJob.finish({
      state: "info",
      title: `Second review of ${info.source_filename}`,
      meta: !info.pages.length ? "None of its pages are in the library any more."
        : info.status !== "waiting" ? checkClosedText(info)
          : `It was sent to ${info.reviewer_name || info.reviewer_email} - only they, or an admin, can check it.`,
      actions: [{ label: "Show in library", primary: true, onClick: () => showBookInLibrary(info.source_filename) }],
    });
    return;
  }
  checkReview = { token, info, pages: info.pages, index: -1, page: null };
  const first = info.pages.findIndex((p) => !p.checked);
  if (!(await showCheckPageAt(first >= 0 ? first : 0))) return;
  setReviewFocus(true);  // the form and the "Opening…" card make way
  reviewPanel.scrollIntoView({ behavior: "smooth", block: "start" });
}

// Brings page `index` (of checkReview.pages) up. False if it couldn't be
// opened - which, for the first page, ends the check.
async function showCheckPageAt(index) {
  const check = checkReview;
  const entry = check.pages[index];
  checkBusy = true;
  syncCheckButtons();
  if (check.page) setReviewLoading(`Opening page ${entry.page_number}…`);
  try {
    const res = await fetch(`/api/second-reviews/${encodeURIComponent(check.token)}/pages/${entry.page_number}`);
    const page = await res.json();
    if (!res.ok) throw httpError(res, page.detail || `Couldn't open page ${entry.page_number}`);
    if (checkReview !== check) return false;
    check.index = index;
    check.page = page;
    showReviewPage({ ...page, confidence_spans: [], flagged_snippets: [], ensemble_diff: null, agreement_pct: null },
      { check: true });
    check.serverMarkdown = page.markdown;
    check.loadedMarkdown = reviewMarkdown.value;  // a textarea normalises line endings
    checkCommentInput.value = page.comment || "";
    Object.assign(entry, { checked: page.checked, comment: page.comment, needs_review: page.needs_review,
      changed_since_check: page.changed_since_check });
    renderCheckHeader();
    return true;
  } catch (err) {
    if (checkReview !== check) return false;
    setReviewLoading("");
    if (!check.page) {
      endCheck({ state: "error", title: `Couldn't open the second review of ${check.info.source_filename}`, meta: err.message });
    } else if (checkGone(err)) {
      endCheck({ state: "info", title: `Second review of ${check.info.source_filename}`, meta: err.message });
    } else {
      showToast(err.message);
    }
    return false;
  } finally {
    checkBusy = false;
    syncCheckButtons();
  }
}

// The header and notes for the page on screen: how far the check has got,
// what the first reviewer asked, and this page's comment from last round.
function renderCheckHeader() {
  const { info, pages, index, page } = checkReview;
  const checked = pages.filter((p) => p.checked).length;
  document.getElementById("review-file-name").textContent = info.source_filename;
  document.getElementById("review-pages-bar").style.width =
    `${pages.length ? Math.round((checked / pages.length) * 100) : 0}%`;
  document.getElementById("review-pages-text").textContent = `${checked} of ${plural(pages.length, "page")} checked`;
  reviewProgress.textContent = `Page ${page.page_number} of ${info.total_pages}${pages[index].checked ? " · ✓ checked" : ""}`;
  if (page.changed_since_check) reviewProgress.textContent += " · changed since you checked it";
  const from = info.requested_by || "The first reviewer";
  const asked = info.note ? `${from}${info.round > 1 ? ", sending it again" : ""}: “${info.note}”`
    : info.round > 1 ? `${from} sent it again after fixing the pages you commented on.` : "";
  const note = document.getElementById("review-revisit-note");
  note.textContent = asked;
  note.classList.toggle("hidden", !asked);
  checkCommentInput.placeholder = `Comment for ${info.requested_by || "the first reviewer"} on this page - optional`;
  const previous = document.getElementById("check-previous-comment");
  previous.textContent = page.previous_comment ? `Your comment on this page last time: “${page.previous_comment}”` : "";
  previous.classList.toggle("hidden", !page.previous_comment);
  // Checking a page clears its "needs review" flag: the badge follows.
  reviewNeedsReviewCheckbox.checked = Boolean(page.needs_review);
  renderReviewBadges();
  syncCheckButtons();
}

// Saves the page on screen as the second reviewer left it - their edit,
// their comment and, given `checked`, its tick - if anything changed. False
// when it couldn't be (the reason is on screen).
async function saveCheckPage({ checked } = {}) {
  const check = checkReview;
  if (!check || !check.page) return true;
  const entry = check.pages[check.index];
  const text = reviewMarkdown.value;
  const edited = text !== check.loadedMarkdown;
  const comment = checkCommentInput.value.trim();
  const commented = comment !== (entry.comment || "");
  const ticked = checked !== undefined && checked !== Boolean(entry.checked);
  if (!edited && !commented && !ticked) return true;
  checkBusy = true;  // the editor and the comment can't change while this is saved
  syncCheckButtons();
  reviewStatus.textContent = "";
  try {
    const res = await fetch(`/api/second-reviews/${encodeURIComponent(check.token)}/pages/${check.page.page_number}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...(edited ? { markdown: text } : {}),
        // The text they looked at: an edit or a tick is refused if the page
        // has changed since - they'd be overwriting or vouching for text
        // they haven't seen.
        ...(edited || checked ? { base_markdown: check.serverMarkdown } : {}),
        ...(commented ? { comment } : {}),
        ...(checked !== undefined ? { checked } : {}),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw httpError(res, data.detail || "Couldn't save the page");
    if (checkReview !== check) return false;
    Object.assign(entry, { checked: data.checked, comment: data.comment, needs_review: data.needs_review,
      changed_since_check: data.changed_since_check });
    check.page = { ...check.page, ...data };
    check.serverMarkdown = data.markdown;
    check.loadedMarkdown = text;  // what was saved, as the editor held it
    renderCheckHeader();  // the tick and the badges, as saved
    return true;
  } catch (err) {
    if (checkReview !== check) return false;
    if (err.status === 409 && /^Someone else changed/.test(err.message)) {
      // Theirs, or stay with this page's text to copy it out first.
      if (confirm(`${err.message}\n\nOpen their version now? Your changes to this page will be lost - ` +
        "copy them first if you need them.")) {
        checkBusy = false;
        await showCheckPageAt(check.index);
      } else {
        reviewStatus.textContent = `Error: ${err.message}`;
      }
    } else if (checkGone(err)) {
      // Approved, sent back or cancelled meanwhile - from another window - or
      // the book deleted: there's nowhere left to save this page.
      endCheck({ state: "info", title: `Second review of ${check.info.source_filename}`, meta: err.message });
    } else {
      reviewStatus.textContent = `Error: ${err.message}`;
    }
    return false;
  } finally {
    checkBusy = false;
    if (checkReview === check) syncCheckButtons();
  }
}

async function moveCheck(step) {
  const check = checkReview;
  if (!check || checkBusy) return;
  const next = check.index + step;
  if (next < 0 || next >= check.pages.length) return;
  if (!(await saveCheckPage()) || checkReview !== check) return;
  await showCheckPageAt(next);
}

// "✓ Checked, next": the page ticked (and saved), then the next one still to
// check - or, when none is left, Finish.
async function checkPageDone() {
  const check = checkReview;
  if (!check || checkBusy) return;
  if (!(await saveCheckPage({ checked: true })) || checkReview !== check) return;
  const later = check.pages.findIndex((p, i) => i > check.index && !p.checked);
  const next = later >= 0 ? later : check.pages.findIndex((p) => !p.checked);
  if (next >= 0) {
    await showCheckPageAt(next);
    return;
  }
  renderCheckHeader();
  openCheckFinish();
}

checkDoneBtn.addEventListener("click", checkPageDone);
checkNextBtn.addEventListener("click", () => moveCheck(1));
checkFinishBtn.addEventListener("click", async () => {
  if (!checkReview || checkBusy || !(await saveCheckPage())) return;
  openCheckFinish();
});
checkCloseBtn.addEventListener("click", async () => {
  const check = checkReview;
  if (!check || checkBusy || !(await saveCheckPage()) || checkReview !== check) return;
  const checked = check.pages.filter((p) => p.checked).length;
  endCheck({
    state: "info",
    title: `Second review paused - ${check.info.source_filename}`,
    meta: `${checked} of ${plural(check.pages.length, "page")} checked. Carry on any time from Second reviews at ` +
      "the top of this tab.",
  });
});

function showCheckFinishError(message) {
  const el = document.getElementById("check-finish-error");
  el.textContent = message;
  el.classList.toggle("hidden", !message);
}

function openCheckFinish() {
  const { info, pages } = checkReview;
  const checked = pages.filter((p) => p.checked).length;
  const comments = pages.filter((p) => p.comment).length;
  document.getElementById("check-finish-summary").textContent =
    `${info.source_filename}: ${checked} of ${plural(pages.length, "page")} checked, ${plural(comments, "comment")}` +
    (info.missing_pages.length ? ` · not in the library: page ${info.missing_pages.join(", ")}` : "");
  document.getElementById("check-finish-to").textContent = info.requested_by || "the first reviewer";
  document.getElementById("check-finish-by").value =
    (storage && storage.getItem(LS_CHECKER_NAME)) || info.reviewer_email;
  document.getElementById("check-finish-note").value = "";
  showCheckFinishError("");
  checkSendBackBtn.disabled = false;
  checkApproveBtn.disabled = false;
  showDialog(checkFinishDialog);
}

// The verdict on the whole book: "approve", or "send-back" to the first
// reviewer with the comments.
async function decideCheck(decision) {
  const check = checkReview;
  if (!check) return;
  const { info, pages } = check;
  const to = info.requested_by || "the first reviewer";
  const unchecked = pages.filter((p) => !p.checked).length;
  const comments = pages.filter((p) => p.comment).length;
  const note = document.getElementById("check-finish-note").value.trim();
  const by = ACCOUNT.on ? ACCOUNT.user.name : document.getElementById("check-finish-by").value.trim();
  if (decision === "approve") {
    if (unchecked && !confirm(`${plural(unchecked, "page")} not checked yet. Approve ${info.source_filename} anyway?`)) return;
    if (comments && !confirm(`You left ${plural(comments, "comment")}. Approve anyway? To have ${to} fix ` +
      `${comments === 1 ? "it" : "them"} first, choose Send back.`)) return;
  } else if (!comments && !note) {
    showCheckFinishError(`Leave a comment on the pages to fix, or a note here, so ${to} knows what to change.`);
    return;
  }
  if (storage && by) storage.setItem(LS_CHECKER_NAME, by);
  checkSendBackBtn.disabled = true;
  checkApproveBtn.disabled = true;
  try {
    const res = await fetch(`/api/second-reviews/${encodeURIComponent(check.token)}/${decision}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decided_by: by, note }),
    });
    const data = await res.json();
    if (!res.ok) throw httpError(res, data.detail || "Couldn't finish the second review");
    closeDialog(checkFinishDialog);
    const approved = decision === "approve";
    // The first reviewer gave an email ("Malee <malee@example.com>", say):
    // offer the ready-written news, to that address.
    const tellTo = info.requested_by_email || emailIn(info.requested_by);
    const tell = tellTo ? secondReviewDecisionEmail({
      to: tellTo, book: info.source_filename, approved, by: data.decided_by, note,
      comments: data.comments, link: `${siteOrigin()}/#search`,
    }) : "";
    endCheck({
      state: approved ? "done" : "info",
      title: approved ? `Second review approved - ${info.source_filename}` : `Sent back - ${info.source_filename}`,
      meta: approved
        ? `Checked by ${data.decided_by}. It can be marked ready for publish and exported as the final Word file now.`
        : (data.comments
          ? `${plural(data.comments, "page")} with comments marked “needs review” for ${to}.`
          : `Your note goes to ${to}.`) + " It comes back to Second reviews when they send it again.",
      actions: [
        { label: "Show in library", primary: true, onClick: () => showBookInLibrary(info.source_filename) },
        ...(tell ? [{ label: `✉ Tell ${tellTo}`, onClick: () => openMailto(tell) }] : []),
      ],
    });
  } catch (err) {
    if (checkReview === check && checkGone(err)) {
      // Decided or cancelled in another window, or the book deleted.
      endCheck({ state: "info", title: `Second review of ${info.source_filename}`, meta: err.message });
      return;
    }
    showCheckFinishError(err.message);
    checkSendBackBtn.disabled = false;
    checkApproveBtn.disabled = false;
  }
}

checkApproveBtn.addEventListener("click", () => decideCheck("approve"));
checkSendBackBtn.addEventListener("click", () => decideCheck("send-back"));
document.getElementById("check-finish-keep-btn").addEventListener("click", () => closeDialog(checkFinishDialog));

// Takes the check off the review screen, leaving it as a review finds it.
function leaveCheckScreen() {
  stopReadAloud();
  if (typeDialogOpen()) closeTypeItIn();
  if (checkFinishDialog.open) closeDialog(checkFinishDialog);
  setReviewLoading("");
  checkReview = null;
  checkBusy = false;
  reviewMarkdown.readOnly = false;
  checkCommentInput.readOnly = false;
  checkCommentInput.value = "";
  reviewStatus.textContent = "";
  reviewPanel.classList.add("hidden");
  setCheckMode(false);
  for (const id of ["review-revisit-note", "check-previous-comment", "review-no-scan"]) {
    document.getElementById(id).classList.add("hidden");
  }
  reviewImage.classList.remove("hidden");
  reviewImageViewport.classList.remove("hidden");
}

// Closes the check: the review screen goes, the form comes back with a card
// saying how it ended.
function endCheck({ state = "info", title, meta = "", actions = null }) {
  const check = checkReview;
  leaveCheckScreen();
  setReviewFocus(false);
  const name = check ? check.info.source_filename : "";
  uploadJob.finish({
    state, title, meta,
    actions: actions || (name ? [{ label: "Show in library", primary: true, onClick: () => showBookInLibrary(name) }] : []),
  });
  loadBooks();
  loadUnfinishedReviews();
  loadSecondReviews();
}

// --- Search: every stored page, by keyword. A result shows where the page
// is and the matching excerpt, and opens the page itself in place. ---
const searchInput = document.getElementById("search-input");
const searchResultsEl = document.getElementById("search-results");
const searchSummary = document.getElementById("search-summary");

document.getElementById("search-btn").addEventListener("click", runSearch);
searchInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") runSearch();
  if (e.key === "Escape") clearSearch();
});
document.getElementById("search-clear-btn").addEventListener("click", () => {
  clearSearch();
  searchInput.focus();
});

function clearSearch() {
  searchInput.value = "";
  searchResultsEl.innerHTML = "";
  setSearchSummary("");
}

function setSearchSummary(text) {
  document.getElementById("search-summary-text").textContent = text;
  searchSummary.classList.toggle("hidden", !text);
}

async function runSearch() {
  const q = searchInput.value.trim();
  searchResultsEl.innerHTML = "";
  if (!q) {
    setSearchSummary("");
    return;
  }
  setSearchSummary("Searching…");
  let data;
  try {
    const res = await fetch(`/api/search?q=${encodeURIComponent(q)}`);
    data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Search failed");
  } catch (err) {
    setSearchSummary(`Search failed: ${err.message}`);
    return;
  }
  if (!data.length) {
    setSearchSummary(`No pages match “${q}”.`);
    searchResultsEl.innerHTML = `<li class="empty-state">Try other or fewer words.</li>`;
    return;
  }
  const books = new Set(data.map((doc) => doc.source_filename)).size;
  setSearchSummary(`${plural(data.length, "page")} in ${plural(books, "book")} match “${q}”` +
    (data.length >= 50 ? " - the 50 best are shown" : ""));
  data.forEach((doc) => searchResultsEl.appendChild(renderSearchResult(doc)));
}

function renderSearchResult(doc) {
  const li = document.createElement("li");
  li.className = "search-result";
  const confidence = confidenceText(doc.confidence);
  // doc.snippet is already-escaped HTML whose only markup is the <mark>
  // highlight tags db.search() adds itself - cleanSnippet only takes the
  // markdown symbols out of it. Every other field is escaped here.
  li.innerHTML =
    `<div class="result-head">` +
    `<span class="result-title">${escapeHtml(doc.source_filename)}</span>` +
    `<span class="result-meta">Page ${escapeHtml(doc.page_number)} of ${escapeHtml(doc.total_pages)}` +
    (doc.category ? ` · ${escapeHtml(doc.category)}` : "") +
    (confidence ? ` · ${escapeHtml(confidence)}` : "") + `</span>` +
    (doc.needs_review ? `<span class="badge badge-warn">Needs review</span>` : "") +
    `<button class="ghost btn-sm result-open-btn" type="button" aria-expanded="false">Open page</button>` +
    `</div>` +
    `<div class="result-snippet">${cleanSnippet(doc.snippet)}</div>` +
    `<div class="result-page hidden"></div>`;
  const openBtn = li.querySelector(".result-open-btn");
  const pageEl = li.querySelector(".result-page");
  let loaded = false;
  openBtn.addEventListener("click", async () => {
    if (!pageEl.classList.contains("hidden")) {
      pageEl.classList.add("hidden");
      openBtn.textContent = "Open page";
      openBtn.setAttribute("aria-expanded", "false");
      return;
    }
    if (!loaded) {
      openBtn.textContent = "Opening…";
      try {
        const res = await fetch(`/api/documents/${doc.id}`);
        const page = await res.json();
        if (!res.ok) throw new Error(page.detail || "Couldn't open the page");
        renderChunks(pageEl, [page]);  // with its Edit button, as in the library
        loaded = true;
      } catch (err) {
        pageEl.innerHTML = `<p class="status">Error: ${escapeHtml(err.message)}</p>`;
      }
    }
    pageEl.classList.remove("hidden");
    openBtn.textContent = "Hide page";
    openBtn.setAttribute("aria-expanded", "true");
  });
  return li;
}

// --- The library: every uploaded source file, grouped from its chunks (see
// db.list_books()'s docstring for how "one book" is identified), narrowed
// and ordered by the toolbar above it. Each card is built once per load and
// kept, so filtering never closes an open "View pages" or a half-typed label. ---
const booksListEl = document.getElementById("books-list");
const libraryFilterInput = document.getElementById("library-filter");
const librarySortSelect = document.getElementById("library-sort");
const LS_LIBRARY_SORT = "ajandb_library_sort";
let libraryBooks = [];
let libraryStatus = "all";
const bookCards = new Map();  // book id -> its card element

if (storage && storage.getItem(LS_LIBRARY_SORT)) librarySortSelect.value = storage.getItem(LS_LIBRARY_SORT);

async function loadBooks() {
  if (!libraryBooks.length) booksListEl.innerHTML = `<p class="hint loading-line">Loading…</p>`;
  try {
    const res = await fetch("/api/books");
    const books = await res.json();
    if (!res.ok) throw new Error(books.detail || "Couldn't load the library");
    libraryBooks = books;
    bookCards.clear();
    renderCategoryOptions(books);
    renderLibrary();
  } catch (err) {
    booksListEl.innerHTML = `<p class="status">Error: ${escapeHtml(err.message)}</p>`;
  }
}

// The counts on the status chips (and the header), from the books as they
// are now - cheap, so it runs after every change made inside a card.
function renderLibraryCounts() {
  const counts = bookStatusCounts(libraryBooks);
  for (const [status, count] of Object.entries(counts)) {
    document.getElementById(`library-count-${status}`).textContent = String(count);
  }
  document.getElementById("books-count").textContent = libraryBooks.length ? String(libraryBooks.length) : "";
}

// Re-filters and re-orders the list. Only on a toolbar change or a fresh
// load - never because of something done inside a card, which would make the
// card being worked on jump away (or vanish from a "Needs review" filter).
function renderLibrary() {
  renderLibraryCounts();
  document.getElementById("library-toolbar").classList.toggle("hidden", !libraryBooks.length);
  const emptyFilter = document.getElementById("library-empty");
  booksListEl.innerHTML = "";
  if (!libraryBooks.length) {
    booksListEl.innerHTML = `<p class="empty-state">No books yet - add one in <strong>Data Store</strong>.</p>`;
    emptyFilter.classList.add("hidden");
    return;
  }
  const filter = { text: libraryFilterInput.value, status: libraryStatus };
  const shown = sortBooks(libraryBooks, librarySortSelect.value).filter((book) => bookMatches(book, filter));
  for (const book of shown) {
    if (!bookCards.has(book.id)) bookCards.set(book.id, renderBookCard(book));
    booksListEl.appendChild(bookCards.get(book.id));
  }
  emptyFilter.classList.toggle("hidden", shown.length > 0);
}

function setLibraryStatus(status) {
  libraryStatus = status;
  for (const radio of document.querySelectorAll('input[name="library-status"]')) {
    radio.checked = radio.value === status;
  }
}

libraryFilterInput.addEventListener("input", renderLibrary);
libraryFilterInput.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  libraryFilterInput.value = "";
  renderLibrary();
});
for (const radio of document.querySelectorAll('input[name="library-status"]')) {
  radio.addEventListener("change", () => {
    libraryStatus = radio.value;
    renderLibrary();
  });
}
librarySortSelect.addEventListener("change", () => {
  if (storage) storage.setItem(LS_LIBRARY_SORT, librarySortSelect.value);
  renderLibrary();
});
document.getElementById("library-clear-filter-btn").addEventListener("click", () => {
  libraryFilterInput.value = "";
  setLibraryStatus("all");
  renderLibrary();
});

// From a finished upload or review: the library, narrowed to that book, with
// its card brought into view and briefly highlighted.
async function showBookInLibrary(name) {
  showTab("search");
  libraryFilterInput.value = name;
  setLibraryStatus("all");
  await loadBooks();
  const book = libraryBooks.find((b) => b.source_filename === name);
  const card = book && bookCards.get(book.id);
  if (!card) return;
  card.scrollIntoView({ behavior: "smooth", block: "center" });
  card.classList.remove("flash");
  void card.offsetWidth;  // restart the highlight animation
  card.classList.add("flash");
}

// "29 Nov 2026" in the reader's own locale, or "".
function formatDay(iso) {
  const date = iso ? new Date(iso) : null;
  return date && !Number.isNaN(date.getTime())
    ? date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";
}

// Why a book can't be exported to Word yet, or "" if it can - the same three
// checks main.py's export_book_docx enforces (it re-checks, since these counts
// are only as fresh as the last book-list refresh).
function docxExportBlocker(book) {
  if (book.pages_stored < book.total_pages) return "Some pages haven't been converted yet - resume the review first.";
  if (book.needs_review_count) return `${plural(book.needs_review_count, "page")} still need review - check and save them first.`;
  if (secondReviewBlocker(book.second_review)) return secondReviewBlocker(book.second_review);
  if (!book.ready_for_publish) return "Mark this book ready for publish first.";
  return "";
}

// "Mark ready for publish" waits for an open second review (unmarking never does).
function syncPublishButton(button, book) {
  const blocker = book.ready_for_publish ? "" : secondReviewBlocker(book.second_review);
  button.disabled = Boolean(blocker);
  button.title = blocker || (book.ready_for_publish && book.ready_by_name
    ? `Marked ready for publish by ${book.ready_by_name}${book.ready_at ? ` · ${formatShortDate(book.ready_at)}` : ""}` : "");
}

function syncDocxExportButton(button, book) {
  const blocker = docxExportBlocker(book);
  button.disabled = Boolean(blocker);
  button.title = blocker || "Download this book as a Word document";
  button.textContent = blocker ? "🔒 Word, final (.docx)" : "Word, final (.docx)";
}

// What still needs doing, as badges (being ready for publish shows on its
// own toggle button instead).
function bookBadgesHtml(book) {
  return (book.needs_review_count
    ? `<span class="badge badge-needs-review">${plural(book.needs_review_count, "page")} to review</span>` : "") +
    (book.reviewing_now
      ? `<span class="badge badge-info">Being reviewed by ${escapeHtml(book.reviewing_now)}</span>`
      : book.resumable
        ? `<span class="badge badge-resumable"${book.review_paused_by
          ? ` title="Last worked on by ${escapeHtml(book.review_paused_by)}"` : ""}>Incomplete` +
          `${book.review_paused_by ? ` · ${escapeHtml(book.review_paused_by)}` : ""}</span>`
        : "") +
    secondReviewBadgeHtml(book.second_review);
}

function publishButtonLabel(book) {
  return book.ready_for_publish ? "★ Ready for publish" : "☆ Mark ready for publish";
}

function renderBookCard(book) {
  const card = document.createElement("div");
  card.className = "book-card" + (book.needs_review_count ? " needs-review" : "");
  const second = book.second_review;
  const kind = fileKind(book.source_filename);
  const confidence = confidenceText(book.avg_confidence);
  const pagesText = book.pages_stored === book.total_pages
    ? plural(book.total_pages, "page")
    : `${book.pages_stored} of ${plural(book.total_pages, "page")} stored`;
  const added = formatDay(book.first_uploaded_at);

  // What it is and where it stands on the left, what to do with it on the
  // right; every way of getting a copy out is in one Export menu, and Delete
  // sits behind "More" rather than in reach of every stray click.
  card.innerHTML =
    `<div class="book-head">` +
    `<span class="file-badge file-badge-${escapeHtml(kind.ext || "file")}" title="${escapeHtml(kind.label)} file">` +
    `${escapeHtml(kind.ext.toUpperCase() || "FILE")}</span>` +
    `<div class="book-info">` +
    `<div class="book-title">${escapeHtml(book.source_filename)}</div>` +
    `<div class="chunk-meta book-meta">` +
    `<span>${escapeHtml(pagesText)}</span>` +
    (book.category ? `<span>${escapeHtml(book.category)}</span>` : "") +
    (confidence ? `<span>${escapeHtml(confidence)}</span>` : "") +
    (added ? `<span>Added ${escapeHtml(added)}</span>` : "") +
    (reviewersText(book.reviewed_by) ? `<span class="book-who">${escapeHtml(reviewersText(book.reviewed_by))}</span>` : "") +
    `<span class="book-badges">${bookBadgesHtml(book)}</span>` +
    `</div>` +
    `</div>` +
    `<div class="book-actions">` +
    (book.resumable
      ? `<button class="btn-sm resume-book-btn" type="button">▶ Resume conversion</button>` : "") +
    // Its second review: to check (anyone may be the second reviewer - there
    // are no accounts), or sent back to fix and send again.
    (second && second.status === "waiting" && second.can_check !== false
      ? `<button class="btn-sm open-check-btn" type="button" ` +
        `title="Sent to ${escapeHtml(second.reviewer_name || second.reviewer_email)} - check it page by page">Open second review</button>` : "") +
    (second && second.status === "sent_back"
      ? `<button class="btn-sm send-again-btn" type="button" ` +
        `title="Fixed the pages they commented on? Send it to ${escapeHtml(second.reviewer_name || second.reviewer_email)} again">Send again…</button>` : "") +
    `<button class="ghost btn-sm view-book-btn" type="button" aria-expanded="false">View pages</button>` +
    `<details class="menu export-menu">` +
    `<summary class="btn ghost btn-sm">Export</summary>` +
    `<div class="menu-items menu-right">` +
    `<a href="/api/books/${book.id}/export" download>Markdown (.md)</a>` +
    `<a href="/api/books/${book.id}/export/docx-draft" download ` +
    `title="Word copy of the book as it is now, marked DRAFT - available any time">Word draft (.docx)</a>` +
    `<button class="export-docx-btn" type="button">Word, final (.docx)</button>` +
    (book.has_original
      ? `<div class="menu-sep"></div>` +
        `<a href="/api/books/${book.id}/original" target="_blank" rel="noopener">View original file</a>` +
        `<a href="/api/books/${book.id}/original/export" download>Download original file</a>`
      : "") +
    `</div>` +
    `</details>` +
    `<button class="ghost btn-sm publish-toggle-btn${book.ready_for_publish ? " is-ready" : ""}" type="button" ` +
    `aria-pressed="${book.ready_for_publish ? "true" : "false"}">${publishButtonLabel(book)}</button>` +
    `<details class="menu more-menu">` +
    `<summary class="btn ghost btn-sm icon-btn" title="More actions" aria-label="More actions for ${escapeHtml(book.source_filename)}">` +
    `<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="4.5" cy="10" r="1.5"/><circle cx="10" cy="10" r="1.5"/><circle cx="15.5" cy="10" r="1.5"/></svg>` +
    `</summary>` +
    `<div class="menu-items menu-right">` +
    (secondReviewOpen(second)
      ? `<button class="copy-check-link-btn" type="button">Copy second review link</button>` +
        (second.can_cancel !== false ? `<button class="cancel-check-btn" type="button">Cancel second review…</button>` : "")
      : `<button class="send-second-btn" type="button"` +
        (book.resumable ? ` disabled title="Finish reviewing it page by page first"` : "") +
        `>Send for second review…</button>`) +
    `<div class="menu-sep"></div>` +
    `<button class="menu-danger delete-book-btn" type="button">Delete book…</button>` +
    `</div>` +
    `</details>` +
    `</div>` +
    `</div>` +
    `<div class="label-row">` +
    `<span class="label-chips">${renderLabelChips(book.labels)}</span>` +
    `<button class="ghost add-label-btn" type="button">+ Add label</button>` +
    `</div>` +
    `<div class="label-form hidden">` +
    `<select class="label-key-select">` +
    `<option value="publish date">Publish date</option>` +
    `<option value="media type">Media type</option>` +
    `<option value="content">Content</option>` +
    `<option value="author name or publisher name">Author/publisher name</option>` +
    `<option value="__custom__">+ New label...</option>` +
    `</select>` +
    `<input class="label-custom-key hidden" type="text" placeholder="Label name">` +
    `<select class="label-value-select hidden"></select>` +
    `<input class="label-value-text" type="text" placeholder="Value">` +
    `<button class="label-save-btn" type="button">Save</button>` +
    `<button class="ghost label-cancel-btn" type="button">Cancel</button>` +
    `</div>` +
    `<p class="status book-card-status"></p>` +
    `<div class="book-chunks hidden"></div>`;

  const viewBtn = card.querySelector(".view-book-btn");
  const chunksEl = card.querySelector(".book-chunks");
  const statusEl = card.querySelector(".book-card-status");
  const badgesEl = card.querySelector(".book-badges");
  viewBtn.addEventListener("click", async () => {
    if (!chunksEl.classList.contains("hidden")) {
      chunksEl.classList.add("hidden");
      viewBtn.textContent = "View pages";
      viewBtn.setAttribute("aria-expanded", "false");
      return;
    }
    viewBtn.textContent = "Loading…";
    try {
      const res = await fetch(`/api/books/${book.id}`);
      const data = await res.json();
      renderChunks(chunksEl, data.chunks, data.review_comments || {});
      chunksEl.classList.remove("hidden");
      viewBtn.textContent = "Hide pages";
      viewBtn.setAttribute("aria-expanded", "true");
    } catch (err) {
      chunksEl.innerHTML = `<p class="status">Error: ${escapeHtml(err.message)}</p>`;
      chunksEl.classList.remove("hidden");
      viewBtn.textContent = "View pages";
    }
  });

  const docxBtn = card.querySelector(".export-docx-btn");
  syncDocxExportButton(docxBtn, book);
  card.addEventListener("chunk-review-changed", (e) => {
    book.needs_review_count = Math.max(0, (book.needs_review_count || 0) + e.detail.delta);
    card.classList.toggle("needs-review", Boolean(book.needs_review_count));
    badgesEl.innerHTML = bookBadgesHtml(book);
    syncDocxExportButton(docxBtn, book);
    renderLibraryCounts();
  });
  docxBtn.addEventListener("click", async () => {
    // Fetched first rather than a plain download link, so a refusal (the
    // book changed since this list was loaded) shows as a message instead of
    // a downloaded error page.
    statusEl.textContent = "Preparing Word file...";
    const res = await fetch(`/api/books/${book.id}/export/docx`);
    if (!res.ok) {
      statusEl.textContent = (await res.json()).detail || "Export failed.";
      return;
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await res.blob());
    link.download = book.source_filename.replace(/\.[^.]+$/, "") + ".docx";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);  // revoking at once can cancel the download
    statusEl.textContent = "";
  });

  const publishBtn = card.querySelector(".publish-toggle-btn");
  publishBtn.addEventListener("click", async () => {
    const nextReady = !book.ready_for_publish;
    publishBtn.disabled = true;
    try {
      const res = await fetch(`/api/books/${book.id}/ready-for-publish`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ready: nextReady }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to update");
      book.ready_for_publish = data.ready_for_publish;
      publishBtn.textContent = publishButtonLabel(book);
      publishBtn.classList.toggle("is-ready", Boolean(book.ready_for_publish));
      publishBtn.setAttribute("aria-pressed", book.ready_for_publish ? "true" : "false");
      syncDocxExportButton(docxBtn, book);
      renderLibraryCounts();
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    } finally {
      syncPublishButton(publishBtn, book);
    }
  });
  syncPublishButton(publishBtn, book);

  // --- Its second review (see "Second review" further down) ---
  const openCheckBtn = card.querySelector(".open-check-btn");
  if (openCheckBtn && second) openCheckBtn.addEventListener("click", () => openCheck(second.token));
  const sendAgainBtn = card.querySelector(".send-again-btn");
  if (sendAgainBtn && second) {
    sendAgainBtn.addEventListener("click", () => openSecondReviewDialog(book, { again: second }));
  }
  const sendSecondBtn = card.querySelector(".send-second-btn");
  if (sendSecondBtn) sendSecondBtn.addEventListener("click", () => openSecondReviewDialog(book));
  const copyCheckLinkBtn = card.querySelector(".copy-check-link-btn");
  if (copyCheckLinkBtn && second) {
    copyCheckLinkBtn.addEventListener("click", async () => {
      await copyText(secondReviewLink(siteOrigin(), second.token));
      showToast("Link copied");
    });
  }
  const cancelCheckBtn = card.querySelector(".cancel-check-btn");
  if (cancelCheckBtn && second) {
    cancelCheckBtn.addEventListener("click", () => cancelSecondReview(second, (message) => {
      statusEl.textContent = `Error: ${message}`;
    }));
  }

  const deleteBtn = card.querySelector(".delete-book-btn");
  deleteBtn.addEventListener("click", async () => {
    if (!confirm(`Delete "${book.source_filename}" and all ${plural(book.total_pages, "page")}? This can't be undone.`)) {
      return;
    }
    deleteBtn.disabled = true;
    try {
      const res = await fetch(`/api/books/${book.id}`, { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to delete");
      card.remove();
      libraryBooks = libraryBooks.filter((b) => b.id !== book.id);
      bookCards.delete(book.id);
      renderLibraryCounts();
      renderCategoryOptions(libraryBooks);
      showToast(`Deleted ${book.source_filename}`);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
      deleteBtn.disabled = false;
    }
  });

  const resumeBtn = card.querySelector(".resume-book-btn");
  if (resumeBtn) {
    resumeBtn.addEventListener("click", async () => {
      resumeBtn.disabled = true;
      resumeBtn.textContent = "Resuming…";
      try {
        await resumeReview(book.id, book.source_filename);
      } catch (err) {
        statusEl.textContent = `Error: ${err.message}`;
        resumeBtn.disabled = false;
        resumeBtn.textContent = "▶ Resume conversion";
      }
    });
  }

  wireLabelControls(card, book, statusEl);

  return card;
}

const LABEL_VALUE_OPTIONS = {
  "media type": ["book", "audio", "video", "notes"],
  "content": ["dhamma talk", "QnA", "book by monk"],
};

function wireLabelControls(card, book, statusEl) {
  const chipsEl = card.querySelector(".label-chips");
  const addBtn = card.querySelector(".add-label-btn");
  const formEl = card.querySelector(".label-form");
  const keySelect = card.querySelector(".label-key-select");
  const customKeyInput = card.querySelector(".label-custom-key");
  const valueSelect = card.querySelector(".label-value-select");
  const valueText = card.querySelector(".label-value-text");
  const saveBtn = card.querySelector(".label-save-btn");
  const cancelBtn = card.querySelector(".label-cancel-btn");

  function resetForm() {
    keySelect.value = "publish date";
    customKeyInput.value = "";
    valueText.value = "";
    syncValueInput();
  }

  function syncValueInput() {
    const key = keySelect.value;
    customKeyInput.classList.toggle("hidden", key !== "__custom__");
    const options = LABEL_VALUE_OPTIONS[key];
    if (options) {
      valueSelect.innerHTML = options.map(o => `<option value="${escapeHtml(o)}">${escapeHtml(o)}</option>`).join("");
      valueSelect.classList.remove("hidden");
      valueText.classList.add("hidden");
    } else {
      valueSelect.classList.add("hidden");
      valueText.classList.remove("hidden");
      valueText.placeholder = key === "publish date" ? "dd:mm:yyyy" : "Value";
    }
  }

  keySelect.addEventListener("change", syncValueInput);
  syncValueInput();

  addBtn.addEventListener("click", () => {
    formEl.classList.toggle("hidden");
    if (!formEl.classList.contains("hidden")) resetForm();
  });

  cancelBtn.addEventListener("click", () => {
    formEl.classList.add("hidden");
  });

  saveBtn.addEventListener("click", async () => {
    const key = (keySelect.value === "__custom__" ? customKeyInput.value : keySelect.value).trim();
    const value = LABEL_VALUE_OPTIONS[keySelect.value] ? valueSelect.value : valueText.value.trim();
    if (!key) {
      statusEl.textContent = "Error: label name can't be empty";
      return;
    }
    saveBtn.disabled = true;
    try {
      const res = await fetch(`/api/books/${book.id}/labels`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, value }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to save label");
      book.labels = data.labels;
      chipsEl.innerHTML = renderLabelChips(book.labels);
      formEl.classList.add("hidden");
      showToast(`Label “${key}” saved`);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    } finally {
      saveBtn.disabled = false;
    }
  });

  chipsEl.addEventListener("click", async (e) => {
    const btn = e.target.closest(".label-remove-btn");
    if (!btn) return;
    const key = btn.dataset.key;
    btn.disabled = true;
    try {
      const res = await fetch(`/api/books/${book.id}/labels/${encodeURIComponent(key)}`, { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to remove label");
      book.labels = data.labels;
      chipsEl.innerHTML = renderLabelChips(book.labels);
      showToast(`Label “${key}” removed`);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });
}

document.getElementById("refresh-books-btn").addEventListener("click", loadBooks);
loadBooks();
loadUnfinishedReviews();
loadSecondReviews();

const outputModeCopyPasteRadio = document.getElementById("output-mode-copy-paste");
const outputModeGenerativeRadio = document.getElementById("output-mode-generative");
const generativeModeRow = document.getElementById("generative-mode-row");
const generativeModeHint = document.getElementById("generative-mode-hint");
const generativeModeRadios = document.querySelectorAll('input[name="generative-mode"]');
const chatInput = document.getElementById("chat-input");
const chatBtn = document.getElementById("chat-btn");
const chatProviderSelect = document.getElementById("chat-provider-select");
const chatModelSelect = document.getElementById("chat-model-select");
const chatModelCustom = document.getElementById("chat-model-custom");
const chatModelHint = document.getElementById("chat-model-hint");
const chatJob = makeJobView("chat");
let chatResultText = "";  // what Copy and Download give: the markdown, or a video's script
let chatResultFileName = "result.md";

const GENERATIVE_MODE_HINTS = {
  text: "Generates new material around the matching content - quoting it exactly, adding new connective narration around it.",
  flow: "Same as Text, but specifically links the same topic across different source books into one continuous flow.",
  image: "Generates one illustrative image inspired by the matching content, with OpenAI's image model - it always uses the OpenAI key (Anthropic has no image-generation API).",
  video: "Writes a short narration script, generates one image, and assembles a narrated vertical (TikTok-style) video - needs an Azure Speech key/region in the API Keys panel on top of a text-model key.",
};

function currentGenerativeMode() {
  const checked = document.querySelector('input[name="generative-mode"]:checked');
  return (checked && checked.value) || "text";
}

// What the footer offers follows what's being made: copy-paste calls no
// model at all, an image is always drawn by OpenAI's image model, and text,
// a cross-book flow or a video's script are written by the model picked
// here. The button says which it'll do.
function syncOutputModeUI() {
  const isGenerative = outputModeGenerativeRadio.checked;
  const mode = isGenerative ? currentGenerativeMode() : null;
  generativeModeRow.classList.toggle("hidden", !isGenerative);
  generativeModeHint.classList.toggle("hidden", !isGenerative);
  if (isGenerative) generativeModeHint.textContent = GENERATIVE_MODE_HINTS[mode] || "";
  document.getElementById("chat-model-field").classList.toggle("hidden", !isGenerative || mode === "image");
  const footerHint = document.getElementById("chat-footer-hint");
  footerHint.textContent = isGenerative ? "" : "No model is used - the matching passages are listed exactly as stored.";
  footerHint.classList.toggle("hidden", !footerHint.textContent);
  chatBtn.textContent = !isGenerative ? "Collect passages"
    : ({ image: "Create image", video: "Create video" }[mode] || "Generate");
}

outputModeCopyPasteRadio.addEventListener("change", syncOutputModeUI);
outputModeGenerativeRadio.addEventListener("change", syncOutputModeUI);
generativeModeRadios.forEach((r) => r.addEventListener("change", syncOutputModeUI));
syncOutputModeUI();

// --- The model that writes it: provider and model from the same catalog as
// the Data Store form, remembered per provider separately from that form's
// choice (reading pages and writing text can want different models). ---
const LS_TEXT_MODEL_PREFIX = "ajandb_text_model_";

function renderChatModelOptions() {
  const provider = chatProviderSelect.value || (modelCatalog.providers[0] || {}).id || "anthropic";
  const entries = modelCatalog.models[provider] || [];
  let remembered = storage ? storage.getItem(LS_TEXT_MODEL_PREFIX + provider) : null;
  if (remembered && isRetiringModel(remembered)) {
    storage.removeItem(LS_TEXT_MODEL_PREFIX + provider);
    remembered = null;
  }
  fillModelOptions(chatModelSelect, entries);
  if (remembered && entries.some((e) => e.id === remembered)) {
    chatModelSelect.value = remembered;
  } else if (remembered) {
    chatModelSelect.value = CUSTOM_MODEL;
    chatModelCustom.value = remembered;
  } else {
    chatModelSelect.value = modelCatalog.defaults[provider] || (entries[0] && entries[0].id) || CUSTOM_MODEL;
  }
  chatModelCustom.classList.toggle("hidden", chatModelSelect.value !== CUSTOM_MODEL);
  renderChatModelHint();
}

// The model id to send, or "" for the provider's default.
function chatModelId() {
  const chosen = chatModelSelect.value === CUSTOM_MODEL ? chatModelCustom.value : chatModelSelect.value;
  return (chosen || "").trim();
}

// The catalog's descriptions are about reading scanned pages, so only the
// price part of one ("$4 / $20") is shown here.
function renderChatModelHint() {
  if (chatModelSelect.value === CUSTOM_MODEL) {
    const typed = chatModelId();
    chatModelHint.textContent = isRetiringModel(typed)
      ? `${typed} is being shut down by its provider - pick a current model from the list.`
      : "Any model id the provider's API accepts - it's passed through unchanged.";
    return;
  }
  const entry = (modelCatalog.models[chatProviderSelect.value] || []).find((e) => e.id === chatModelSelect.value);
  const price = entry && /\$\d+(?:\.\d+)?\s*\/\s*\$\d+(?:\.\d+)?/.exec(entry.description || "");
  chatModelHint.textContent = price ? `${price[0]} per million tokens in / out.` : "";
}

function rememberChatModel() {
  if (!storage) return;
  const key = LS_TEXT_MODEL_PREFIX + (chatProviderSelect.value || "anthropic");
  const id = chatModelId();
  if (id) storage.setItem(key, id);
  else storage.removeItem(key);
}

chatProviderSelect.addEventListener("change", renderChatModelOptions);
chatModelSelect.addEventListener("change", () => {
  chatModelCustom.classList.toggle("hidden", chatModelSelect.value !== CUSTOM_MODEL);
  if (chatModelSelect.value === CUSTOM_MODEL) chatModelCustom.focus();
  rememberChatModel();
  renderChatModelHint();
});
chatModelCustom.addEventListener("input", () => {
  rememberChatModel();
  renderChatModelHint();
});

chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    chatBtn.click();
  }
});

// "patience with children" -> "patience-with-children.md"
function resultFileName(instruction, ext) {
  const slug = instruction.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "").slice(0, 60);
  return `${slug || "result"}.${ext}`;
}

function renderSources(sources) {
  const el = document.getElementById("chat-sources");
  el.innerHTML = sources.length
    ? `<p class="section-label">Sources</p><ul>${sources.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>`
    : "";
  el.classList.toggle("hidden", !sources.length);
}

document.getElementById("chat-copy-btn").addEventListener("click", async () => {
  await copyText(chatResultText);
  showToast("Copied");
});

document.getElementById("chat-download-btn").addEventListener("click", () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([chatResultText], { type: "text/markdown;charset=utf-8" }));
  link.download = chatResultFileName;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
});

chatBtn.addEventListener("click", async () => {
  const instruction = chatInput.value.trim();
  const status = document.getElementById("chat-status");
  const resultCard = document.getElementById("chat-result");
  const output = document.getElementById("chat-output");
  const imageResult = document.getElementById("chat-image-result");
  const imageEl = document.getElementById("chat-image-el");
  const imagePromptEl = document.getElementById("chat-image-prompt");
  const videoResult = document.getElementById("chat-video-result");
  const videoEl = document.getElementById("chat-video-el");
  const videoScriptEl = document.getElementById("chat-video-script");
  if (!instruction) {
    status.textContent = "Describe a topic first.";
    chatInput.focus();
    return;
  }

  const outputMode = outputModeGenerativeRadio.checked ? "generative" : "copy_paste";
  const generativeMode = outputMode === "generative" ? currentGenerativeMode() : null;
  const usesTextModel = outputMode === "generative" && generativeMode !== "image";
  const provider = chatProviderSelect.value;
  const model = usesTextModel ? chatModelId() : "";
  const writer = modelDisplayName(provider, model) || providerDisplayName(provider);

  resultCard.classList.add("hidden");
  output.classList.add("hidden");
  imageResult.classList.add("hidden");
  videoResult.classList.add("hidden");
  output.innerHTML = "";
  chatResultText = "";
  renderConsole([], "chat-console");
  status.textContent = "";
  chatBtn.disabled = true;
  chatJob.start(
    outputMode === "copy_paste" ? `Collecting passages about “${instruction}”`
      : ({ image: "Creating an image", video: "Creating a short video" }[generativeMode] || `Writing with ${writer}`),
    "Finding the matching pages…");

  try {
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        instruction, output_mode: outputMode, generative_mode: generativeMode, provider,
        ...(model ? { model } : {}),
        ...currentApiKeys(), ...currentAzureKeys(),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Generation failed");
    const jobId = data.job_id;

    while (true) {
      await new Promise((r) => setTimeout(r, 1000));
      const pollRes = await fetch(`/api/generate/${jobId}`);
      const pollData = await pollRes.json();
      if (!pollRes.ok) throw new Error(pollData.detail || "Generation failed");
      renderConsole(pollData.log, "chat-console");
      const latest = (pollData.log || []).slice(-1)[0];
      chatJob.update(pollData.log, latest ? latest.replace(/\.{3}$/, "…") : "");
      if (pollData.status === "processing") continue;

      const sources = pollData.sources || [];
      const took = chatJob.elapsed();
      chatJob.hide();
      const answeredBy = usesTextModel ? modelDisplayName(provider, pollData.model || model) || writer : "";
      document.getElementById("chat-result-title").textContent = outputMode === "copy_paste" ? "Matching passages"
        : ({ flow: "Linked across books", image: "Generated image", video: "Generated video" }[generativeMode] || "Generated text");
      document.getElementById("chat-result-meta").textContent = [
        sources.length ? `from ${plural(sources.length, "source")}` : "no matching sources",
        answeredBy ? `written by ${answeredBy}` : "",
        took,
      ].filter(Boolean).join(" · ");
      renderSources(sources);

      if (pollData.kind === "text") {
        chatResultText = pollData.markdown;
        chatResultFileName = resultFileName(instruction, "md");
        output.innerHTML = renderMarkdownBlocks(pollData.markdown);
        output.classList.remove("hidden");
      } else if (pollData.kind === "image") {
        imageEl.src = pollData.image_url;
        imagePromptEl.textContent = `Prompt: ${pollData.prompt}`;
        imageResult.classList.remove("hidden");
      } else if (pollData.kind === "video") {
        chatResultText = pollData.script;
        chatResultFileName = resultFileName(instruction, "txt");
        videoEl.src = pollData.video_url;
        videoScriptEl.textContent = pollData.script;
        videoResult.classList.remove("hidden");
      }
      document.getElementById("chat-result-actions").classList.toggle("hidden", !chatResultText);
      document.getElementById("chat-download-btn").textContent =
        pollData.kind === "video" ? "Download script" : "Download .md";
      resultCard.classList.remove("hidden");
      resultCard.scrollIntoView({ behavior: "smooth", block: "start" });
      break;
    }
  } catch (err) {
    chatJob.finish({ state: "error", title: "Couldn't create it", meta: err.message });
  } finally {
    chatBtn.disabled = false;
  }
});

// --- QnA: handwritten question slips (see backend/qna.py) ---
// Upload runs as a background job (same poll pattern as Data Store uploads);
// pages are saved one by one, so the document list is refreshed while it runs
// and early pages can be reviewed before the rest are finished.

const QNA_STATUS_LABELS = { pending: "⏳ waiting", review: "📝 to review", done: "✅ done", error: "⚠️ failed" };
const qnaPageSelect = document.getElementById("qna-page-select");
const qnaOnlyReview = document.getElementById("qna-only-review");
const qnaImage = document.getElementById("qna-image");
const qnaImageToggle = document.getElementById("qna-image-toggle");
const qnaFields = {
  text: document.getElementById("qna-text"),
  clean: document.getElementById("qna-clean"),
  fixes: document.getElementById("qna-fixes"),
  notes: document.getElementById("qna-notes"),
};
const qnaHighlights = {
  text: document.getElementById("qna-text-highlight"),
  clean: document.getElementById("qna-clean-highlight"),
};
const qnaLineNumbers = document.getElementById("qna-line-numbers");
let qnaDoc = null;          // the open document, with its pages
let qnaPageId = null;       // the page shown in the review panel
let qnaShowFullPage = false;
let qnaTypos = [];          // Thai spelling flags for the shown page (text + clean), from the backend

// Unsaved edits, by page id: {documentId, values: {text, clean, fixes, notes}}.
// Updated on every edit, so nothing that re-renders the review panel -
// moving between pages, toggling the image, a background job finishing and
// refreshing the document - can discard a correction that hasn't been saved
// yet. An entry is dropped as soon as the editor matches the saved page again.
const qnaDrafts = new Map();
const QNA_FIELD_NAMES = ["text", "clean", "fixes", "notes"];

function qnaSavedValues(page) {
  return Object.fromEntries(QNA_FIELD_NAMES.map((n) => [n, page[n] || ""]));
}

function qnaEditorValues() {
  return Object.fromEntries(QNA_FIELD_NAMES.map((n) => [n, qnaFields[n].value]));
}

function qnaSameValues(a, b) {
  return QNA_FIELD_NAMES.every((n) => a[n] === b[n]);
}

// Records (or clears) the shown page's draft from the editor's current contents.
function captureQnaDraft() {
  if (!qnaDoc || qnaPageId === null || qnaFields.text.disabled) return;
  const page = qnaDoc.pages.find((p) => p.id === qnaPageId);
  if (!page) return;
  const values = qnaEditorValues();
  const hadDraft = qnaDrafts.has(page.id);
  if (qnaSameValues(values, qnaSavedValues(page))) qnaDrafts.delete(page.id);
  else qnaDrafts.set(page.id, { documentId: qnaDoc.id, values });
  if (hadDraft !== qnaDrafts.has(page.id)) {
    renderQnaPageInfo(page);
    renderQnaPageOptions();
  }
}

function clearQnaDraftsForDocument(documentId) {
  for (const [pageId, draft] of qnaDrafts) {
    if (draft.documentId === documentId) qnaDrafts.delete(pageId);
  }
}

window.addEventListener("beforeunload", (e) => {
  if (!qnaDrafts.size) return;
  e.preventDefault();
  e.returnValue = "";  // asks "Leave site? Changes you made may not be saved."
});

function qnaVisiblePages() {
  if (!qnaDoc) return [];
  return qnaDoc.pages.filter((p) => !qnaOnlyReview.checked || p.status === "review" || p.id === qnaPageId);
}

async function loadQnaDocuments() {
  const list = document.getElementById("qna-documents");
  const resp = await fetch("/api/qna/documents");
  const docs = await resp.json();
  if (!docs.length) {
    list.innerHTML = '<p class="empty-state">No QnA documents yet - upload a PDF of scanned slips above.</p>';
    return;
  }
  list.innerHTML = "";
  for (const doc of docs) {
    const card = document.createElement("div");
    card.className = "book-card";
    const unfinished = doc.pending + doc.error;
    const donePct = doc.total_pages ? Math.round((doc.done / doc.total_pages) * 100) : 0;
    // Badge colours carry the meaning: amber = still to check, green = done,
    // red only for pages that actually failed. The bar shows how far the
    // checking has got.
    card.innerHTML = `
      <div class="book-head">
        <span class="file-badge file-badge-pdf" aria-hidden="true">PDF</span>
        <div class="book-info">
          <div class="book-title">${escapeHtml(doc.source_filename)}</div>
          <div class="chunk-meta book-meta">
            <span>${plural(doc.total_pages, "page")}</span>
            <span title="The model that read these slips">${escapeHtml(qnaReaderName(doc))}</span>
            <span class="doc-progress">
              <span class="progress progress-sm"><span class="progress-bar" style="width: ${donePct}%"></span></span>
              ${doc.done} of ${doc.total_pages} checked
            </span>
            ${doc.review ? `<span class="badge badge-warn">${doc.review} to review</span>` : ""}
            ${doc.pending ? `<span class="badge">${doc.pending} waiting</span>` : ""}
            ${doc.error ? `<span class="badge badge-danger">${doc.error} failed</span>` : ""}
          </div>
        </div>
        <div class="book-actions">
          <button type="button" class="btn-sm" data-action="open">${doc.review ? "Review" : "Open"}</button>
          <details class="menu">
            <summary class="btn ghost btn-sm">Export</summary>
            <div class="menu-items menu-right">
              <a href="/api/qna/documents/${doc.id}/export?format=csv" download>Spreadsheet (.csv)</a>
              <a href="/api/qna/documents/${doc.id}/export?format=docx" download>Word (.docx)</a>
            </div>
          </details>
          ${unfinished ? '<button type="button" class="ghost btn-sm" data-action="retry">Retry waiting/failed pages</button>' : ""}
          <details class="menu more-menu">
            <summary class="btn ghost btn-sm icon-btn" title="More actions" aria-label="More actions for ${escapeHtml(doc.source_filename)}">
              <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="4.5" cy="10" r="1.5"/><circle cx="10" cy="10" r="1.5"/><circle cx="15.5" cy="10" r="1.5"/></svg>
            </summary>
            <div class="menu-items menu-right">
              <button type="button" class="menu-danger" data-action="delete">Delete document…</button>
            </div>
          </details>
        </div>
      </div>`;
    card.querySelector('[data-action="open"]').addEventListener("click", () => openQnaDocument(doc.id));
    card.querySelector('[data-action="delete"]').addEventListener("click", async () => {
      if (!confirm(`Delete ${doc.source_filename} and all its transcriptions and reviews?`)) return;
      await fetch(`/api/qna/documents/${doc.id}`, { method: "DELETE" });
      clearQnaDraftsForDocument(doc.id);
      if (qnaDoc && qnaDoc.id === doc.id) {
        qnaDoc = null;
        document.getElementById("qna-review-panel").classList.add("hidden");
      }
      showToast(`Deleted ${doc.source_filename}`);
      loadQnaDocuments();
    });
    const retryBtn = card.querySelector('[data-action="retry"]');
    if (retryBtn) {
      retryBtn.addEventListener("click", async () => {
        retryBtn.disabled = true;  // the server also refuses a second job for one document
        // Read again by the model that read the rest of this document.
        const resp = await fetch(`/api/qna/documents/${doc.id}/transcribe`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(currentApiKeys()),
        });
        const body = await resp.json();
        if (!resp.ok) {
          document.getElementById("qna-status").textContent = body.detail || "Could not start.";
          retryBtn.disabled = false;
          return;
        }
        // already_running: this document's existing job is followed instead.
        if (!qnaPolledJobs.has(body.job_id)) pollQnaJob(body.job_id, doc.id, doc.source_filename, qnaReaderName(doc));
      });
    }
    list.appendChild(card);
  }
}

const qnaPolledJobs = new Set();  // job ids this tab is already polling
const qnaJob = makeJobView("qna");

async function pollQnaJob(jobId, documentId, name = "", reader = "") {
  qnaJob.start(name ? `Transcribing ${name}` : "Transcribing the slips",
    `${reader || "The model"} is reading the pages…`);
  document.getElementById("qna-status").textContent = "";
  qnaPolledJobs.add(jobId);
  try {
    for (;;) {
      const resp = await fetch(`/api/qna/jobs/${jobId}`);
      const body = await resp.json();
      if (!resp.ok) {
        qnaJob.finish({ state: "error", title: "Transcription failed", meta: body.detail || "" });
        break;
      }
      renderConsole(body.log, "qna-console");
      const read = (body.log || []).filter((line) => /^Page \d+:/.test(line)).length;
      qnaJob.update(body.log, read ? `${plural(read, "page")} read so far` : "");
      loadQnaDocuments();
      if (body.status !== "processing") {
        qnaJob.finish({
          state: body.failed && !body.succeeded ? "error" : "done",
          title: name ? `Transcribed ${name}` : "Transcription finished",
          meta: `${plural(body.succeeded, "page")} ready to check` +
            (body.failed ? ` · ${body.failed} failed - retry them from the document's card` : ""),
          actions: body.succeeded
            ? [{ label: "Start checking", primary: true, onClick: () => openQnaDocument(documentId) }] : [],
        });
        // A refresh, not a re-open: the page being edited keeps its unsaved text.
        if (qnaDoc && qnaDoc.id === documentId) openQnaDocument(documentId, qnaPageId, { refresh: true });
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
  } finally {
    qnaPolledJobs.delete(jobId);
  }
}

const qnaFileInput = document.getElementById("qna-file-input");
const qnaDropzone = setupDropzone({
  zone: document.getElementById("qna-dropzone"),
  input: qnaFileInput,
  badge: document.getElementById("qna-file-badge"),
  nameEl: document.getElementById("qna-file-name"),
  metaEl: document.getElementById("qna-file-meta"),
  clearBtn: document.getElementById("qna-file-clear-btn"),
  errorEl: document.getElementById("qna-file-error"),
  accept: ["pdf"],
  describe: (file) => `${formatBytes(file.size)} · every page is read by the model below`,
  onChange: () => {},
});

document.getElementById("qna-upload-btn").addEventListener("click", async () => {
  const file = qnaFileInput.files && qnaFileInput.files[0];
  const status = document.getElementById("qna-status");
  if (!file) {
    qnaDropzone.setError("Choose a PDF first - click the box above, or drag a file onto it.");
    return;
  }
  const formData = new FormData();
  formData.append("file", file);
  const provider = qnaProviderSelect.value || "anthropic";
  formData.append("provider", provider);
  if (qnaModelSelect.value) formData.append("model", qnaModelSelect.value);
  appendApiKeys(formData);
  const reader = modelDisplayName(provider, qnaModelSelect.value);
  const uploadBtn = document.getElementById("qna-upload-btn");
  uploadBtn.disabled = true;
  status.textContent = "";
  qnaJob.start(`Uploading ${file.name}`);
  try {
    const resp = await fetch("/api/qna/upload", { method: "POST", body: formData });
    const body = await resp.json();
    if (!resp.ok) {
      qnaJob.finish({ state: "error", title: `Couldn't upload ${file.name}`, meta: body.detail || "Upload failed." });
      return;
    }
    qnaFileInput.value = "";
    qnaDropzone.refresh();
    await pollQnaJob(body.job_id, body.document_id, file.name, reader);
  } finally {
    uploadBtn.disabled = false;
  }
});

// --- QnA's model picker: the same catalog as Data Store's, with its own
// remembered provider and model. No custom id: the slips need a model the
// catalog knows returns their structured fields. ---
const LS_QNA_PROVIDER = "ajandb_qna_provider";
const LS_QNA_MODEL_PREFIX = "ajandb_qna_model_";
const qnaProviderSelect = document.getElementById("qna-provider-select");
const qnaModelSelect = document.getElementById("qna-model-select");
const QNA_KEY_NAMES = { anthropic: "an Anthropic", openai: "an OpenAI", xai: "an xAI" };

function renderQnaProviderOptions() {
  const remembered = storage ? storage.getItem(LS_QNA_PROVIDER) : null;
  if (remembered) qnaProviderSelect.value = remembered;
  renderProviderOptions(qnaProviderSelect);  // keeps the remembered one if the catalog still has it
  renderQnaModelOptions();
}

function renderQnaModelOptions() {
  const provider = qnaProviderSelect.value || "anthropic";
  const entries = modelCatalog.models[provider] || [];
  qnaModelSelect.innerHTML = "";
  for (const entry of entries) {
    const option = document.createElement("option");
    option.value = entry.id;
    option.textContent = entry.label;
    qnaModelSelect.appendChild(option);
  }
  const remembered = storage ? storage.getItem(LS_QNA_MODEL_PREFIX + provider) : null;
  qnaModelSelect.value = entries.some((e) => e.id === remembered)
    ? remembered : (modelCatalog.defaults[provider] || (entries[0] && entries[0].id) || "");
  renderQnaModelHint();
}

// Under the picker: when to pick the chosen model, a note when it isn't one
// to read handwriting with, and which key it needs.
function renderQnaModelHint() {
  const provider = qnaProviderSelect.value || "anthropic";
  const entries = modelCatalog.models[provider] || [];
  const entry = entries.find((e) => e.id === qnaModelSelect.value);
  document.getElementById("qna-model-hint").textContent = entry && entry.description ? entry.description : "";
  const strong = entries.filter((e) => e.handwriting);
  const weak = Boolean(entry) && strong.length > 0 && !entry.handwriting;
  const note = document.getElementById("qna-handwriting-note");
  note.textContent = weak
    ? `For handwritten slips, pick ${strong.map((e) => modelDisplayName(provider, e.id)).join(" or ")} - ` +
      "other models may misread the handwriting."
    : "";
  note.classList.toggle("hidden", !weak);
  document.getElementById("qna-file-hint").innerHTML =
    `Needs ${QNA_KEY_NAMES[provider] || "an"} key (<strong>API keys</strong>, top right, or the server's own).`;
}

qnaProviderSelect.addEventListener("change", () => {
  if (storage) storage.setItem(LS_QNA_PROVIDER, qnaProviderSelect.value);
  renderQnaModelOptions();
});
qnaModelSelect.addEventListener("change", () => {
  if (storage) storage.setItem(LS_QNA_MODEL_PREFIX + (qnaProviderSelect.value || "anthropic"), qnaModelSelect.value);
  renderQnaModelHint();
});

// The model that read a QnA document - documents from before the picker
// were all read by Claude Opus 5.5.
function qnaReaderName(doc) {
  const provider = doc.provider || "anthropic";
  return modelDisplayName(provider, doc.model || modelCatalog.defaults[provider] || "claude-opus-5-5");
}

document.getElementById("qna-refresh-btn").addEventListener("click", loadQnaDocuments);
document.querySelector('.tab-btn[data-tab="qna"]').addEventListener("click", loadQnaDocuments);

// `refresh`: re-fetch the open document's page list (a background job just
// finished) without disturbing the review panel - no scroll, and the page
// being edited keeps its cursor and unsaved text.
async function openQnaDocument(documentId, pageId = null, { refresh = false } = {}) {
  const resp = await fetch(`/api/qna/documents/${documentId}`);
  if (!resp.ok) return;
  const fetched = await resp.json();
  if (refresh && qnaDoc && qnaDoc.id === documentId && qnaPageId === pageId && qnaDrafts.has(pageId)) {
    qnaDoc = fetched;
    const page = qnaDoc.pages.find((p) => p.id === pageId);
    if (page) {
      renderQnaPageInfo(page);
      renderQnaPageOptions();
      return;
    }
  }
  qnaDoc = fetched;
  document.getElementById("qna-doc-title").textContent = qnaDoc.source_filename;
  document.getElementById("qna-review-panel").classList.remove("hidden");
  const visible = qnaVisiblePages();
  const start = qnaDoc.pages.find((p) => p.id === pageId) || visible[0] || qnaDoc.pages[0];
  showQnaPage(start.id);
  if (!refresh) document.getElementById("qna-review-panel").scrollIntoView({ behavior: "smooth" });
}

function renderQnaPageOptions() {
  qnaPageSelect.innerHTML = "";
  for (const p of qnaVisiblePages()) {
    const option = document.createElement("option");
    option.value = p.id;
    const extra = p.status === "review" ? ` · ${p.confidence} confidence · ${p.unsure} unsure` : "";
    const unsaved = qnaDrafts.has(p.id) ? " · ✏️ unsaved" : "";
    option.textContent = `Page ${p.page_number} · ${QNA_STATUS_LABELS[p.status]}${extra}${unsaved}`;
    option.selected = p.id === qnaPageId;
    qnaPageSelect.appendChild(option);
  }
  renderQnaProgress();
}

// "1 of 3 pages checked" in the panel's header, from the open document.
function renderQnaProgress() {
  if (!qnaDoc) return;
  const total = qnaDoc.pages.length;
  const done = qnaDoc.pages.filter((p) => p.status === "done").length;
  document.getElementById("qna-done-bar").style.width = `${total ? Math.round((done / total) * 100) : 0}%`;
  document.getElementById("qna-done-text").textContent = `${done} of ${plural(total, "page")} checked`;
}

// Ctrl+Enter anywhere in the panel: mark this page done and go to the next.
document.getElementById("qna-review-panel").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  const doneBtn = document.getElementById("qna-done-btn");
  if (!doneBtn.disabled) doneBtn.click();
});

// Same highlight-overlay editor as the Data Store review (see
// updateReviewHighlight): red wavy underlines on Thai words the dictionary
// doesn't know, clickable for suggestions, plus Claude's ⟦unsure⟧ words in
// yellow. Re-rendered from the textarea's current value on every keystroke,
// so a fixed word's underline disappears as soon as it no longer matches.
function renderQnaHighlights() {
  for (const name of ["text", "clean"]) {
    const value = qnaFields[name].value;
    const groups = [
      { snippets: value.match(/⟦.+?⟧/g) || [], className: "qna-unsure" },
      { snippets: qnaTypos.map((t) => t.word).filter((w) => value.includes(w)), className: "typo" },
    ];
    qnaHighlights[name].innerHTML = renderHighlightedMarkdown(value, groups) + "\n";
    qnaHighlights[name].scrollTop = qnaFields[name].scrollTop;
    qnaHighlights[name].scrollLeft = qnaFields[name].scrollLeft;
  }
  const lineCount = qnaFields.text.value.split("\n").length;
  qnaLineNumbers.textContent = Array.from({ length: lineCount }, (_, i) => i + 1).join("\n");
  qnaLineNumbers.scrollTop = qnaFields.text.scrollTop;
  hideSpellcheckMenu();
}

async function loadQnaTypos(pageId) {
  const resp = await fetch(`/api/qna/pages/${pageId}`);
  if (!resp.ok || pageId !== qnaPageId) return;  // moved on to another page meanwhile
  qnaTypos = (await resp.json()).typos || [];
  renderQnaHighlights();
}

function renderQnaImage() {
  const page = qnaDoc && qnaDoc.pages.find((p) => p.id === qnaPageId);
  if (!page) return;
  qnaImage.src = `/api/qna/images/${qnaDoc.id}/${page.page_number}?kind=${qnaShowFullPage ? "full" : "crop"}`;
}

function renderQnaPageInfo(page) {
  const info = {
    pending: "Not transcribed yet - it's still running, or use 'Retry waiting/failed pages'.",
    error: `Transcription failed: ${page.error || "unknown error"} - use 'Retry waiting/failed pages'.`,
    review: `To review · ${page.confidence} confidence · ${page.unsure} unsure word(s)`,
    done: `Done${page.reviewed_at ? ` · checked ${new Date(page.reviewed_at).toLocaleString()}` : ""}`,
  }[page.status];
  const unsaved = qnaDrafts.has(page.id) ? " · ✏️ unsaved changes" : "";
  document.getElementById("qna-page-info").textContent =
    `Page ${page.page_number} of ${qnaDoc.total_pages} · ${info}${unsaved}`;
}

// Loads `pageId` into the review panel - its unsaved draft if it has one,
// otherwise its saved text.
function showQnaPage(pageId) {
  qnaPageId = pageId;
  const page = qnaDoc.pages.find((p) => p.id === pageId);
  renderQnaImage();
  const editable = page.status !== "pending" && page.status !== "error";
  const draft = editable ? qnaDrafts.get(page.id) : null;
  const values = draft ? draft.values : qnaSavedValues(page);
  for (const [name, el] of Object.entries(qnaFields)) {
    el.value = values[name];
    el.disabled = !editable;
  }
  renderQnaPageInfo(page);
  document.getElementById("qna-done-btn").disabled = qnaFields.text.disabled;
  document.getElementById("qna-save-btn").disabled = qnaFields.text.disabled;
  document.getElementById("qna-save-status").textContent = "";
  qnaTypos = [];
  renderQnaHighlights();
  renderQnaPageOptions();
  if (!qnaFields.text.disabled) loadQnaTypos(pageId);
}

function moveQnaPage(step) {
  const visible = qnaVisiblePages();
  const index = visible.findIndex((p) => p.id === qnaPageId);
  const next = visible[index + step];
  if (next) showQnaPage(next.id);
}

async function saveQnaPage(status) {
  const saveStatus = document.getElementById("qna-save-status");
  const pageId = qnaPageId;
  const resp = await fetch(`/api/qna/pages/${pageId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...qnaEditorValues(), status }),
  });
  const body = await resp.json();
  if (!resp.ok) {
    saveStatus.textContent = body.detail || "Save failed.";  // the draft is kept
    return false;
  }
  qnaDoc.pages = qnaDoc.pages.map((p) => (p.id === body.id ? body : p));
  // Drop the draft only if it's exactly what was just saved - anything typed
  // while the request was in flight stays a draft.
  const draft = qnaDrafts.get(body.id);
  if (draft && qnaSameValues(draft.values, qnaSavedValues(body))) qnaDrafts.delete(body.id);
  if (qnaPageId === pageId) {
    qnaTypos = body.typos || [];
    renderQnaHighlights();
    renderQnaPageInfo(body);
    renderQnaPageOptions();
    saveStatus.textContent = "Saved.";
  }
  loadQnaDocuments();
  return true;
}

for (const name of QNA_FIELD_NAMES) {
  qnaFields[name].addEventListener("input", captureQnaDraft);
}
for (const name of ["text", "clean"]) {
  qnaFields[name].addEventListener("input", renderQnaHighlights);
  qnaFields[name].addEventListener("scroll", () => {
    qnaHighlights[name].scrollTop = qnaFields[name].scrollTop;
    qnaHighlights[name].scrollLeft = qnaFields[name].scrollLeft;
    if (name === "text") qnaLineNumbers.scrollTop = qnaFields.text.scrollTop;
    hideSpellcheckMenu();
  });
  qnaHighlights[name].addEventListener("click", (e) => {
    const markEl = e.target.closest("mark.typo");
    const typoEntry = markEl && qnaTypos.find((t) => t.word === markEl.textContent);
    if (!typoEntry) return;
    // Fix the word in both editors - the clean paragraph repeats the same text.
    showSpellcheckMenu(markEl, typoEntry, (suggestion) => {
      for (const field of [qnaFields.text, qnaFields.clean]) {
        field.value = field.value.split(typoEntry.word).join(suggestion);
      }
      captureQnaDraft();  // a programmatic edit fires no input event
      renderQnaHighlights();
    });
  });
}
qnaPageSelect.addEventListener("change", () => showQnaPage(Number(qnaPageSelect.value)));
qnaOnlyReview.addEventListener("change", renderQnaPageOptions);
document.getElementById("qna-prev-btn").addEventListener("click", () => moveQnaPage(-1));
document.getElementById("qna-next-btn").addEventListener("click", () => moveQnaPage(1));
qnaImageToggle.addEventListener("click", () => {
  qnaShowFullPage = !qnaShowFullPage;
  qnaImageToggle.textContent = qnaShowFullPage ? "Show handwriting only" : "Show full page";
  renderQnaImage();  // only the image changes - the editor keeps whatever is being typed
});
document.getElementById("qna-save-btn").addEventListener("click", () => saveQnaPage("review"));
document.getElementById("qna-done-btn").addEventListener("click", async () => {
  const before = qnaVisiblePages();
  const index = before.findIndex((p) => p.id === qnaPageId);
  if (!(await saveQnaPage("done"))) return;
  // With "only pages still to review" on, the page just finished drops out of
  // the list, so the next one is whatever now sits at the same position.
  const next = before.slice(index + 1).find((p) => !qnaOnlyReview.checked || p.status === "review");
  if (next) showQnaPage(next.id);
  else {
    showQnaPage(qnaPageId);
    document.getElementById("qna-save-status").textContent = "Saved - no more pages to review.";
  }
});

// --- Accounts (see backend/accounts.py): who's signed in, in the header's
// menu; changing your own password; and, for an admin, Manage users -
// adding people (each gets a one-time password to pass on), their role,
// resets and turning an account off. Before accounts are set up the header
// offers to set them up instead. ---
const userMenu = document.getElementById("user-menu");
const usersDialog = document.getElementById("users-dialog");
const usersList = document.getElementById("users-list");
const passwordDialog = document.getElementById("password-dialog");
const manageUsersBtn = document.getElementById("manage-users-btn");

userMenu.classList.toggle("hidden", !ACCOUNT.on);
// Only where the website makes the first admin (an install without a site
// password); on a server it's done from the terminal (backend/make_admin.py).
document.getElementById("setup-accounts-link").classList.toggle("hidden",
  ACCOUNT.on || document.body.dataset.setup !== "web");
if (ACCOUNT.on) {
  const { user } = ACCOUNT;
  document.getElementById("user-initial").textContent = (user.name.trim().charAt(0) || "?").toUpperCase();
  document.getElementById("user-menu-name").textContent = user.name.split(" ")[0];
  document.getElementById("user-menu-fullname").textContent = user.name;
  document.getElementById("user-menu-email").textContent = user.email;
  document.getElementById("user-menu-role").textContent = roleText(user);
  manageUsersBtn.classList.toggle("hidden", !user.is_admin);
}

document.getElementById("sign-out-btn").addEventListener("click", async () => {
  try {
    await fetch("/logout", { method: "POST" });
  } catch {
    // Offline: the sign-in page still comes up, and the session ends with its month.
  }
  if (typeof location !== "undefined") location.href = "/login";
});

// Changing your own password: every other browser you're signed in on is
// signed out.
function showPasswordError(message) {
  const el = document.getElementById("password-error");
  el.textContent = message;
  el.classList.toggle("hidden", !message);
}

document.getElementById("change-password-btn").addEventListener("click", () => {
  for (const id of ["current-password", "new-password", "new-password2"]) document.getElementById(id).value = "";
  showPasswordError("");
  showDialog(passwordDialog);
  document.getElementById("current-password").focus();
});
document.getElementById("password-cancel-btn").addEventListener("click", () => closeDialog(passwordDialog));
document.getElementById("password-save-btn").addEventListener("click", async () => {
  const saveBtn = document.getElementById("password-save-btn");
  const current = document.getElementById("current-password").value;
  const next = document.getElementById("new-password").value;
  if (next !== document.getElementById("new-password2").value) {
    showPasswordError("The two new passwords don't match - type them again.");
    return;
  }
  saveBtn.disabled = true;
  showPasswordError("");
  try {
    const res = await fetch("/api/me/password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_password: current, new_password: next }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't change your password");
    closeDialog(passwordDialog);
    showToast("Password changed - any other browser you were signed in on is signed out");
  } catch (err) {
    showPasswordError(err.message);
  } finally {
    saveBtn.disabled = false;
  }
});

// Manage users (admins).
function showUsersError(message) {
  const el = document.getElementById("users-error");
  el.textContent = message;
  el.classList.toggle("hidden", !message);
}

function showOneTimePassword(text, password) {
  document.getElementById("one-time-password-text").textContent = text;
  document.getElementById("one-time-password-value").value = password;
  document.getElementById("one-time-password").classList.remove("hidden");
}

async function loadUsers() {
  const res = await fetch("/api/users");
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Couldn't load the accounts");
  renderUsers(Array.isArray(data) ? data : []);
}

// What an admin changes about someone; the list is drawn again from the
// server either way, so it never shows a change that didn't happen.
async function changeUser(user, change) {
  showUsersError("");
  let done = false;
  try {
    const res = await fetch(`/api/users/${user.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(change),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't change it");
    done = true;
  } catch (err) {
    showUsersError(err.message);
  }
  if (done && user.id === ACCOUNT.user.id && change.is_admin === false) {
    // No longer an admin: this list isn't yours to see any more.
    closeDialog(usersDialog);
    manageUsersBtn.classList.add("hidden");
    ACCOUNT.user.is_admin = false;
    document.getElementById("user-menu-role").textContent = roleText(ACCOUNT.user);
    showToast("You're no longer an admin");
    return;
  }
  try {
    await loadUsers();
  } catch (err) {
    showUsersError(err.message);
  }
}

function renderUsers(users) {
  usersList.innerHTML = "";
  for (const user of users) {
    const item = document.createElement("li");
    item.className = "user-row" + (user.disabled ? " is-off" : "");
    const you = user.id === ACCOUNT.user.id;
    const seen = user.disabled ? "turned off"
      : user.must_change_password ? "hasn't chosen a password yet"
        : user.last_sign_in_at ? `last signed in ${formatShortDate(user.last_sign_in_at)}` : "";
    item.innerHTML = `
      <div class="user-row-who">
        <strong>${escapeHtml(user.name)}${you ? " (you)" : ""}</strong>
        <span class="hint small">${escapeHtml(user.email)}${seen ? ` · ${escapeHtml(seen)}` : ""}</span>
      </div>
      <div class="user-row-controls">
        <label class="sr-only" for="user-role-${user.id}">Role for ${escapeHtml(user.name)}</label>
        <select id="user-role-${user.id}" data-field="role">
          <option value="editor"${user.role === "editor" ? " selected" : ""}>Editor</option>
          <option value="viewer"${user.role === "viewer" ? " selected" : ""}>Viewer</option>
        </select>
        <label class="checkbox-label"><input type="checkbox" data-field="is_admin"${user.is_admin ? " checked" : ""}> Admin</label>
        <button type="button" class="ghost btn-sm" data-action="reset">Reset password…</button>` +
        (you ? "" : `<button type="button" class="ghost btn-sm" data-action="toggle">${user.disabled ? "Turn on" : "Turn off…"}</button>`) + `
      </div>`;
    const roleSelect = item.querySelector('[data-field="role"]');
    roleSelect.addEventListener("change", () => changeUser(user, { role: roleSelect.value }));
    const adminBox = item.querySelector('[data-field="is_admin"]');
    // An admin is an editor too.
    adminBox.addEventListener("change", () => changeUser(user, adminBox.checked ? { is_admin: true, role: "editor" } : { is_admin: false }));
    item.querySelector('[data-action="reset"]').addEventListener("click", async () => {
      if (!confirm(`Reset ${user.name}'s password? They're signed out everywhere and sign in next with a new ` +
        "one-time password you pass on.")) return;
      showUsersError("");
      try {
        const res = await fetch(`/api/users/${user.id}/reset-password`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Couldn't reset it");
        showOneTimePassword(`${user.name}'s new one-time password - they sign in with ${user.email} and this:`,
          data.temporary_password);
      } catch (err) {
        showUsersError(err.message);
      }
    });
    const toggleBtn = item.querySelector('[data-action="toggle"]');
    if (!you) {
      toggleBtn.addEventListener("click", () => {
        if (!user.disabled && !confirm(`Turn off ${user.name}'s account? They're signed out and can't sign in ` +
          "until it's turned on again. Everything they did stays, with their name on it.")) return;
        changeUser(user, { disabled: !user.disabled });
      });
    }
    usersList.appendChild(item);
  }
}

manageUsersBtn.addEventListener("click", async () => {
  document.getElementById("one-time-password").classList.add("hidden");
  showUsersError("");
  showDialog(usersDialog);
  try {
    await loadUsers();
  } catch (err) {
    showUsersError(err.message);
  }
});
document.getElementById("users-close-btn").addEventListener("click", () => closeDialog(usersDialog));
document.getElementById("add-user-admin").addEventListener("change", () => {
  if (document.getElementById("add-user-admin").checked) document.getElementById("add-user-role").value = "editor";
});
document.getElementById("add-user-btn").addEventListener("click", async () => {
  const addBtn = document.getElementById("add-user-btn");
  const fields = {
    name: document.getElementById("add-user-name").value.trim(),
    email: document.getElementById("add-user-email").value.trim(),
    role: document.getElementById("add-user-role").value || "viewer",
    is_admin: document.getElementById("add-user-admin").checked,
  };
  showUsersError("");
  addBtn.disabled = true;
  try {
    const res = await fetch("/api/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(fields),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Couldn't add them");
    for (const id of ["add-user-name", "add-user-email"]) document.getElementById(id).value = "";
    document.getElementById("add-user-admin").checked = false;
    showOneTimePassword(`${data.user.name} can sign in now, with ${data.user.email} and this one-time password:`,
      data.temporary_password);
    await loadUsers();
  } catch (err) {
    showUsersError(err.message);
  } finally {
    addBtn.disabled = false;
  }
});
document.getElementById("one-time-password-copy").addEventListener("click", async () => {
  await copyText(document.getElementById("one-time-password-value").value);
  showToast("Copied");
});

// --- Notifications (see backend/notifications.py): the bell in the header -
// a book sent to you to check, yours approved or sent back, a review of
// yours taken over, your role changed. The app sends no email, so this is
// where people hear of things: asked for every minute and whenever the tab
// comes back into view. New ones also show as a toast, and - if you've
// turned them on - as desktop alerts while AjanDB is open in a tab. ---
const notificationsMenu = document.getElementById("notifications-menu");
const notificationsList = document.getElementById("notifications-list");
const desktopAlertsBtn = document.getElementById("desktop-alerts-btn");
const NOTIFICATIONS_POLL_MS = 60 * 1000;
const LS_DESKTOP_ALERTS = "ajandb_desktop_alerts";  // per account (keyStorageName)
let notificationsSeen = null;  // the newest id seen so far - null until the first load, which tells of nothing

function desktopAlertsSupported() {
  return typeof Notification !== "undefined";
}

function desktopAlertsOn() {
  return desktopAlertsSupported() && Notification.permission === "granted" &&
    Boolean(storage && storage.getItem(keyStorageName(LS_DESKTOP_ALERTS)) === "1");
}

function syncDesktopAlertsBtn() {
  desktopAlertsBtn.classList.toggle("hidden", !ACCOUNT.on || !desktopAlertsSupported());
  desktopAlertsBtn.textContent = desktopAlertsOn()
    ? "Desktop alerts are on - turn off" : "Also show them as desktop alerts";
}

async function loadNotifications() {
  if (!ACCOUNT.on) return;
  let data;
  try {
    const res = await fetch("/api/notifications");
    if (!res.ok) return;
    data = await res.json();
  } catch {
    return;  // offline: try again next time
  }
  const items = Array.isArray(data.items) ? data.items : [];
  if (notificationsSeen !== null) {
    const fresh = items.filter((n) => n.id > notificationsSeen && !n.read);
    if (fresh.length) {
      showToast(fresh[0].message);
      if (desktopAlertsOn() && (typeof document.visibilityState === "undefined" || document.visibilityState !== "visible")) {
        for (const n of fresh.slice(0, 3)) {
          try {
            new Notification("AjanDB", { body: n.message, tag: `ajandb-${n.id}` });
          } catch {
            // Some browsers only allow them from a service worker - the bell still has it.
          }
        }
      }
      // What it's about may be on screen: brought up to date.
      if (fresh.some((n) => n.kind.startsWith("second_review"))) {
        loadSecondReviews();
        loadBooks();
      }
    }
  }
  notificationsSeen = Math.max(notificationsSeen || 0, ...items.map((n) => n.id));
  renderNotifications(Number(data.unread) || 0, items);
}

function renderNotifications(unread, items) {
  const count = document.getElementById("notifications-count");
  count.textContent = unread > 9 ? "9+" : String(unread);
  count.classList.toggle("hidden", !unread);
  document.getElementById("notifications-summary").setAttribute("aria-label",
    unread ? `Notifications - ${unread} unread` : "Notifications");
  document.title = unread ? `(${unread}) AjanDB` : "AjanDB";
  notificationsList.innerHTML = "";
  for (const n of items) {
    const item = document.createElement("li");
    item.className = "notification" + (n.read ? "" : " is-unread");
    item.innerHTML = `<button type="button" class="notification-btn">` +
      `<span class="notification-text">${escapeHtml(n.message)}</span>` +
      `<span class="notification-when">${escapeHtml(formatShortDate(n.created_at))}</span></button>`;
    item.querySelector(".notification-btn").addEventListener("click", () => openNotification(n));
    notificationsList.appendChild(item);
  }
  document.getElementById("notifications-empty").classList.toggle("hidden", items.length > 0);
  document.getElementById("notifications-read-all-btn").disabled = !unread;
}

async function markNotificationsRead(ids = null) {
  try {
    await fetch("/api/notifications/read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ids ? { ids } : {}),
    });
  } catch {
    // Offline: it stays unread until next time.
  }
  await loadNotifications();
}

// Takes you to what it's about: the check sent to you, or the book.
function openNotification(n) {
  notificationsMenu.removeAttribute("open");
  if (!n.read) markNotificationsRead([n.id]);
  if (n.kind === "second_review_request" && n.token) {
    openCheck(n.token);
  } else if (n.source_filename) {
    showBookInLibrary(n.source_filename);
  }
}

document.getElementById("notifications-read-all-btn").addEventListener("click", () => markNotificationsRead());
desktopAlertsBtn.addEventListener("click", async () => {
  const name = keyStorageName(LS_DESKTOP_ALERTS);
  if (desktopAlertsOn()) {
    if (storage) storage.removeItem(name);
  } else {
    const permission = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
    if (permission === "granted") {
      if (storage) storage.setItem(name, "1");
    } else {
      showToast("Your browser blocked them - allow notifications for this site in its settings to turn them on.");
    }
  }
  syncDesktopAlertsBtn();
});

notificationsMenu.classList.toggle("hidden", !ACCOUNT.on);
syncDesktopAlertsBtn();
if (ACCOUNT.on) {
  loadNotifications();
  const timer = setInterval(loadNotifications, NOTIFICATIONS_POLL_MS);
  if (timer && typeof timer.unref === "function") timer.unref();  // (tests: never holds Node open)
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") loadNotifications();
  });
}

// Open the tab the address names (#search), else the one used last. Runs
// last of all, once every tab's own click handlers (QnA's list refresh) are
// wired up.
{
  const fromHash = typeof location !== "undefined" ? tabFromHash(location.hash) : null;
  const remembered = storage ? storage.getItem(LS_TAB) : null;
  const candidate = fromHash || (remembered && TAB_HASH[remembered] ? remembered : null);
  const initial = candidate && tabAllowed(candidate) ? candidate : (isViewer ? "search" : null);
  if (initial && initial !== "upload") showTab(initial);
  window.addEventListener("hashchange", () => {
    const tab = tabFromHash(location.hash);
    if (tab && tabAllowed(tab)) showTab(tab);
  });
}

// A second reviewer's link (/?second-review=<token> - see secondReviewLink in
// render.js) opens that book's check; the address goes back to plain Data
// Store, so reloading later doesn't open it again.
{
  const token = typeof location !== "undefined" ? secondReviewTokenFrom(location.search) : "";
  if (token) {
    if (typeof history !== "undefined") history.replaceState(null, "", `${location.pathname}#${TAB_HASH.upload}`);
    openCheck(token);
  }
}
