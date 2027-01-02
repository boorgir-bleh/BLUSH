// Blush on the web: the browser side. It talks to server.py through small JSON requests.
// Text from documents and answers is always inserted with textContent (never innerHTML),
// so a document can't inject code into the page.
//
// Sections: helpers · theme and settings · library · chat · source · side cards ·
//           command palette and keyboard shortcuts · start

const $ = (id) => document.getElementById(id);
const state = {
  messages: JSON.parse(sessionStorage.getItem("blush-chat") || "[]"),   // this tab's chat
  busy: false,
  rendered: 0,              // messages already on screen, so only new ones animate in
  uploading: [],            // names of files being indexed right now
  unticked: new Set(JSON.parse(sessionStorage.getItem("blush-unticked") || "[]")),
};
const prefs = Object.assign({ theme: "dark", top_k: 3, min_score: 0.58, answer_length: "medium", debug: false, left_open: true, right_open: true },
                            JSON.parse(localStorage.getItem("blush-prefs") || "{}"));
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform);

// ---------- helpers ----------
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function icon(path) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "ic");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", path);
  svg.append(p);
  return svg;
}
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// Toasts stack at the bottom. kind: "info" | "success" | "error" | "loading".
// A loading toast stays until you call .update() on it with a final kind.
function toast(text, kind = "info") {
  const t = el("div", `toast ${kind}`, text);
  $("toasts").append(t);
  const leave = (ms) => {
    clearTimeout(t.timer);
    t.timer = setTimeout(() => { t.classList.add("leaving"); setTimeout(() => t.remove(), 250); }, ms);
  };
  if (kind !== "loading") leave(kind === "error" ? 7000 : 4000);
  return {
    update(newText, newKind = "success") {
      t.textContent = newText;
      t.className = `toast ${newKind}`;
      leave(newKind === "error" ? 7000 : 4000);
    },
  };
}
async function api(path, options = {}) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail?.[0]?.msg || body.detail || `Server error ${res.status}`);
  return body;
}
function savePrefs() { localStorage.setItem("blush-prefs", JSON.stringify(prefs)); }
function saveChat() { sessionStorage.setItem("blush-chat", JSON.stringify(state.messages)); }
function saveTicks() { sessionStorage.setItem("blush-unticked", JSON.stringify([...state.unticked])); }
function setBusy(busy) {
  state.busy = busy;
  $("question").disabled = busy;
  validateAsk();
  if (!busy) $("question").focus();
}

// Inline guidance under the chat bar: what's missing before you can ask.
function validateAsk() {
  const q = $("question").value.trim();
  const total = library.files.length, ticked = tickedFiles().length;
  let warn = "";
  if (!total && !state.uploading.length) warn = "Add a file first: drop it anywhere, or use the paperclip.";
  else if (total && !ticked) warn = "No files are ticked. Tick at least one in the library to ask.";
  $("ask-btn").disabled = state.busy || !q || !!warn;
  $("footnote").classList.toggle("warn", !!warn);
  $("footnote-text").textContent = warn || "Blush can make mistakes. Check the highlighted source.";
}
$("question").addEventListener("input", validateAsk);

// ---------- theme and settings ----------
function applyTheme(name) {
  if (!["dark", "light"].includes(name)) name = "dark";
  document.documentElement.dataset.theme = name;
  $("theme").value = name;
  prefs.theme = name;
  savePrefs();
}
$("theme").onchange = (e) => applyTheme(e.target.value);
function openSettings() {
  $("top-k").value = prefs.top_k;
  $("min-score").value = prefs.min_score;
  $("debug").checked = prefs.debug;
  $("answer-length").value = prefs.answer_length;
  $("settings").showModal();
}
$("settings-btn").onclick = openSettings;
$("settings").addEventListener("close", () => {
  prefs.top_k = Math.min(10, Math.max(1, parseInt($("top-k").value) || 3));
  prefs.min_score = Math.min(1, Math.max(0, parseFloat($("min-score").value) || 0.58));
  prefs.debug = $("debug").checked;
  prefs.answer_length = $("answer-length").value;
  savePrefs();
  renderChat();
});

// ---------- library ----------
let library = { files: [] };

function renderLibrary(info) {
  library = info;
  const list = $("files");
  list.replaceChildren();
  for (const f of info.files) {
    const li = el("li");
    li.title = `${f.chunks} chunks`;
    li.classList.toggle("off", state.unticked.has(f.name));
    const box = el("input");
    box.type = "checkbox";
    box.checked = !state.unticked.has(f.name);
    box.setAttribute("aria-label", `Search ${f.name}`);
    box.onchange = () => {
      box.checked ? state.unticked.delete(f.name) : state.unticked.add(f.name);
      li.classList.toggle("off", !box.checked);
      saveTicks();
      updateCounts();
    };
    const ext = f.name.split(".").pop().toUpperCase();
    const remove = el("button", "ghost remove", "✕");
    remove.title = "Remove this file";
    remove.setAttribute("aria-label", `Remove ${f.name}`);
    remove.onclick = () => removeFile(f.name);
    const label = el("span", "name", f.name);
    label.title = f.name;
    li.append(box, el("span", "tag", ext), label, remove);
    list.append(li);
  }
  for (const name of state.uploading) {              // files being indexed: a spinner row each
    const li = el("li", "pending");
    li.append(el("span", "spinner"), el("span", "name", `${name}`), el("span", "hint", "indexing"));
    list.append(li);
  }
  $("empty-library").hidden = info.files.length > 0 || state.uploading.length > 0;
  $("select-all-row").hidden = info.files.length === 0;
  updateCounts();
  $("usage").textContent = info.files.length ? `${info.used_mb < 0.1 ? "<0.1" : info.used_mb} / ${info.max_mb} MB` : "";
  if (info.session_hours !== undefined) {
    $("privacy").textContent =
      `Private to you, deleted after ${info.session_hours} hours idle. Your question and the matching ` +
      `passages go to Google Gemini, which may use them, so don't upload confidential files.`;
  }
  if (!state.messages.length) renderChat();           // the welcome steps follow the library
}

// The source count in the chat bar and header, the "Select all" box, and the header title.
function updateCounts() {
  const total = library.files.length, ticked = tickedFiles().length;
  $("source-count").textContent = total ? plural(ticked, "source") : "";
  const today = new Date().toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  $("chat-meta").textContent = total ? `${ticked} of ${plural(total, "source")} ticked · ${today}` : `No sources yet · ${today}`;
  const all = $("select-all");
  all.checked = total > 0 && ticked === total;
  all.indeterminate = ticked > 0 && ticked < total;
  const first = state.messages.find((m) => m.role === "user");
  $("chat-title").textContent = first ? first.text : "New chat";
  validateAsk();
}
function tickAll(on) {
  state.unticked = on ? new Set() : new Set(library.files.map((f) => f.name));
  saveTicks();
  renderLibrary(library);
}
$("select-all").onchange = (e) => tickAll(e.target.checked);

function tickedFiles() {
  return library.files.map((f) => f.name).filter((n) => !state.unticked.has(n));
}

async function uploadFiles(fileList) {
  const files = [...fileList];
  if (!files.length || state.busy) return;
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  setBusy(true);
  state.uploading = files.map((f) => f.name);
  renderLibrary(library);
  const add = $("file-input").closest(".btn");
  add.classList.add("busy");
  const t = toast(`Reading and indexing ${plural(files.length, "file")}…`, "loading");
  try {
    const info = await api("/api/upload", { method: "POST", body: form });
    state.uploading = [];
    renderLibrary(info);
    if (info.skipped.length) t.update(`Skipped: ${info.skipped.join(", ")}`, "error");
    else t.update(`${plural(files.length, "file")} added. Ask away.`, "success");
  } catch (e) {
    state.uploading = [];
    renderLibrary(library);
    t.update(`Upload failed: ${e.message}`, "error");
  } finally {
    add.classList.remove("busy");
    setBusy(false);
  }
}

async function removeFile(name) {
  if (!confirm(`Remove ${name} from Blush?`)) return;
  try {
    renderLibrary(await api(`/api/library/${encodeURIComponent(name)}`, { method: "DELETE" }));
    toast(`Removed ${name}.`, "success");
  } catch (e) {
    toast(`Couldn't remove it: ${e.message}`, "error");
  }
}

async function resetFiles() {
  if (!confirm("Delete all your files from Blush now? This can't be undone.")) return;
  try {
    renderLibrary(await api("/api/reset", { method: "POST" }));
    clearSource();
    toast("Your files were deleted.", "success");
  } catch (e) {
    toast(`Couldn't delete them: ${e.message}`, "error");
  }
}

$("file-input").onchange = (e) => { uploadFiles(e.target.files); e.target.value = ""; };
$("reset-btn").onclick = resetFiles;

// Drag and drop anywhere on the page
const dz = $("dropzone");
window.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) dz.classList.remove("over"); });
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dz.classList.remove("over");
  uploadFiles(e.dataTransfer.files);
});

// ---------- chat ----------
// ---------- markdown ----------
// The AI and .md files write **bold** and # headings. Show the formatting, not the symbols.
const MD_HEADING = /^(#{1,6})\s+/;

// Clean text plus where the bold parts and heading lines are, so the source pane can
// still find the cited chunk by its position (same as markdown_spans in app.py).
function mdSpans(text, headings = true) {
  const lines = [], bold = [], heads = [];
  let pos = 0;
  for (let line of text.split("\n")) {
    const m = headings ? line.match(MD_HEADING) : null;
    if (m) line = line.slice(m[0].length);
    const pieces = line.split("**");
    let clean = "";
    pieces.forEach((piece, i) => {
      if (i % 2 && i < pieces.length - 1 && piece) bold.push([pos + clean.length, pos + clean.length + piece.length]);
      clean += piece;
    });
    if (m && clean) heads.push([pos, pos + clean.length, m[1].length]);
    lines.push(clean);
    pos += clean.length + 1;
  }
  return { text: lines.join("\n"), bold, heads };
}

// Text with [chunk N] turned into clickable pills.
function withCitations(text, msgIndex) {
  const frag = document.createDocumentFragment();
  text.split(/(\[chunk \d+\])/).forEach((part) => {
    const m = part.match(/^\[chunk (\d+)\]$/);
    if (m) {
      const a = el("button", "cite-pill", m[1]);
      a.type = "button";
      a.title = `Show chunk ${m[1]} in its document`;
      a.onclick = () => openSource(msgIndex, parseInt(m[1]));
      frag.append(a);
    } else if (part) {
      frag.append(document.createTextNode(part));
    }
  });
  return frag;
}

// An answer: each line can be a heading or a bullet, and **bold** works inside any line.
function textWithCitations(text, msgIndex) {
  const frag = document.createDocumentFragment();
  text.split("\n").forEach((line, n, all) => {
    const h = line.match(MD_HEADING);
    let target = frag;
    if (h) { target = el("strong", "md-h"); line = line.slice(h[0].length); frag.append(target); }
    else line = line.replace(/^(\s*)[*-]\s+/, "$1• ");
    line.split(/\*\*(.+?)\*\*/).forEach((part, i) => {
      if (!part) return;
      if (i % 2) { const b = el("strong"); b.append(withCitations(part, msgIndex)); target.append(b); }
      else target.append(withCitations(part, msgIndex));
    });
    if (n < all.length - 1 && !h) frag.append("\n");   // a heading is a block: it ends its own line
  });
  return frag;
}

const SUGGESTIONS = [
  "What are the main ideas in my notes?",
  "List the key dates and deadlines",
  "Explain the hardest topic in simple words",
  "Write five quiz questions from my files",
];

// A five-petal blossom drawn in characters: denser glyphs near the middle of each petal,
// pink at the heart. Pure decoration, built once.
function glyphBlossom(cols = 46, rows = 23) {
  const ramp = " .:-=+*#%";
  const pre = el("pre", "welcome-art");
  pre.setAttribute("aria-hidden", "true");
  for (let y = 0; y < rows; y++) {
    let plain = "";
    const flush = () => { if (plain) { pre.append(plain); plain = ""; } };
    for (let x = 0; x < cols; x++) {
      const dx = (x - cols / 2 + 0.5) / (cols / 2);
      const dy = (y - rows / 2 + 0.5) / (rows / 2);
      const d = Math.hypot(dx, dy);
      const t = Math.atan2(dy, dx) + Math.PI / 2;
      const petal = 0.42 + 0.58 * Math.pow(Math.abs(Math.cos(2.5 * t)), 0.6);
      const notch = 1 - 0.12 * Math.pow(Math.abs(Math.sin(5 * t)), 8);
      const edge = petal * notch * 0.98;
      if (d > edge) { plain += " "; continue; }
      if (d < 0.16) { flush(); pre.append(el("b", null, d < 0.08 ? "@" : "*")); continue; }
      const k = 1 - d / edge;
      const ch = ramp[Math.min(ramp.length - 1, 1 + Math.floor(k * (ramp.length - 1)))];
      if (k > 0.72) { flush(); pre.append(el("i", null, ch)); } else plain += ch;
    }
    flush();
    pre.append("\n");
  }
  return pre;
}
const BLOSSOM = glyphBlossom();

function welcome() {
  const w = el("div", "welcome");
  const h = el("h1", null, "Ask your ");
  h.append(el("em", null, "handouts"), ".");
  const hasFiles = library.files.length > 0;
  // Three first-time steps. The current one is highlighted, finished ones turn green.
  const steps = el("ol", "steps");
  [["Add files", hasFiles], ["Ask a question", false], ["Click a number to see the source", false]].forEach(([text, done], i) => {
    const li = el("li", done ? "done" : (i === (hasFiles ? 1 : 0) ? "now" : ""));
    li.append(el("b", null, done ? "✓" : String(i + 1)), text);
    steps.append(li);
  });
  const chips = el("div", "chips");
  for (const q of SUGGESTIONS) {
    const c = el("button", "chip", q);
    c.type = "button";
    c.onclick = () => { $("question").value = q; validateAsk(); $("question").focus(); };
    chips.append(c);
  }
  w.append(BLOSSOM, h,
           el("p", null, "Blush answers only from your ticked files and shows the exact passage it used."),
           steps, chips);
  return w;
}

function bubble(role, ...children) {
  const row = el("div", `msg-row ${role}`);
  const box = el("div", `msg ${role}`);
  box.append(...children);
  if (role !== "user") row.append(el("div", "avatar"));
  row.append(box);
  return [row, box];
}

function renderChat(thinking = false) {
  updateCounts();
  const chat = $("chat");
  chat.replaceChildren();
  if (!state.messages.length && !thinking) chat.append(welcome());
  state.messages.forEach((m, i) => {
    let row;
    if (m.role === "user") {
      [row] = bubble("user", m.text);
    } else {
      let box;
      [row, box] = bubble("blush", el("span", "who", "Blush"), textWithCitations(m.text, i));
      if (m.kind === "error") {
        box.classList.add("error");
        if (m.retry && i === state.messages.length - 1) {
          const again = el("button", "btn soft pill retry", "Try again");
          again.type = "button";
          again.onclick = () => { state.messages.pop(); ask(m.retry, true); };
          box.append(el("div"), again);
        }
      }
      if (m.kind === "idk" && m.hits.length) {
        box.append(el("div", "meta", `Best match scored ${m.hits[0].score.toFixed(2)}, below the cutoff of ${m.cutoff}. ` +
                                     "Try other words, or tick more files."));
      } else if (m.hits.length) {
        const list = el("div", "sources");
        m.hits.forEach((h, j) => {
          const c = el("button", "source-chip");
          c.type = "button";
          c.title = `${h.source}, ${h.location}`;
          c.dataset.cite = `${i}:${j + 1}`;
          c.append(el("b", null, `${j + 1}`), el("span", null, `${h.source} · ${h.location}`));
          c.onclick = () => openSource(i, j + 1);
          list.append(c);
        });
        box.append(list);
      }
      if (prefs.debug && m.hits.length) {
        const dbg = el("div", "debug");
        dbg.append(el("strong", null, `Debug: top ${m.hits.length} chunks, cutoff ${m.cutoff}`));
        m.hits.forEach((h, j) => {
          const r = el("div", h.score < m.cutoff ? "low" : "");
          r.textContent = `${j + 1}. ${h.score.toFixed(3)}  ${h.source}, ${h.location}: ` +
                          h.text.replace(/\s+/g, " ").slice(0, 160) + "…";
          dbg.append(r);
        });
        box.append(dbg);
      }
    }
    if (i >= state.rendered) row.classList.add("enter");
    chat.append(row);
  });
  state.rendered = state.messages.length;
  if (thinking) {
    const dots = el("span", "thinking");
    dots.setAttribute("aria-label", "Blush is thinking");
    dots.append(el("i"), el("i"), el("i"), el("span", null, "Searching your files…"));
    const [row] = bubble("blush", el("span", "who", "Blush"), dots);
    row.classList.add("enter");
    chat.append(row);
  }
  markActiveCitation();
  chat.scrollTop = state.messages.length || thinking ? chat.scrollHeight : 0;
}

// Ask a question. retry = true re-asks the last question without adding it again.
async function ask(question, retry = false) {
  if (!question || state.busy) return;
  const sources = tickedFiles();
  if (!sources.length) { validateAsk(); $("footnote").animate?.([{ opacity: .3 }, { opacity: 1 }], 400); return; }
  if (!retry) state.messages.push({ role: "user", text: question });
  saveChat();
  renderChat(true);
  setBusy(true);
  try {
    const r = await api("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, sources, top_k: prefs.top_k, min_score: prefs.min_score, answer_length: prefs.answer_length }),
    });
    state.messages.push({ role: "blush", kind: r.kind, text: r.text, hits: r.hits, cutoff: r.cutoff });
    showLimits(r.limits);
    saveChat();
    renderChat();
  } catch (err) {
    state.messages.push({ role: "blush", kind: "error", text: `Something went wrong: ${err.message}`, hits: [], retry: question });
    renderChat();
  } finally {
    setBusy(false);
  }
}
$("ask-form").onsubmit = (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (!question || state.busy) return;
  if (!tickedFiles().length) { validateAsk(); return; }
  $("question").value = "";
  ask(question);
};

function newChat() {
  state.messages = [];
  state.rendered = 0;
  saveChat();
  renderChat();
  clearSource();
  closeDrawers();
  $("question").focus();
}
$("new-chat").onclick = newChat;

function showLimits(l) {
  if (l) $("limits").textContent = `${l.left_today} of ${l.per_day} questions left today`;
}

// ---------- source pane ----------
let activeCitation = null;               // "message:chunk" of the source on show
function clearSource() {
  activeCitation = null;
  $("source-where").textContent = "";
  const empty = el("div", "source-empty");
  const pill = el("span", "cite-pill", "1");
  const p = el("p", null, "Click a number like ");
  p.append(pill, " in an answer to see the exact passage Blush used, highlighted in its document.");
  empty.append(el("strong", null, "No source open"), p);
  $("source").replaceChildren(empty);
  markActiveCitation();
}
function markActiveCitation() {
  document.querySelectorAll(".source-chip").forEach((c) => c.classList.toggle("active", c.dataset.cite === activeCitation));
}

// Source pane: draw clean text with bold and headings, and wrap the cited range in <mark>.
function renderRich(pane, md, range) {
  const cuts = new Set([0, md.text.length]);
  for (const [a, b] of md.bold) { cuts.add(a); cuts.add(b); }
  for (const [a, b] of md.heads) { cuts.add(a); cuts.add(b); }
  if (range) { cuts.add(range[0]); cuts.add(Math.min(range[1], md.text.length)); }
  const points = [...cuts].sort((x, y) => x - y);
  let mark = null;
  for (let i = 0; i < points.length - 1; i++) {
    const [a, b] = [points[i], points[i + 1]];
    if (a === b) continue;
    let node = document.createTextNode(md.text.slice(a, b));
    if (md.bold.some(([x, y]) => a >= x && b <= y)) { const s = el("strong"); s.append(node); node = s; }
    const head = md.heads.find(([x, y]) => a >= x && b <= y);
    if (head) { const s = el("strong", `md-h h${Math.min(head[2], 3)}`); s.append(node); node = s; }
    if (range && a >= range[0] && b <= range[1]) {
      if (!mark) { mark = el("mark"); pane.append(mark); }
      mark.append(node);
    } else {
      pane.append(node);
    }
  }
  return mark;
}

async function openSource(msgIndex, chunkNumber) {
  const hit = state.messages[msgIndex]?.hits?.[chunkNumber - 1];
  if (!hit) return;
  activeCitation = `${msgIndex}:${chunkNumber}`;
  markActiveCitation();
  $("source-where").textContent = `${hit.source} · ${hit.location}`;
  openDrawer("source-panel");
  const pane = $("source");
  const skeleton = el("div", "skeleton");
  for (let i = 0; i < 9; i++) skeleton.append(el("i"));
  pane.replaceChildren(skeleton);
  try {
    const { sections } = await api(`/api/source?file=${encodeURIComponent(hit.source)}`);
    pane.replaceChildren();
    let mark = null;
    const isMd = hit.source.toLowerCase().endsWith(".md");
    const chunk = mdSpans(hit.text.replace(/\r/g, ""), isMd).text;
    for (const s of sections) {
      pane.append(el("span", "section", `── ${s.location} ──`));
      const md = mdSpans(s.text.replace(/\r/g, ""), isMd);
      let at = s.location === hit.location && !mark ? md.text.indexOf(chunk) : -1;
      if (at < 0 && s.location === hit.location && !mark && chunk.length > 8) {
        // the chunk's edge cut through some markdown: find its middle instead
        const mid = md.text.indexOf(chunk.slice(chunk.length / 4, (chunk.length * 3) / 4));
        if (mid >= 0) at = Math.max(0, mid - Math.floor(chunk.length / 4));
      }
      const range = at >= 0 ? [at, at + chunk.length] : null;
      const m = renderRich(pane, md, range);
      if (m) mark = m;
      pane.append("\n");
    }
    if (mark) mark.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  } catch (e) {
    const err = el("div", "source-empty");
    err.append(el("strong", null, "Couldn't open the source"), e.message);
    pane.replaceChildren(err);
  }
}

// ---------- desktop app download ----------
function showDesktop(e) { e?.preventDefault(); $("desktop").showModal(); }
$("desktop-btn").onclick = showDesktop;
api("/api/info").then((i) => {
  if (i.download_url) {
    $("download").href = i.download_url;
    $("download").hidden = false;
    $("download-soon").hidden = true;
  }
}).catch(() => {});

// ---------- side cards ----------
// Wide screens: the library and source are cards that can collapse to a slim rail.
// Narrow screens: they slide in as drawers over the chat.
const narrow = (px) => matchMedia(`(max-width: ${px}px)`).matches;
function showSide(side, open) {
  document.body.classList.toggle(`${side}-collapsed`, !open);
  prefs[`${side}_open`] = open;
  savePrefs();
}
function toggleSide(side) {
  const id = side === "left" ? "sidebar" : "source-panel";
  if (narrow(side === "left" ? 860 : 1099)) {
    $(id).classList.contains("open") ? closeDrawers() : openDrawer(id);
  } else {
    showSide(side, document.body.classList.contains(`${side}-collapsed`));
  }
}
function openDrawer(id) {
  if (id === "source-panel" && !narrow(1099)) { showSide("right", true); return; }
  if (id === "sidebar" && !narrow(860)) { showSide("left", true); return; }
  $(id).classList.add("open");
  $("scrim").hidden = false;
}
function closeDrawers() {
  $("source-panel").classList.remove("open");
  $("sidebar").classList.remove("open");
  $("scrim").hidden = true;
}
$("close-source").onclick = () => (narrow(1099) ? closeDrawers() : showSide("right", false));
$("collapse-left").onclick = () => showSide("left", false);
$("left-rail").onclick = () => showSide("left", true);
$("right-rail").onclick = () => showSide("right", true);
$("scrim").onclick = closeDrawers;
$("menu-btn").onclick = () => openDrawer("sidebar");
document.body.classList.toggle("left-collapsed", !prefs.left_open);
document.body.classList.toggle("right-collapsed", !prefs.right_open);

// ---------- command palette and keyboard shortcuts ----------
// Ctrl/Cmd+K opens a searchable list of everything Blush can do. Typing filters it;
// arrows move, Enter runs. If nothing matches, Enter asks Blush the typed text instead.
const P = { // icon paths
  ask: "M21 12a8 8 0 0 1-11.6 7.1L4 21l1.9-5.4A8 8 0 1 1 21 12z", add: "M5 12h14M12 5v14",
  chat: "M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7", check: "m5 12 5 5 9-10",
  side: "M3 5h18v14H3zM9 5v14", theme: "M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z", gear: "M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4",
  bug: "M8 8h8v9a4 4 0 0 1-8 0zM12 8V5M4 13h4M16 13h4", down: "M12 4v12M7 11l5 5 5-5M5 20h14", trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
};
function commands() {
  const mod = IS_MAC ? "⌘" : "Ctrl";
  const list = [
    { group: "Chat", label: "Ask a question", icon: P.ask, keys: "/", run: () => $("question").focus() },
    { group: "Chat", label: "New chat", icon: P.chat, run: newChat },
    { group: "Library", label: "Add files…", icon: P.add, run: () => $("file-input").click() },
    { group: "Library", label: "Tick all files", icon: P.check, run: () => tickAll(true), when: () => library.files.length },
    { group: "Library", label: "Untick all files", icon: P.check, run: () => tickAll(false), when: () => library.files.length },
    { group: "View", label: "Show or hide the library", icon: P.side, keys: "[", run: () => toggleSide("left") },
    { group: "View", label: "Show or hide the source", icon: P.side, keys: "]", run: () => toggleSide("right") },
    { group: "View", label: `Switch to ${prefs.theme === "dark" ? "Paper (light)" : "Midnight (dark)"} theme`, icon: P.theme,
      run: () => applyTheme(prefs.theme === "dark" ? "light" : "dark") },
    { group: "View", label: `${prefs.debug ? "Hide" : "Show"} the debug view (chunks and scores)`, icon: P.bug,
      run: () => { prefs.debug = !prefs.debug; savePrefs(); renderChat(); } },
    { group: "Blush", label: "Settings", icon: P.gear, run: openSettings },
    { group: "Blush", label: "Get the desktop app", icon: P.down, run: showDesktop },
    { group: "Blush", label: "Delete all my files", icon: P.trash, run: resetFiles, when: () => library.files.length },
  ];
  return list.filter((c) => !c.when || c.when());
}
const palette = { items: [], index: 0 };
function renderPalette() {
  const words = $("palette-input").value.toLowerCase().split(/\s+/).filter(Boolean);
  palette.items = commands().filter((c) => words.every((w) => `${c.group} ${c.label}`.toLowerCase().includes(w)));
  palette.index = Math.min(palette.index, Math.max(0, palette.items.length - 1));
  const ul = $("palette-list");
  ul.replaceChildren();
  let group = null;
  palette.items.forEach((c, i) => {
    if (c.group !== group) {
      group = c.group;
      const s = el("li", "section", group);
      s.setAttribute("role", "presentation");
      ul.append(s);
    }
    const li = el("li");
    li.id = `cmd-${i}`;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(i === palette.index));
    li.append(icon(c.icon), el("span", "grow", c.label));
    if (c.keys) li.append(el("span", "kbd", c.keys));
    li.onmousemove = () => { if (palette.index !== i) { palette.index = i; renderPalette(); } };
    li.onclick = () => runCommand(i);
    ul.append(li);
  });
  $("palette-input").setAttribute("aria-activedescendant", palette.items.length ? `cmd-${palette.index}` : "");
  $("palette-empty").hidden = palette.items.length > 0;
  $(`cmd-${palette.index}`)?.scrollIntoView({ block: "nearest" });
}
function openPalette() {
  if ($("palette").open) { $("palette").close(); return; }
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
  $("palette-input").value = "";
  palette.index = 0;
  renderPalette();
  $("palette").showModal();
  $("palette-input").focus();
}
function runCommand(i) {
  const c = palette.items[i];
  $("palette").close();
  if (c) c.run();
}
$("palette-input").addEventListener("input", () => { palette.index = 0; renderPalette(); });
$("palette-input").addEventListener("keydown", (e) => {
  const n = palette.items.length;
  if (e.key === "ArrowDown" && n) { e.preventDefault(); palette.index = (palette.index + 1) % n; renderPalette(); }
  else if (e.key === "ArrowUp" && n) { e.preventDefault(); palette.index = (palette.index - 1 + n) % n; renderPalette(); }
  else if (e.key === "Enter") {
    e.preventDefault();
    if (n) runCommand(palette.index);
    else {                                   // nothing matched: treat the text as a question
      const q = $("palette-input").value.trim();
      $("palette").close();
      $("question").value = q;
      validateAsk();
      $("question").focus();
    }
  }
});
$("palette").addEventListener("click", (e) => { if (e.target === $("palette")) $("palette").close(); });  // click outside

document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.querySelector("dialog[open]");
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
  if (e.key === "Escape") { closeDrawers(); return; }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "/") { e.preventDefault(); $("question").focus(); }
  else if (e.key === "[") toggleSide("left");
  else if (e.key === "]") toggleSide("right");
});

// ---------- start ----------
applyTheme(prefs.theme);
clearSource();
commands();
renderChat();
api("/api/library").then(renderLibrary).catch((e) => toast(e.message, "error"));
api("/api/limits").then(showLimits).catch(() => {});
