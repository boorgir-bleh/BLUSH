// Blush on the web: the browser side. It talks to server.py through small JSON requests.
// Text from documents and answers is always inserted with textContent (never innerHTML),
// so a document can't inject code into the page.

const $ = (id) => document.getElementById(id);
const state = {
  messages: JSON.parse(sessionStorage.getItem("blush-chat") || "[]"),   // this tab's chat
  busy: false,
  unticked: new Set(JSON.parse(sessionStorage.getItem("blush-unticked") || "[]")),
};
const prefs = Object.assign({ theme: "dark", top_k: 3, min_score: 0.58, debug: false },
                            JSON.parse(localStorage.getItem("blush-prefs") || "{}"));

// ---------- helpers ----------
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 5000);
}
async function api(path, options = {}) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail?.[0]?.msg || body.detail || `Server error ${res.status}`);
  return body;
}
function savePrefs() { localStorage.setItem("blush-prefs", JSON.stringify(prefs)); }
function saveChat() { sessionStorage.setItem("blush-chat", JSON.stringify(state.messages)); }
function setBusy(busy) {
  state.busy = busy;
  $("ask-btn").disabled = busy;
  $("question").disabled = busy;
  if (!busy) $("question").focus();
}

// ---------- theme and settings ----------
function applyTheme(name) {
  if (!["dark", "light"].includes(name)) name = "dark";
  document.documentElement.dataset.theme = name;
  $("theme").value = name;
  prefs.theme = name;
  savePrefs();
}
$("theme").onchange = (e) => applyTheme(e.target.value);
$("settings-btn").onclick = () => {
  $("top-k").value = prefs.top_k;
  $("min-score").value = prefs.min_score;
  $("debug").checked = prefs.debug;
  $("settings").showModal();
};
$("settings").addEventListener("close", () => {
  prefs.top_k = Math.min(10, Math.max(1, parseInt($("top-k").value) || 3));
  prefs.min_score = Math.min(1, Math.max(0, parseFloat($("min-score").value) || 0.58));
  prefs.debug = $("debug").checked;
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
    const box = el("input");
    box.type = "checkbox";
    box.checked = !state.unticked.has(f.name);
    box.onchange = () => {
      box.checked ? state.unticked.delete(f.name) : state.unticked.add(f.name);
      sessionStorage.setItem("blush-unticked", JSON.stringify([...state.unticked]));
    };
    const ext = f.name.split(".").pop().toUpperCase();
    const remove = el("button", "ghost remove", "✕");
    remove.title = "Remove this file";
    remove.onclick = () => removeFile(f.name);
    const label = el("span", "name", f.name);
    label.title = f.name;
    li.append(box, el("span", "tag", ext), label, remove);
    list.append(li);
  }
  $("empty-library").hidden = info.files.length > 0;
  $("usage").textContent = info.files.length ? `${info.used_mb < 0.1 ? "<0.1" : info.used_mb} / ${info.max_mb} MB` : "";
  $("privacy").textContent =
    `Private to you, deleted after ${info.session_hours} hours idle. Your question and the matching ` +
    `passages go to Google Gemini, which may use them, so don't upload confidential files.`;
}

function tickedFiles() {
  return library.files.map((f) => f.name).filter((n) => !state.unticked.has(n));
}

async function uploadFiles(fileList) {
  const files = [...fileList];
  if (!files.length || state.busy) return;
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  setBusy(true);
  toast(`Reading and indexing ${files.length} file(s)…`);
  try {
    const info = await api("/api/upload", { method: "POST", body: form });
    renderLibrary(info);
    toast(info.skipped.length ? `Skipped: ${info.skipped.join(", ")}` : "Files added.");
  } catch (e) {
    toast(`Upload failed: ${e.message}`);
  } finally {
    setBusy(false);
  }
}

async function removeFile(name) {
  if (!confirm(`Remove ${name} from Blush?`)) return;
  renderLibrary(await api(`/api/library/${encodeURIComponent(name)}`, { method: "DELETE" }));
}

$("file-input").onchange = (e) => { uploadFiles(e.target.files); e.target.value = ""; };
$("reset-btn").onclick = async () => {
  if (!confirm("Delete all your files from Blush now? This can't be undone.")) return;
  renderLibrary(await api("/api/reset", { method: "POST" }));
  $("source").replaceChildren();
  toast("Your files were deleted.");
};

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
function textWithCitations(text, msgIndex) {
  // Turn "[chunk 2]" into a clickable span; everything else stays plain text.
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

function welcome() {
  const w = el("div", "welcome");
  const text = el("div");
  const h = el("h1", null, "ask your ");
  h.append(el("em", null, "handouts"), ".");
  text.append(h, el("p", null, "Add notes, slides or sheets, then ask. Blush answers only from your ticked files and shows the exact passage it used."));
  const chips = el("div", "chips");
  for (const q of SUGGESTIONS) {
    const c = el("button", "chip", q);
    c.type = "button";
    c.onclick = () => { $("question").value = q; $("question").focus(); };
    chips.append(c);
  }
  text.append(chips);
  w.append(glyphBlossom(), text);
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
  const chat = $("chat");
  chat.replaceChildren();
  if (!state.messages.length && !thinking) chat.append(welcome());
  state.messages.forEach((m, i) => {
    if (m.role === "user") { chat.append(bubble("user", m.text)[0]); return; }
    const [row, box] = bubble("blush", el("span", "who", "blush"), textWithCitations(m.text, i));
    if (m.kind === "error") box.classList.add("error");
    if (m.kind === "idk" && m.hits.length) {
      box.append(el("div", "meta", `Best match scored ${m.hits[0].score.toFixed(2)}, below the cutoff of ${m.cutoff}`));
    } else if (m.hits.length) {
      const list = el("div", "sources");
      m.hits.forEach((h, j) => {
        const c = el("button", "source-chip");
        c.type = "button";
        c.title = `${h.source}, ${h.location}`;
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
    chat.append(row);
  });
  if (thinking) {
    const dots = el("span", "thinking");
    dots.setAttribute("aria-label", "Blush is thinking");
    dots.append(el("i"), el("i"), el("i"));
    chat.append(bubble("blush", el("span", "who", "blush"), dots)[0]);
  }
  chat.scrollTop = chat.scrollHeight;
}

$("ask-form").onsubmit = async (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (!question || state.busy) return;
  const sources = tickedFiles();
  if (!sources.length) { toast(library.files.length ? "Tick at least one file first." : "Add some files first."); return; }
  $("question").value = "";
  state.messages.push({ role: "user", text: question });
  saveChat();
  renderChat(true);
  setBusy(true);
  try {
    const r = await api("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, sources, top_k: prefs.top_k, min_score: prefs.min_score }),
    });
    state.messages.push({ role: "blush", kind: r.kind, text: r.text, hits: r.hits, cutoff: r.cutoff });
    showLimits(r.limits);
    saveChat();
    renderChat();
  } catch (err) {
    state.messages.push({ role: "blush", kind: "error", text: `Something went wrong: ${err.message}`, hits: [] });
    renderChat();
  } finally {
    setBusy(false);
  }
};

$("new-chat").onclick = () => {
  state.messages = [];
  saveChat();
  renderChat();
  $("source").replaceChildren();
  $("source-where").textContent = "Click a citation in an answer to see where it came from.";
  closeDrawers();
};

function showLimits(l) {
  if (l) $("limits").textContent = `${l.left_today} of ${l.per_day} questions left today`;
}

// ---------- source pane ----------
async function openSource(msgIndex, chunkNumber) {
  const hit = state.messages[msgIndex]?.hits?.[chunkNumber - 1];
  if (!hit) return;
  $("source-where").textContent = `${hit.source} · ${hit.location}`;
  openDrawer("source-panel");
  const pane = $("source");
  try {
    const { sections } = await api(`/api/source?file=${encodeURIComponent(hit.source)}`);
    pane.replaceChildren();
    let mark = null;
    for (const s of sections) {
      pane.append(el("span", "section", `── ${s.location} ──`));
      const text = s.text.replace(/\r/g, "");
      const chunk = hit.text.replace(/\r/g, "");
      const at = s.location === hit.location && !mark ? text.indexOf(chunk) : -1;
      if (at >= 0) {
        mark = el("mark", null, chunk);
        pane.append(text.slice(0, at), mark, text.slice(at + chunk.length));
      } else {
        pane.append(text);
      }
      pane.append("\n");
    }
    if (mark) mark.scrollIntoView({ block: "center", behavior: "smooth" });
  } catch (e) {
    pane.textContent = e.message;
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

// ---------- drawers (source on the right, library on small screens) ----------
function openDrawer(id) {
  $(id).classList.add("open");
  if (id === "source-panel") document.body.classList.add("source-open");
  if (id === "sidebar" || matchMedia("(max-width: 860px)").matches) $("scrim").hidden = false;
}
function closeDrawers() {
  $("source-panel").classList.remove("open");
  document.body.classList.remove("source-open");
  $("sidebar").classList.remove("open");
  $("scrim").hidden = true;
}
$("close-source").onclick = closeDrawers;
$("scrim").onclick = closeDrawers;
$("menu-btn").onclick = () => openDrawer("sidebar");
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawers(); });

// ---------- start ----------
applyTheme(prefs.theme);
renderChat();
api("/api/library").then(renderLibrary).catch((e) => toast(e.message));
api("/api/limits").then(showLimits).catch(() => {});
