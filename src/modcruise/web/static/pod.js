// The printable plan of the day: fetches /api/pod for the chosen day and
// coordinate format, renders the table, saves the notes on blur. Item notes
// show as a line under their row when toggled on. The LaTeX button downloads
// the same table as a .tex file for further editing.

import { fmtClock } from "./items.js";

const params = new URLSearchParams(window.location.search);
let day = params.get("day") || new Date().toISOString().slice(0, 10);
let coords = params.get("coords") || "dm";
let itemNotes = params.get("notes") === "1";

const dayInput = document.getElementById("day");
const tbody = document.querySelector("#table tbody");
const notes = document.getElementById("notes");

function cell(text, cls) {
  const td = document.createElement("td");
  td.textContent = text ?? "";
  if (cls) td.className = cls;
  return td;
}

async function load() {
  dayInput.value = day;
  for (const b of document.querySelectorAll("[data-coords]")) {
    b.classList.toggle("on", b.dataset.coords === coords);
  }
  document.getElementById("item-notes").classList.toggle("on", itemNotes);
  history.replaceState(null, "", `?day=${day}&coords=${coords}${itemNotes ? "&notes=1" : ""}`);
  const r = await fetch(`/api/pod?day=${day}&coords=${coords}`);
  if (!r.ok) {
    document.getElementById("meta").textContent = `cannot build the plan: ${await r.text()}`;
    tbody.replaceChildren();
    return;
  }
  const data = await r.json();
  const h = data.header;
  const d = new Date(`${day}T00:00:00Z`);
  const weekday = d.toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" });
  document.getElementById("title").textContent = `Plan of the day — ${weekday} ${day}`;
  const off = h.utc_offset_hours;
  const offText = off === 0 ? "local = UTC" : `local = UTC${off > 0 ? "+" : "−"}${Math.abs(off)}`;
  document.getElementById("meta").textContent =
    `${h.ship} · cruise ${h.cruise_id} · plan v${h.version ?? "?"}` +
    (h.saved_at ? ` (${fmtClock(h.saved_at)} UTC)` : "") +
    ` · times UTC · ${offText}`;
  tbody.replaceChildren(
    ...data.rows.flatMap((row) => {
      const tr = document.createElement("tr");
      if (row.transit) tr.className = "transit";
      tr.append(
        cell(fmtClock(row.time)),
        cell(row.label),
        cell(row.work),
        cell(row.lat),
        cell(row.lon),
        cell(row.depth),
        cell(row.duration_hours == null ? "" : `${row.duration_hours.toFixed(1)} h`),
      );
      if (!itemNotes || !row.note) return [tr];
      tr.classList.add("has-note");
      const noteTr = document.createElement("tr");
      noteTr.className = "item-note";
      const td = cell(row.note);
      noteTr.append(cell(""), td);
      td.colSpan = 6;
      return [tr, noteTr];
    }),
  );
  notes.value = data.notes || "";
  document.getElementById("notes-print").textContent = data.notes || "";
}

dayInput.addEventListener("change", () => {
  day = dayInput.value;
  load();
});
for (const b of document.querySelectorAll("[data-coords]")) {
  b.addEventListener("click", () => {
    coords = b.dataset.coords;
    load();
  });
}
// The save's outcome goes to #notes-status, so a lost session or a dead server
// never leaves the printout looking saved. `saving` never rejects.
const notesStatus = document.getElementById("notes-status");
let saving = Promise.resolve(null);
notes.addEventListener("blur", () => {
  saving = fetch("/api/pod/notes", {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ day, notes: notes.value }),
  })
    .then((response) => {
      if (response.ok) {
        notesStatus.textContent = "";
        document.getElementById("notes-print").textContent = notes.value;
      } else if (response.status === 401) {
        notesStatus.textContent = "notes not saved: login required";
      } else {
        notesStatus.textContent = `notes not saved: HTTP ${response.status}`;
      }
      return response;
    })
    .catch((e) => {
      notesStatus.textContent = `notes not saved: ${e.message}`;
      return null;
    });
});
document.getElementById("item-notes").addEventListener("click", () => {
  itemNotes = !itemNotes;
  load();
});
// the print copy follows the textarea even when printing starts mid-typing (Ctrl+P)
window.addEventListener("beforeprint", () => {
  document.getElementById("notes-print").textContent = notes.value;
});
document.getElementById("print").addEventListener("click", () => {
  notes.blur(); // save first, so the printout and the stored notes agree
  window.print();
});
// wait for a notes save the click's blur started, so the file carries them
document.getElementById("latex").addEventListener("click", async () => {
  await saving;
  window.location.href = `/api/pod.tex?day=${day}&coords=${coords}&notes=${itemNotes}`;
});

load();
