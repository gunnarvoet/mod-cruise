// Tools on top of the editing modes: measure, transect, scratch drawings, the
// depth profile strip, and the map snapshot. Loaded by app.js after editing.js.

import { bearingDeg, distanceNm, intermediate, parseCoord, formatLat, formatLon } from "./geo.js";
import { KIND_PREFIX, itemPositions, newItem, nextName } from "./items.js";
import { renderProfile } from "./profile.js";

const EMPTY = { type: "FeatureCollection", features: [] };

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

function lineFC(latlons, label) {
  const coords = latlons.map(([a, b]) => [b, a]);
  const features = [];
  if (coords.length > 1) features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } });
  coords.forEach((c, k) => features.push({ type: "Feature", properties: k === coords.length - 1 && label ? { label } : {}, geometry: { type: "Point", coordinates: c } }));
  return { type: "FeatureCollection", features };
}

export function setupTools(editor) {
  const { state, handle, api, cruise } = editor;
  const map = handle.map;
  const strip = document.getElementById("strip");

  // ----- measure -----------------------------------------------------------

  let measureA = null;
  editor.registerMode("measure", {
    label: "measure",
    title: "click two points for distance and bearing",
    onEnter: () => (measureA = null),
    onClick: ({ lat, lng }) => {
      if (!measureA) {
        measureA = [lat, lng];
        handle.setPreview(lineFC([measureA]));
        return;
      }
      const d = distanceNm(measureA[0], measureA[1], lat, lng);
      const b = bearingDeg(measureA[0], measureA[1], lat, lng);
      handle.setPreview(lineFC([measureA, [lat, lng]], `${d.toFixed(2)} nm, ${b.toFixed(0)}°`));
      editor.lastMeasure = { distance_nm: d, bearing_deg: b };
      measureA = null;
    },
    onMouseMove: ({ lat, lng }) => {
      if (!measureA) return;
      const d = distanceNm(measureA[0], measureA[1], lat, lng);
      const b = bearingDeg(measureA[0], measureA[1], lat, lng);
      handle.setPreview(lineFC([measureA, [lat, lng]], `${d.toFixed(2)} nm, ${b.toFixed(0)}°`));
    },
  });

  // ----- transect ----------------------------------------------------------

  let dialog = null;
  function closeDialog() {
    dialog?.remove();
    dialog = null;
    handle.setPreview(EMPTY);
  }

  // Names continue after the highest existing number with that prefix.
  function transectStations(a, b, count, prefix, template) {
    const out = [];
    const first = parseInt(nextName(state.plan, prefix).slice(prefix.length), 10);
    for (let k = 0; k < count; k++) {
      const f = count === 1 ? 0 : k / (count - 1);
      const [lat, lon] = intermediate(a[0], a[1], b[0], b[1], f);
      const item = newItem("station", `${prefix}${String(first + k).padStart(2, "0")}`, lat, lon);
      item.work = [structuredClone(template)];
      out.push(item);
    }
    return out;
  }

  function openTransect() {
    closeDialog();
    const sel = [...state.selection].map((id) => state.plan.items.find((i) => i.id === id)).filter(Boolean);
    const tow = sel.find((i) => i.kind === "tow");
    const pts = tow ? [[tow.start.lat, tow.start.lon], [tow.end.lat, tow.end.lon]] : sel.filter((i) => i.position).slice(0, 2).map((i) => [i.position.lat, i.position.lon]);
    const fields = {};
    const coord = (key, value) => {
      const input = el("input", { size: "12", value: value == null ? "" : String(value) });
      fields[key] = input;
      input.addEventListener("input", preview);
      return input;
    };
    const num = (key, value, step) => {
      const input = el("input", { type: "number", step: String(step), value: String(value) });
      fields[key] = input;
      input.addEventListener("input", preview);
      return input;
    };
    const count = num("count", 5, 1);
    const spacing = num("spacing", "", 0.1);
    const prefix = el("input", { size: "4", value: KIND_PREFIX.station });
    fields.prefix = prefix;
    const kind = el("select", {}, ...["ctd", "micro", "custom"].map((k) => el("option", { value: k }, k)));
    const hours = num("hours", 1, 0.1);
    const read = () => {
      const a = [parseCoord(fields.lat1.value), parseCoord(fields.lon1.value)];
      const b = [parseCoord(fields.lat2.value), parseCoord(fields.lon2.value)];
      let n = Number(count.value);
      const sp = Number(spacing.value);
      if (sp > 0) n = Math.max(2, Math.round(distanceNm(a[0], a[1], b[0], b[1]) / sp) + 1);
      const template = { kind: kind.value, cast_depth: null, bottles: null, profiles: null, hours: kind.value === "custom" ? Number(hours.value) : null, label: "" };
      return { a, b, n, template };
    };
    function preview() {
      try {
        const { a, b, n, template } = read();
        const items = transectStations(a, b, n, prefix.value, template);
        const fc = lineFC([a, b]);
        for (const it of items) fc.features.push({ type: "Feature", properties: { label: it.name }, geometry: { type: "Point", coordinates: [it.position.lon, it.position.lat] } });
        handle.setPreview(fc);
        info.textContent = `${n} stations, ${(distanceNm(a[0], a[1], b[0], b[1]) / Math.max(1, n - 1)).toFixed(2)} nm apart`;
      } catch (e) {
        info.textContent = "enter both end points";
      }
    }
    const info = el("div", { class: "hint" });
    dialog = el("div", { class: "dialog" });
    const t = el("table", { class: "fields" });
    const row = (label, ...c) => el("tr", {}, el("td", { class: "lbl" }, label), el("td", {}, ...c));
    t.append(
      row("start", coord("lat1", pts[0]?.[0]), " ", coord("lon1", pts[0]?.[1])),
      row("end", coord("lat2", pts[1]?.[0]), " ", coord("lon2", pts[1]?.[1])),
      row("count", count, " or spacing ", spacing, " nm"),
      row("prefix", prefix),
      row("work", kind, " ", hours, " h (custom)"),
    );
    kind.addEventListener("change", preview);
    dialog.append(el("h4", {}, "Transect"), el("div", { class: "hint" }, "click the map to set the start, then the end"), t, info);
    dialog.append(
      el("div", { class: "tools" },
        el("button", { class: "tool", onclick: async () => {
          let parsed;
          try {
            parsed = read();
          } catch (e) {
            info.textContent = "enter both end points";
            return;
          }
          const items = transectStations(parsed.a, parsed.b, parsed.n, prefix.value, parsed.template);
          const depths = await api.depths(items.map((i) => ({ lat: i.position.lat, lon: i.position.lon }))).catch(() => []);
          items.forEach((it, k) => {
            it.depth = depths[k]?.depth ?? null;
            it.depth_grid = depths[k]?.grid ?? null;
          });
          state.apply("transect", (p) => {
            const sel = [...state.selection][0];
            const idx = sel ? p.items.findIndex((it) => it.id === sel) : -1;
            p.items.splice(idx >= 0 ? idx + 1 : p.items.length, 0, ...items);
          });
          closeDialog();
          editor.setMode("select");
        } }, "add stations"),
        el("button", { class: "tool", onclick: () => { closeDialog(); editor.setMode("select"); } }, "cancel"),
      ),
    );
    document.body.append(dialog);
    preview();
  }

  let transectClicks = 0;
  editor.registerMode("transect", {
    label: "transect",
    title: "lay out equally spaced stations between two points",
    onEnter: () => {
      transectClicks = 0;
      openTransect();
    },
    onExit: closeDialog,
    onClick: ({ lat, lng }) => {
      if (!dialog) return;
      const inputs = dialog.querySelectorAll("input");
      const [lat1, lon1, lat2, lon2] = inputs;
      if (transectClicks % 2 === 0) {
        lat1.value = formatLat(lat, "decimal");
        lon1.value = formatLon(lng, "decimal");
      } else {
        lat2.value = formatLat(lat, "decimal");
        lon2.value = formatLon(lng, "decimal");
      }
      transectClicks++;
      lat1.dispatchEvent(new Event("input"));
    },
  });

  // ----- scratch drawings --------------------------------------------------

  state.scratch = EMPTY;
  async function loadScratch() {
    const listing = await api.layers().catch(() => ({ layers: [] }));
    if (listing.layers.some((l) => l.name === "scratch")) {
      state.scratch = await api.getLayer("scratch").catch(() => EMPTY);
      handle.setScratch(state.scratch);
    }
  }
  async function saveScratch() {
    await api.putScratch(state.scratch).catch((e) => editor.banner?.(`scratch not saved: ${e.message}`, 4000));
  }
  editor.saveScratch = saveScratch;
  document.addEventListener("modcruise:saved", saveScratch);

  function addScratch(geometry) {
    const label = window.prompt("Label for this drawing:", "") ?? "";
    state.scratch = { type: "FeatureCollection", features: [...state.scratch.features, { type: "Feature", properties: { label }, geometry }] };
    handle.setScratch(state.scratch);
  }

  let scratchPts = [];
  editor.registerMode("scratch", {
    label: "scratch",
    title: "click a point, or click several and double-click to finish a line; hold shift on the double-click for a polygon",
    onEnter: () => (scratchPts = []),
    onExit: () => (scratchPts = []),
    onClick: ({ lat, lng }) => {
      scratchPts.push([lat, lng]);
      handle.setPreview(lineFC(scratchPts));
    },
    onDblClick: (lngLat, ev) => {
      const pts = scratchPts.filter((p, k) => k === 0 || p[0] !== scratchPts[k - 1][0] || p[1] !== scratchPts[k - 1][1]);
      scratchPts = [];
      handle.setPreview(EMPTY);
      if (pts.length === 1) addScratch({ type: "Point", coordinates: [pts[0][1], pts[0][0]] });
      else if (pts.length > 2 && ev?.originalEvent?.shiftKey) addScratch({ type: "Polygon", coordinates: [[...pts.map(([a, b]) => [b, a]), [pts[0][1], pts[0][0]]]] });
      else if (pts.length > 1) addScratch({ type: "LineString", coordinates: pts.map(([a, b]) => [b, a]) });
    },
    onMouseMove: ({ lat, lng }) => {
      if (scratchPts.length) handle.setPreview(lineFC([...scratchPts, [lat, lng]]));
    },
  });
  // scratch controls in the layer panel
  const layers = document.getElementById("layers");
  layers.append(
    el("div", { class: "tools" },
      el("button", { class: "tool", title: "write the scratch drawings to the layers directory", onclick: saveScratch }, "save scratch"),
      el("button", { class: "tool", onclick: () => {
        state.scratch = EMPTY;
        handle.setScratch(EMPTY);
      } }, "clear scratch"),
    ),
  );

  // ----- depth profile strip -------------------------------------------------

  async function showProfile() {
    editor.ui.budgetOpen = false;
    const sel = [...state.selection].map((id) => state.plan.items.find((i) => i.id === id)).filter(Boolean);
    let a;
    let b;
    let title;
    const tow = sel.find((i) => i.kind === "tow");
    if (tow) {
      a = [tow.start.lat, tow.start.lon];
      b = [tow.end.lat, tow.end.lon];
      title = `Bottom profile along ${tow.name}`;
    } else {
      const pos = sel.filter((i) => itemPositions(i).length && i.kind !== "hazard");
      if (pos.length < 2) {
        editor.banner?.("Select a tow, or two positioned items, for a depth profile.", 3000);
        return;
      }
      a = itemPositions(pos[0])[0];
      b = itemPositions(pos[1])[0];
      title = `Bottom profile ${pos[0].name} to ${pos[1].name}`;
    }
    const rows = await api.profile(a[0], a[1], b[0], b[1], 200);
    renderProfile(strip, rows, title);
  }
  editor.showProfile = showProfile;
  document.addEventListener("modcruise:profile", showProfile);
  editor.registerMode("profile", { label: "profile", title: "bottom profile for the selected tow or two items", onEnter: () => { showProfile(); editor.setMode("select"); } });

  // ----- snapshot ----------------------------------------------------------

  editor.snapshot = () =>
    new Promise((resolve) => {
      map.once("idle", () => {
        map.getCanvas().toBlob((blob) => {
          const stamp = new Date().toISOString().slice(0, 16).replace(/[-:]/g, "").replace("T", "T");
          const name = `${cruise.config.cruise_id}-v${state.baseVersion ?? 0}-${stamp}.png`;
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = name;
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 1000);
          resolve({ name, size: blob.size });
        }, "image/png");
      });
      map.triggerRepaint();
    });

  loadScratch();
}
