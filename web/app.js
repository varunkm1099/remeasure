import { T } from "./text.js";

const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
let lang = localStorage.getItem("lang") || ((navigator.language || "").startsWith("de") ? "de" : "en");
const t = (key, vars = {}) => String(T[lang][key] ?? key).replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");
const num = (v) => (lang === "de" ? String(v).replace(".", ",") : String(v));

const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

// ---- state -----------------------------------------------------------------------------------------
const state = {
  demo: true, report: null, entries: [], images: { old: [], new: [] }, rev: "new", page: 0, group: "verify",
  selected: null, files: { old: null, new: null, results: null }, numbers: null,
};

// One list for everything the user has to act on: characteristics, texts, and unexplained drawing changes.
function toEntries(report) {
  const out = report.items.map((i) => ({ id: "b" + i.balloon, group: i.action, item: i, old: i.old, new: i.new }));
  const plain = report.notes.filter((n) => !(n.old || n.new).title);
  const title = report.notes.filter((n) => (n.old || n.new).title);
  plain.forEach((n, k) => out.push({ id: "n" + k, group: "review", note: n, old: n.old, new: n.new }));
  const open = report.regions.filter((r) => r.near === null).map((r) => ({ ...r }));
  const hit = (a, b) => a.page === b.page && a.bbox[0] < b.bbox[2] + 6 && b.bbox[0] < a.bbox[2] + 6 && a.bbox[1] < b.bbox[3] + 6 && b.bbox[1] < a.bbox[3] + 6;
  const inTitle = (r) => title.some((n) => [n.old, n.new].some((x) => x && hit(r, x)));
  const used = new Set();
  open.forEach((r, k) => {
    if (used.has(k) || inTitle(r)) return;
    const partner = open.findIndex((q, j) => j > k && !used.has(j) && q.side !== r.side && hit(q, r));
    if (partner >= 0) used.add(partner);
    const pair = { [r.side]: r, ...(partner >= 0 ? { [open[partner].side]: open[partner] } : {}) };
    out.push({ id: "r" + k, group: "review", region: r, old: pair.old || null, new: pair.new || null });
  });
  if (title.length) out.push({ id: "title", group: "review", title, old: box(title.map((n) => n.old)), new: box(title.map((n) => n.new)) });
  return out;
}
function box(notes) {
  const b = notes.filter(Boolean);
  if (!b.length) return null;
  const f = (k, g) => Math[g](...b.map((n) => n.bbox[k]));
  return { page: b[0].page, bbox: [f(0, "min"), f(1, "min"), f(2, "max"), f(3, "max")] };
}

// ---- list ------------------------------------------------------------------------------------------
const GROUPS = ["verify", "review", "retire", "carry"];

function renderCounts() {
  $("counts").replaceChildren(...GROUPS.map((g) => {
    const b = el("button", g);
    b.type = "button";
    b.setAttribute("aria-pressed", state.group === g);
    b.append(el("b", "", state.entries.filter((e) => e.group === g).length), document.createTextNode(t("c_" + g)));
    b.onclick = () => { state.group = g; state.selected = null; render(); };
    return b;
  }));
}

function change(from, to) {
  const spec = el("span", "spec");
  spec.translate = false;
  if (from && to && from !== to) spec.append(el("s", "", from), document.createTextNode(" → " + to));
  else spec.append(document.createTextNode(to || from));
  return spec;
}

function describe(entry) {
  const body = el("span");
  const { item, note, region, title } = entry;
  const line = (cls, text) => { const s = el("div", cls, text); body.append(s); };
  if (item) {
    body.append(change(item.old && item.old.spec, item.new && item.new.spec));
    const extra = item.reasons.filter((r) => ["general", "count", "datums", "detail", "type", "text"].includes(r)).map((r) => t("r_" + r));
    if (item.reasons.includes("ink")) line("why", t("r_ink"));
    else line("why", t("ch_" + item.change) + (extra.length ? ", " + extra.join(", ") : ""));
    const a = item.new && item.new.limits, b = item.old && item.old.limits;
    if (a) {
      const moved = b && (a[0] !== b[0] || a[1] !== b[1]);
      line("why", t(moved ? "limits_were" : "limits", { a: num(a[0]), b: num(a[1]), c: b && num(b[0]), d: b && num(b[1]) }));
    } else if (item.new && ["unknown"].includes(item.new.source)) line("why", t("no_limits"));
    if (item.action === "verify" && item.old && (item.measured.length || item.stock === "no data"))
      line("stock " + item.stock.replace(" ", "-"), t("st_" + item.stock, { v: item.measured.map(num).join("; ") }));
  } else if (note) {
    body.append(change(note.old && note.old.text, note.new && note.new.text));
    line("why", t(note.change === "changed" ? "note" : "note_" + note.change));
  } else if (region) {
    body.append(el("span", "spec", t("region")));
    line("why", t("region_" + region.side));
  } else {
    body.append(el("span", "spec", t("titleblock")));
    title.forEach((n) => line("why", `${n.old ? n.old.text : "–"} → ${n.new ? n.new.text : "–"}`));
  }
  return body;
}

function renderRows() {
  const list = state.entries.filter((e) => e.group === state.group);
  if (!list.length) return $("rows").replaceChildren(el("p", "empty", t("empty")));
  $("rows").replaceChildren(...list.map((e) => {
    const row = el("button", "row" + (e.id === state.selected ? " on" : ""));
    row.type = "button";
    row.dataset.id = e.id;
    row.append(el("span", "num " + e.group, e.item ? e.item.balloon : "!"), describe(e));
    row.onclick = () => select(e.id, true);
    return row;
  }));
}

function renderWarnings() {
  const r = state.report;
  const seen = new Set();
  $("warnings").replaceChildren(...r.warnings.flatMap((w) => {
    const key = w.startsWith("unreadable") ? "unreadable" : w;
    if (seen.has(key)) return [];
    seen.add(key);
    return [el("p", "warn", t("w_" + key, { a: r.general.old || "–", b: r.general.new || "–" }))];
  }));
}

// ---- sheet -----------------------------------------------------------------------------------------
const cam = { k: 1, x: 0, y: 0 };
const size = () => (state.report.pages[state.rev][state.page] || state.report.pages.new[0]);

function place(glide) {
  const paper = $("paper"), [w, h] = size();
  paper.classList.toggle("glide", !!glide);
  paper.style.width = w + "px";
  paper.style.height = h + "px";
  paper.style.transform = `translate(${cam.x}px, ${cam.y}px) scale(${cam.k})`;
}
function fit(glide = true) {
  const v = $("view").getBoundingClientRect(), [w, h] = size();
  cam.k = Math.min(v.width / w, v.height / h) * 0.98;
  cam.x = (v.width - w * cam.k) / 2;
  cam.y = (v.height - h * cam.k) / 2;
  place(glide);
}
function zoom(f, cx, cy, glide) {
  const v = $("view").getBoundingClientRect();
  cx ??= v.width / 2; cy ??= v.height / 2;
  const k = Math.min(8, Math.max(0.15, cam.k * f));
  cam.x = cx - ((cx - cam.x) * k) / cam.k;
  cam.y = cy - ((cy - cam.y) * k) / cam.k;
  cam.k = k;
  place(glide);
}
// First view: the area that holds the callouts, not the empty part of the sheet.
function fitContent() {
  const all = state.entries.map((e) => e.item && e[state.rev]).filter((x) => x && x.page === state.page).map((x) => x.bbox);
  if (all.length < 3) return fit(false);
  const edge = (k, f) => f(...all.map((b) => b[k]));
  lookAt([edge(0, Math.min), edge(1, Math.min), edge(2, Math.max), edge(3, Math.max)], 50, 40, false);
}
function lookAt(bbox, mx = 260, my = 190, glide = true) {
  const v = $("view").getBoundingClientRect();
  cam.k = Math.min(3.2, v.width / (bbox[2] - bbox[0] + mx), v.height / (bbox[3] - bbox[1] + my));
  cam.x = v.width / 2 - ((bbox[0] + bbox[2]) / 2) * cam.k;
  cam.y = v.height / 2 - ((bbox[1] + bbox[3]) / 2) * cam.k;
  place(glide);
}

function renderSheet() {
  const [w, h] = size();
  $("img").src = state.images[state.rev][state.page] || "";
  $("img").alt = t("rev_" + state.rev);
  const svg = $("marks");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.replaceChildren();
  for (const e of state.entries) {
    const at = e[state.rev];
    if (!at || at.page !== state.page) continue;
    if (e.group !== state.group && e.id !== state.selected && !(state.group !== "carry" && e.item && e.group !== "carry")) continue;
    const [x0, y0, x1, y1] = at.bbox;
    const g = document.createElementNS(NS, "g");
    g.setAttribute("class", `mark ${e.group}${e.id === state.selected ? " on" : ""}`);
    const make = (tag, attrs) => {
      const n = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
      g.append(n);
      return n;
    };
    make("rect", { x: x0 - 3, y: y0 - 3, width: x1 - x0 + 6, height: y1 - y0 + 6, rx: 2 });
    make("circle", { cx: x0 - 11, cy: y0 - 5, r: 7.5 });
    make("text", { x: x0 - 11, y: y0 - 2.2 }).textContent = e.item ? e.item.balloon : "!";
    g.addEventListener("click", () => select(e.id, false));
    svg.append(g);
  }
  document.querySelectorAll("#revs button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.rev === state.rev));
  const count = Math.max(state.report.pages.old.length, state.report.pages.new.length);
  $("page").hidden = count < 2;
  $("page").replaceChildren(...Array.from({ length: count }, (_, i) => new Option(t("page", { n: i + 1 }), i, false, i === state.page)));
}

function select(id, move) {
  const e = state.entries.find((x) => x.id === id);
  state.selected = id;
  state.group = e.group;
  if (!e[state.rev]) state.rev = state.rev === "new" ? "old" : "new";
  state.page = e[state.rev].page;
  render();
  if (move) lookAt(e[state.rev].bbox);
  else document.querySelector(`.row[data-id="${id}"]`)?.scrollIntoView({ block: "nearest" });
}

// ---- texts -----------------------------------------------------------------------------------------
function renderTexts() {
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-t]").forEach((n) => { n.textContent = t(n.dataset.t); });
  $("lang").textContent = t("other");
  $("legend").textContent = t("legend");
  $("name-old").textContent = state.files.old?.name || (state.demo ? t("example", { r: "A" }) : t("choose"));
  $("name-new").textContent = state.files.new?.name || (state.demo ? t("example", { r: "B" }) : t("choose"));
  $("name-results").textContent = state.files.results?.name || (state.demo ? t("example_csv") : t("choose"));
  $("demo").hidden = state.demo;
  $("limits").replaceChildren(...T[lang].limits_list.map((x) => el("li", "", x)));
  const n = state.numbers;
  if (!n) return;
  const head = el("tr");
  ["th_set", "th_pairs", "th_changes", "th_missed", "th_diff", "th_false"].forEach((k) => head.append(el("th", "", t(k))));
  const body = n.rows.map((r) => {
    const tr = el("tr");
    tr.append(el("th", "", t("g_" + r.group)));
    [r.pairs, r.changes, r.missed, r.diff, r.wrong].forEach((v) => tr.append(el("td", "", v ?? "–")));
    return tr;
  });
  const thead = el("thead"), tbody = el("tbody");
  thead.append(head);
  tbody.append(...body);
  $("table").replaceChildren(thead, tbody);
  document.querySelector('[data-t="num_after"]').textContent = t("num_after", { f: n.claude.found, n: n.claude.changes });
}

function render() {
  if (!state.report) return;
  renderCounts();
  renderRows();
  renderWarnings();
  renderSheet();
}

// ---- comparing the user's files --------------------------------------------------------------------
let worker, waiting, pdfjs;
function engine() {
  if (!worker) {
    worker = new Worker("worker.js", { type: "module" });
    worker.onmessage = ({ data }) => (data.type === "error" ? waiting?.reject(new Error(data.message)) : waiting?.resolve(data));
    worker.onerror = (e) => waiting?.reject(new Error(e.message || "worker"));
  }
  return worker;
}
const call = (msg, transfer = []) => new Promise((resolve, reject) => { waiting = { resolve, reject }; engine().postMessage(msg, transfer); });

function status(text, bad) {
  document.querySelector(".bench").inert = !!text; // while files are loading or broken, the old result must not pass for theirs
  $("status").hidden = !text;
  $("status").textContent = text || "";
  $("status").classList.toggle("bad", !!bad);
}

async function openPdf(data) {
  if (!pdfjs) {
    pdfjs = await import("./vendor/pdfjs/pdf.min.mjs");
    pdfjs.GlobalWorkerOptions.workerSrc = "vendor/pdfjs/pdf.worker.min.mjs";
  }
  const base = new URL("vendor/pdfjs/", location.href).href;
  return pdfjs.getDocument({ data: data.slice(), standardFontDataUrl: base + "standard_fonts/", cMapUrl: base + "cmaps/", cMapPacked: true, wasmUrl: base + "wasm/", isEvalSupported: false }).promise;
}

const SCALE = 3, MAX_PIXELS = 24e6; // same rule as remeasure.visual.pick_scale
async function pageSizes(doc) {
  const out = [];
  for (let i = 1; i <= doc.numPages; i++) { const v = (await doc.getPage(i)).getViewport({ scale: 1 }); out.push(v.width * v.height); }
  return out;
}
async function draw(doc, scale) {
  const grey = [], urls = [];
  for (let i = 1; i <= doc.numPages; i++) {
    const page = await doc.getPage(i), viewport = page.getViewport({ scale });
    const canvas = document.createElement("canvas");
    canvas.width = Math.ceil(viewport.width);
    canvas.height = Math.ceil(viewport.height);
    const ctx = canvas.getContext("2d", { willReadFrequently: true, alpha: false });
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    await page.render({ canvas, canvasContext: ctx, viewport, background: "#fff" }).promise;
    const px = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    const g = new Uint8Array(canvas.width * canvas.height);
    for (let p = 0, q = 0; p < g.length; p++, q += 4) g[p] = (px[q] * 299 + px[q + 1] * 587 + px[q + 2] * 114) / 1000;
    grey.push({ data: g, width: canvas.width, height: canvas.height });
    const blob = await new Promise((r) => canvas.toBlob(r, "image/png"));
    urls.push(URL.createObjectURL(blob));
    canvas.width = canvas.height = 0;
  }
  return { grey, urls };
}

let running = 0;
async function compareFiles() {
  const { old, new: fresh, results } = state.files;
  if (!old || !fresh) return status(t("s_need"));
  const run = ++running;
  try {
    status(t("s_boot"));
    const [a, b, csv] = await Promise.all([old.arrayBuffer(), fresh.arrayBuffer(), results ? results.text() : ""]);
    const bytes = [new Uint8Array(a), new Uint8Array(b)];
    let docs;
    try { docs = await Promise.all(bytes.map(openPdf)); } catch { return status(t("e_open"), true); }
    await call({ type: "boot" });
    if (run !== running) return;
    status(t("s_render"));
    const areas = (await Promise.all(docs.map(pageSizes))).flat();
    const scale = Math.min(SCALE, Math.sqrt(MAX_PIXELS / Math.max(...areas)));
    const drawnOld = await draw(docs[0], scale), drawnNew = await draw(docs[1], scale);
    if (run !== running) return;
    status(t("s_compare"));
    const { report } = await call({ type: "run", old: bytes[0], new: bytes[1], pagesOld: drawnOld.grey, pagesNew: drawnNew.grey, scale, results: csv });
    if (run !== running) return;
    [...state.images.old, ...state.images.new].forEach((u) => u.startsWith("blob:") && URL.revokeObjectURL(u));
    show(report, { old: drawnOld.urls, new: drawnNew.urls }, false);
    status("");
  } catch (err) {
    status(t("e_run") + err.message, true);
  }
}

function show(report, images, demo) {
  Object.assign(state, { report, images, demo, entries: toEntries(report), rev: "new", page: 0, selected: null });
  state.group = GROUPS.find((g) => state.entries.some((e) => e.group === g)) || "carry";
  renderTexts();
  render();
  fitContent();
}

async function showDemo() {
  running++;
  state.files = { old: null, new: null, results: null };
  document.querySelectorAll(".drop input").forEach((i) => { i.value = ""; });
  status("");
  const report = await (await fetch("demo/report.json")).json();
  show(report, { old: ["demo/revA.png"], new: ["demo/revB.png"] }, true);
}

function take(slot, file) {
  if (!file) return;
  if (state.demo) state.demo = false;
  state.files[slot] = file;
  renderTexts();
  compareFiles();
}

// ---- export ----------------------------------------------------------------------------------------
function save(name, rows) {
  // German Excel separates with semicolons and reads 13.9 as a date, so numbers get a decimal comma there.
  const number = /^[+-]?\d+(\.\d+)?(; [+-]?\d+(\.\d+)?)*$/;
  const cell = (v) => { let s = String(v ?? ""); if (number.test(s)) { if (lang === "de") s = s.replaceAll(".", ","); } else if (/^[=@+\-\t]/.test(s)) s = "'" + s; return /[",\n;]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s; };
  const blob = new Blob(["\ufeff" + rows.map((r) => r.map(cell).join(lang === "de" ? ";" : ",")).join("\r\n")], { type: "text/csv" });
  const a = el("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
$("csv").onclick = () => save("remeasure.csv", [
  T[lang].csv_head,
  ...state.entries.filter((e) => e.item).map(({ item: i }) => [i.balloon, t("c_" + i.action), i.old?.spec, i.new?.spec, i.new?.limits?.[0], i.new?.limits?.[1], t("ch_" + i.change), i.measured.join("; "), i.stock === "n/a" ? "" : t("csv_" + i.stock)]),
  ...state.entries.filter((e) => !e.item).map((e) => ["", t("c_review"), ...["old", "new"].map((k) => (e.title || [e.note]).map((n) => n?.[k]?.text).filter(Boolean).join(" | ")), "", "", e.region ? t("region") : e.title ? t("titleblock") : t("note"), "", ""]),
]);
$("template").onclick = () => save("measured-values.csv", [T[lang].csv_template, ...state.report.items.filter((i) => i.old).map((i) => [i.balloon, i.old.spec, i.measured.join("; ")])]);

// ---- events ----------------------------------------------------------------------------------------
$("lang").onclick = () => { lang = lang === "de" ? "en" : "de"; localStorage.setItem("lang", lang); renderTexts(); render(); };
$("demo").onclick = showDemo;
$("fit").onclick = () => fit();
$("in").onclick = () => zoom(1.4, undefined, undefined, true);
$("out").onclick = () => zoom(1 / 1.4, undefined, undefined, true);
$("page").onchange = (e) => { state.page = Number(e.target.value); state.selected = null; render(); fit(); };
document.querySelectorAll("#revs button").forEach((b) => { b.onclick = () => { state.rev = b.dataset.rev; if (!size()) state.page = 0; renderSheet(); place(); }; });
document.querySelectorAll(".drop").forEach((d) => {
  d.querySelector("input").onchange = (e) => take(d.dataset.slot, e.target.files[0]);
  for (const type of ["dragenter", "dragover"]) d.addEventListener(type, (e) => { e.preventDefault(); d.classList.add("over"); });
  for (const type of ["dragleave", "drop"]) d.addEventListener(type, () => d.classList.remove("over"));
  d.addEventListener("drop", (e) => { e.preventDefault(); take(d.dataset.slot, e.dataTransfer.files[0]); });
});

const view = $("view"), fingers = new Map();
view.addEventListener("wheel", (e) => {
  if (!e.ctrlKey && !e.metaKey) return; // plain scrolling moves the page, Ctrl or pinch zooms the sheet
  e.preventDefault();
  const r = view.getBoundingClientRect();
  zoom(Math.exp(-e.deltaY * 0.0016), e.clientX - r.left, e.clientY - r.top);
}, { passive: false });
view.addEventListener("pointerdown", (e) => { fingers.set(e.pointerId, [e.clientX, e.clientY]); });
view.addEventListener("pointermove", (e) => {
  const last = fingers.get(e.pointerId);
  if (!last) return;
  if (fingers.size === 1) {
    if (!view.hasPointerCapture(e.pointerId) && Math.hypot(e.clientX - last[0], e.clientY - last[1]) < 4) return;
    view.setPointerCapture(e.pointerId);
    cam.x += e.clientX - last[0];
    cam.y += e.clientY - last[1];
    place();
  } else {
    const other = [...fingers].find(([id]) => id !== e.pointerId)[1], r = view.getBoundingClientRect();
    const before = Math.hypot(last[0] - other[0], last[1] - other[1]), after = Math.hypot(e.clientX - other[0], e.clientY - other[1]);
    if (before > 0) zoom(after / before, other[0] - r.left, other[1] - r.top);
  }
  fingers.set(e.pointerId, [e.clientX, e.clientY]);
});
for (const type of ["pointerup", "pointercancel", "pointerleave"]) view.addEventListener(type, (e) => fingers.delete(e.pointerId));
addEventListener("resize", () => state.report && fitContent());

renderTexts();
showDemo();
fetch("numbers.json").then((r) => r.json()).then((n) => { state.numbers = n; renderTexts(); });
