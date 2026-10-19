// The import dialog: paste or pick a file, parse it on the server, look at
// the counts, and add the items after the selected one in one undo step.

const FORMATS = ["text", "csv", "kml", "geojson"];
const AS = ["station", "hazard"];
const EXT_FORMAT = { csv: "csv", txt: "text", kml: "kml", geojson: "geojson", json: "geojson" };

const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
};

let dialog = null;

export function closeImportDialog() {
  dialog?.remove();
  dialog = null;
}

export function openImportDialog({ state, api, banner }) {
  closeImportDialog();
  let parsed = null;
  const format = el("select", {}, ...FORMATS.map((f) => el("option", { value: f }, f)));
  const as = el("select", {}, ...AS.map((f) => el("option", { value: f }, f)));
  const text = el("textarea", { placeholder: "paste a station list, CSV, KML, or GeoJSON" });
  const file = el("input", { type: "file", accept: ".csv,.txt,.kml,.geojson,.json" });
  const info = el("div", { class: "hint" }, "paste or choose a file, then parse");
  const add = el("button", { class: "tool", disabled: "" }, "add");
  file.addEventListener("change", async () => {
    const f = file.files?.[0];
    if (!f) return;
    text.value = await f.text();
    const ext = f.name.split(".").pop().toLowerCase();
    if (EXT_FORMAT[ext]) format.value = EXT_FORMAT[ext];
    parsed = null;
    add.disabled = true;
    info.textContent = `${f.name} loaded, ${text.value.length} characters`;
  });
  async function parse() {
    info.textContent = "parsing…";
    try {
      parsed = await api.importItems(format.value, as.value, text.value);
    } catch (e) {
      parsed = null;
      add.disabled = true;
      info.textContent = e.message;
      return;
    }
    const kinds = {};
    for (const it of parsed.items) kinds[it.kind] = (kinds[it.kind] ?? 0) + 1;
    const summary = Object.entries(kinds).map(([k, n]) => `${n} ${k}${n === 1 ? "" : "s"}`).join(", ") || "no items";
    info.replaceChildren(`${summary}, ${parsed.skipped} skipped`);
    for (const m of parsed.messages ?? []) info.append(el("div", {}, m));
    add.disabled = parsed.items.length === 0;
    add.textContent = `add ${parsed.items.length}`;
  }
  add.addEventListener("click", () => {
    if (!parsed?.items.length) return;
    const items = parsed.items;
    state.apply("import", (p) => {
      const sel = [...state.selection][0];
      const idx = sel ? p.items.findIndex((it) => it.id === sel) : -1;
      p.items.splice(idx >= 0 ? idx + 1 : p.items.length, 0, ...items);
    });
    banner?.(`imported ${items.length} items, ${parsed.skipped} skipped`, 4000);
    closeImportDialog();
  });
  dialog = el(
    "div",
    { class: "dialog" },
    el("h4", {}, "Import"),
    el("div", { class: "tools" }, "format ", format, " as ", as, " ", file),
    text,
    info,
    el("div", { class: "tools" }, el("button", { class: "tool", onclick: parse }, "parse"), add, el("button", { class: "tool", onclick: closeImportDialog }, "cancel")),
  );
  document.body.append(dialog);
  return dialog;
}
