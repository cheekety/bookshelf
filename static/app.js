"use strict";

const $ = (s, el = document) => el.querySelector(s);
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const state = { books: [], config: {}, query: "", current: null };

// ------------------------------------------------------------------ helpers
async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: opts.body && !(opts.body instanceof Blob) && !(opts.body instanceof File)
      ? { "Content-Type": "application/json", ...(opts.headers || {}) } : opts.headers,
  });
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error(data?.error || res.statusText);
  return data;
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const today = () => new Date().toLocaleDateString("en-CA");
function fmtDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 2600);
}
function hue(str) { let h = 0; for (const c of str) h = (h * 31 + c.charCodeAt(0)) % 360; return h; }
function coverHTML(b) {
  if (b.cover) return `<img src="${esc(b.cover)}" alt="Cover of ${esc(b.title)}" loading="lazy" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'placeholder',innerHTML:this.dataset.ph}))" data-ph="${esc(placeholderInner(b))}">`;
  return `<div class="placeholder" style="${placeholderStyle(b)}">${placeholderInner(b)}</div>`;
}
const placeholderStyle = (b) => { const h = hue(b.title + b.author); return `background:linear-gradient(160deg,hsl(${h} 38% 38%),hsl(${(h + 30) % 360} 42% 24%))`; };
const placeholderInner = (b) => `<b>${esc(b.title)}</b><span>${esc(b.author)}</span>`;
const stars = (n) => (n ? "★".repeat(n) : "");

// tiny, safe markdown (escape first, then format)
function md(src) {
  const lines = esc(src).split("\n");
  let html = "", list = null;
  const inline = (s) => s
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*(?!\s)(.+?)\*/g, "$1<em>$2</em>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
  const close = () => { if (list) { html += `</${list}>`; list = null; } };
  for (const line of lines) {
    let m;
    if ((m = line.match(/^(#{1,3})\s+(.*)/))) { close(); html += `<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`; }
    else if ((m = line.match(/^\s*[-*]\s+(.*)/))) { if (list !== "ul") { close(); html += "<ul>"; list = "ul"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); html += "<ol>"; list = "ol"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = line.match(/^&gt;\s?(.*)/))) { close(); html += `<blockquote>${inline(m[1])}</blockquote>`; }
    else if (!line.trim()) { close(); }
    else { close(); html += `<p>${inline(line)}</p>`; }
  }
  close();
  return html || `<p class="muted">No notes yet.</p>`;
}

// ------------------------------------------------------------------ timeline
function filtered() {
  const q = state.query.trim().toLowerCase();
  if (!q) return state.books;
  return state.books.filter((b) => [b.title, b.author, b.notes, b.tags].join(" ").toLowerCase().includes(q));
}

function renderStats() {
  const y = String(new Date().getFullYear());
  const ym = today().slice(0, 7);
  const thisYear = state.books.filter((b) => b.finished_on?.startsWith(y)).length;
  const thisMonth = state.books.filter((b) => b.finished_on?.startsWith(ym)).length;
  const withNotes = state.books.filter((b) => b.notes?.trim()).length;
  $("#stats").innerHTML = [
    [state.books.length, "books read"], [thisYear, `in ${y}`], [thisMonth, "this month"], [withNotes, "with notes"],
  ].map(([n, l]) => `<div class="stat"><b>${n}</b><span>${l}</span></div>`).join("");
}

function render() {
  renderStats();
  const books = filtered();
  const tl = $("#timeline");
  if (!state.books.length) {
    tl.innerHTML = `<div class="empty"><h2>Your shelf is empty</h2><p>Add the first book you've finished${state.config.calibre ? ", or import from Calibre" : ""}.</p>
      <button class="btn primary" onclick="openAdd()">+ Add book</button></div>`;
    $("#years").innerHTML = "";
    return;
  }
  if (!books.length) { tl.innerHTML = `<div class="empty"><p>No books match “${esc(state.query)}”.</p></div>`; return; }

  // group: year -> month -> books
  const years = new Map();
  for (const b of books) {
    const y = b.finished_on ? b.finished_on.slice(0, 4) : "Undated";
    const m = b.finished_on ? Number(b.finished_on.slice(5, 7)) - 1 : -1;
    if (!years.has(y)) years.set(y, new Map());
    const months = years.get(y);
    if (!months.has(m)) months.set(m, []);
    months.get(m).push(b);
  }

  $("#years").innerHTML = [...years.keys()].map((y) => `<a href="#y-${y}">${y}</a>`).join("");
  tl.innerHTML = [...years].map(([y, months]) => {
    const total = [...months.values()].reduce((n, l) => n + l.length, 0);
    const perMonth = Array.from({ length: 12 }, (_, i) => months.get(i)?.length || 0);
    const max = Math.max(1, ...perMonth);
    const spark = y === "Undated" ? "" : `<div class="spark" title="Books per month">${perMonth.map((n, i) =>
      `<i class="${n ? "" : "zero"}" style="height:${n ? Math.max(15, (n / max) * 100) : 8}%" title="${MONTHS[i]}: ${n}"></i>`).join("")}</div>`;
    return `<section class="year" id="y-${y}">
      <div class="year-head"><h2>${y}</h2><span class="count">${total} book${total === 1 ? "" : "s"}</span>${spark}</div>
      <div class="months">${[...months].map(([m, list]) => `
        <div class="month"><h3>${m >= 0 ? MONTHS[m] : "No date"}${list.length > 1 ? `<small>· ${list.length}</small>` : ""}</h3>
          <div class="shelf">${list.map(bookCard).join("")}</div>
        </div>`).join("")}</div>
    </section>`;
  }).join("");
}

function bookCard(b) {
  return `<button class="book" data-id="${b.id}" title="${esc(b.title)}">
    <div class="cover-wrap">${coverHTML(b)}</div>
    <p class="t">${esc(b.title)}</p>
    <p class="a">${esc(b.author)}</p>
    <div class="d"><time datetime="${esc(b.finished_on || "")}">${esc(fmtDate(b.finished_on))}</time>${b.rating ? `<span class="r">${stars(b.rating)}</span>` : ""}${b.notes?.trim() ? `<span class="has-notes" title="Has notes">✎</span>` : ""}</div>
  </button>`;
}

// ------------------------------------------------------------------ detail
const saver = { timer: null, pending: {} };

function openDetail(id, push = true) {
  const b = state.books.find((x) => x.id === Number(id));
  if (!b) return;
  state.current = b;
  $("#dTitle").value = b.title;
  $("#dAuthor").value = b.author;
  $("#dFinished").value = b.finished_on || "";
  $("#dStarted").value = b.started_on || "";
  $("#dTags").value = b.tags || "";
  $("#dNotes").value = b.notes || "";
  $("#dSource").textContent = b.calibre_id ? `Calibre #${b.calibre_id}` : "";
  $("#saveState").textContent = b.updated_at ? `Last edited ${fmtDate(b.updated_at.slice(0, 10))}` : "";
  setMode("write");
  renderDetailCover(); renderRating();
  show("#detail");
  if (push && location.hash !== `#book/${b.id}`) history.pushState(null, "", `#book/${b.id}`);
}
function renderDetailCover() {
  const b = state.current;
  $("#dCover").innerHTML = b.cover ? coverHTML(b) : `<div class="placeholder" style="${placeholderStyle(b)}">${placeholderInner(b)}</div>`;
  $("#dCoverRemove").hidden = !b.cover;
}
function renderRating() {
  const r = state.current.rating || 0;
  $("#dRating").innerHTML = [1, 2, 3, 4, 5].map((n) =>
    `<button type="button" class="${n <= r ? "on" : ""}" data-n="${n}" role="radio" aria-checked="${n === r}" aria-label="${n} star${n > 1 ? "s" : ""}">★</button>`).join("");
}
function setMode(mode) {
  document.querySelectorAll(".seg button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  $("#dNotes").hidden = mode !== "write";
  $("#dPreview").hidden = mode !== "preview";
  if (mode === "preview") $("#dPreview").innerHTML = md($("#dNotes").value);
}

function queueSave(field, value, delay = 700) {
  if (!state.current) return;
  saver.pending[field] = value;
  saver.id = state.current.id;
  $("#saveState").textContent = "Editing…";
  clearTimeout(saver.timer);
  saver.timer = setTimeout(flushSave, delay);
}
async function flushSave() {
  clearTimeout(saver.timer);
  const patch = saver.pending, id = saver.id;
  saver.pending = {};
  if (!id || !Object.keys(patch).length) return;
  $("#saveState").textContent = "Saving…";
  try {
    const updated = await api(`/api/books/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
    replaceBook(updated);
    if (state.current?.id === id) { state.current = updated; $("#saveState").textContent = "Saved ✓"; }
  } catch (e) {
    $("#saveState").textContent = "Not saved: " + e.message;
    Object.assign(saver.pending, patch, saver.pending); // retry with next edit
  }
}
function replaceBook(b) {
  const i = state.books.findIndex((x) => x.id === b.id);
  if (i >= 0) state.books[i] = b; else state.books.push(b);
  state.books.sort((a, c) => (c.finished_on || "").localeCompare(a.finished_on || "") || c.id - a.id);
  render();
}

// ------------------------------------------------------------------ overlays
function show(sel) { $(sel).hidden = false; document.body.style.overflow = "hidden"; }
async function hide(sel) {
  if (sel === "#detail") {
    await flushSave();
    state.current = null;
    if (location.hash.startsWith("#book/")) history.pushState(null, "", location.pathname + location.search);
  }
  $(sel).hidden = true;
  if (![...document.querySelectorAll(".overlay")].some((o) => !o.hidden)) document.body.style.overflow = "";
}
document.querySelectorAll(".overlay").forEach((o) => {
  o.addEventListener("mousedown", (e) => { if (e.target === o) hide("#" + o.id); });
  o.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => hide("#" + o.id)));
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const open = [...document.querySelectorAll(".overlay")].filter((o) => !o.hidden).pop();
  if (open) hide("#" + open.id);
});

// ------------------------------------------------------------------ add book
function openAdd() {
  const f = $("#addForm");
  f.reset();
  f.finished_on.value = today();
  $("#olResults").innerHTML = "";
  show("#add");
  f.title.focus();
}
window.openAdd = openAdd;

$("#addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const body = Object.fromEntries(new FormData(f));
  try {
    const b = await api("/api/books", { method: "POST", body: JSON.stringify(body) });
    replaceBook(b);
    hide("#add");
    toast(`Added “${b.title}”`);
    openDetail(b.id);
  } catch (err) { toast(err.message); }
});

$("#olSearch").addEventListener("click", async () => {
  const f = $("#addForm");
  const q = [f.title.value, f.author.value].filter(Boolean).join(" ");
  if (!q) return toast("Type a title first");
  const box = $("#olResults");
  box.innerHTML = `<span class="muted">Searching…</span>`;
  try {
    const params = new URLSearchParams({ title: f.title.value, limit: "12", fields: "title,author_name,cover_i,first_publish_year" });
    if (f.author.value) params.set("author", f.author.value);
    const res = await fetch(`https://openlibrary.org/search.json?${params}`);
    const data = await res.json();
    const docs = (data.docs || []).filter((d) => d.cover_i);
    if (!docs.length) { box.innerHTML = `<span class="muted">No covers found.</span>`; return; }
    box.innerHTML = docs.map((d) => `<button type="button" class="ol-pick" data-cover="https://covers.openlibrary.org/b/id/${d.cover_i}-L.jpg"
        data-title="${esc(d.title)}" data-author="${esc((d.author_name || []).join(", "))}">
        <img src="https://covers.openlibrary.org/b/id/${d.cover_i}-M.jpg" alt="" loading="lazy">${esc(d.title)}${d.first_publish_year ? ` (${d.first_publish_year})` : ""}</button>`).join("");
  } catch {
    box.innerHTML = `<span class="muted">Couldn't reach Open Library.</span>`;
  }
});
$("#olResults").addEventListener("click", (e) => {
  const p = e.target.closest(".ol-pick");
  if (!p) return;
  const f = $("#addForm");
  document.querySelectorAll(".ol-pick").forEach((x) => x.classList.toggle("on", x === p));
  f.cover_url.value = p.dataset.cover;
  if (!f.author.value) f.author.value = p.dataset.author;
});

// ------------------------------------------------------------------ detail events
$("#timeline").addEventListener("click", (e) => {
  const b = e.target.closest(".book");
  if (b) openDetail(b.dataset.id);
});
$("#dTitle").addEventListener("input", (e) => e.target.value.trim() && queueSave("title", e.target.value));
$("#dAuthor").addEventListener("input", (e) => queueSave("author", e.target.value));
$("#dTags").addEventListener("input", (e) => queueSave("tags", e.target.value));
$("#dNotes").addEventListener("input", (e) => queueSave("notes", e.target.value, 900));
$("#dFinished").addEventListener("change", (e) => queueSave("finished_on", e.target.value, 0));
$("#dStarted").addEventListener("change", (e) => queueSave("started_on", e.target.value, 0));
$("#dRating").addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (!btn) return;
  const n = Number(btn.dataset.n);
  state.current.rating = state.current.rating === n ? null : n; // click again to clear
  renderRating();
  queueSave("rating", state.current.rating, 0);
});
document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));

$("#dCoverFile").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  try {
    await flushSave();
    const b = await api(`/api/books/${state.current.id}/cover`, { method: "POST", body: file, headers: { "Content-Type": file.type } });
    state.current = b; replaceBook(b); renderDetailCover(); toast("Cover updated");
  } catch (err) { toast(err.message); }
});
$("#dCoverUrlBtn").addEventListener("click", async () => {
  const url = prompt("Image URL for the cover:");
  if (!url) return;
  try {
    await flushSave();
    const b = await api(`/api/books/${state.current.id}`, { method: "PATCH", body: JSON.stringify({ cover_url: url }) });
    state.current = b; replaceBook(b); renderDetailCover();
  } catch (err) { toast(err.message); }
});
$("#dCoverRemove").addEventListener("click", async () => {
  const b = await api(`/api/books/${state.current.id}/cover`, { method: "DELETE" });
  state.current = b; replaceBook(b); renderDetailCover();
});
$("#dDelete").addEventListener("click", async () => {
  const b = state.current;
  if (!confirm(`Delete “${b.title}” and its notes? This cannot be undone.`)) return;
  clearTimeout(saver.timer); saver.pending = {};
  await api(`/api/books/${b.id}`, { method: "DELETE" });
  state.books = state.books.filter((x) => x.id !== b.id);
  render(); hide("#detail"); toast("Deleted");
});

// ------------------------------------------------------------------ calibre
let calTimer;
async function calSearch() {
  const q = $("#calSearch").value.trim();
  const box = $("#calResults");
  try {
    const rows = await api(`/api/calibre/search?q=${encodeURIComponent(q)}`);
    $("#calHint").textContent = rows.length ? (q ? "" : "Most recently added to Calibre:") : "No matches in Calibre.";
    box.innerHTML = rows.map((r) => `<div class="cal-item">
      <div class="cover-wrap">${coverHTML({ ...r, author: r.author || "" })}</div>
      <span class="t">${esc(r.title)}</span><span class="a">${esc(r.author || "")}${r.read_date ? ` · read ${esc(fmtDate(r.read_date))}` : ""}</span>
      ${r.local_id ? `<button class="btn small ghost" data-open="${r.local_id}">On shelf ✓</button>` : `<button class="btn small primary" data-import="${r.id}">Add to shelf</button>`}
    </div>`).join("");
  } catch (e) { $("#calHint").textContent = e.message; box.innerHTML = ""; }
}
$("#calibreBtn").addEventListener("click", () => {
  $("#calDate").value = today();
  show("#calibre"); calSearch(); $("#calSearch").focus();
});
$("#calSearch").addEventListener("input", () => { clearTimeout(calTimer); calTimer = setTimeout(calSearch, 250); });
$("#calResults").addEventListener("click", async (e) => {
  const imp = e.target.closest("[data-import]"), op = e.target.closest("[data-open]");
  if (op) { hide("#calibre"); openDetail(op.dataset.open); return; }
  if (!imp) return;
  imp.disabled = true;
  try {
    const [b] = await api("/api/calibre/import", { method: "POST", body: JSON.stringify({ ids: [Number(imp.dataset.import)], finished_on: $("#calDate").value }) });
    replaceBook(b);
    imp.outerHTML = `<button class="btn small ghost" data-open="${b.id}">On shelf ✓</button>`;
    toast(`Added “${b.title}”`);
  } catch (err) { imp.disabled = false; toast(err.message); }
});
$("#calSync").addEventListener("click", async () => {
  try {
    const r = await api("/api/calibre/sync", { method: "POST" });
    await load(); calSearch();
    toast(`Synced ${r.synced} book${r.synced === 1 ? "" : "s"} from Calibre`);
  } catch (err) { toast(err.message); }
});

// ------------------------------------------------------------------ boot
$("#addBtn").addEventListener("click", openAdd);
$("#search").addEventListener("input", (e) => { state.query = e.target.value; render(); });
window.addEventListener("popstate", route);
window.addEventListener("beforeunload", () => { if (Object.keys(saver.pending).length) flushSave(); });

function route() {
  const m = location.hash.match(/^#book\/(\d+)/);
  if (m) openDetail(m[1], false);
  else if (!$("#detail").hidden) { $("#detail").hidden = true; document.body.style.overflow = ""; flushSave(); state.current = null; }
}
async function load() {
  state.books = await api("/api/books");
  render();
}
(async function init() {
  try {
    state.config = await api("/api/config");
    $("#calibreBtn").hidden = !state.config.calibre;
    $("#calSync").hidden = !state.config.calibre_read_column;
    await load();
    route();
  } catch (e) {
    $("#timeline").innerHTML = `<div class="empty"><h2>Couldn't load your shelf</h2><p>${esc(e.message)}</p></div>`;
  }
})();
