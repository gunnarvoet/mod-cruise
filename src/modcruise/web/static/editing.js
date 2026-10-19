// Map editing: modes, the drag rules, snapping, the cursor readout, and the
// server-drawn isobaths. Loaded by app.js after boot; later modules register
// more modes through `editor.registerMode`.

import { bearingDeg, formatLat, formatLon, fromLocal, toLocal } from "./geo.js";
import { itemPositions, newItem, nextName, KIND_PREFIX } from "./items.js";

const EMPTY = { type: "FeatureCollection", features: [] };
const SNAP_RADIUS_NM = 2;
const ISOBATH_MIN_ZOOM = 8;

const debounce = (fn, ms) => {
  let t = null;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
};

export function setupEditing(editor) {
  const { state, handle, api, moveItemTo } = editor;
  const map = handle.map;
  const readout = document.getElementById("readout");
  const toolbar = document.getElementById("toolbar");
  const manifest = handle.manifest;
  let snapKey = false;
  let lastDepth = null;

  // ----- modes -------------------------------------------------------------

  const modes = {};
  let mode = "select";
  editor.registerMode = (name, def) => {
    modes[name] = def;
    renderToolbar();
  };
  editor.setMode = (name) => {
    if (!modes[name]) return;
    modes[mode]?.onExit?.();
    mode = name;
    modes[name].onEnter?.();
    map.getCanvas().style.cursor = name === "select" ? "" : "crosshair";
    handle.setPreview(EMPTY);
    renderToolbar();
  };
  editor.currentMode = () => mode;

  function renderToolbar() {
    toolbar.replaceChildren();
    for (const [name, def] of Object.entries(modes)) {
      const b = document.createElement("button");
      b.textContent = def.label ?? name;
      b.title = def.title ?? "";
      b.className = name === mode ? "on" : "";
      b.addEventListener("click", () => editor.setMode(name));
      toolbar.append(b);
    }
    // the ship follow toggle lives here because the toolbar is rebuilt on every mode change
    if (editor.live) {
      const f = document.createElement("button");
      f.textContent = "follow";
      f.title = "keep the ship centered; off on any drag";
      f.className = editor.live.follow ? "on follow" : "follow";
      f.addEventListener("click", () => {
        editor.live.setFollow(!editor.live.follow);
        if (editor.live.follow && editor.live.record) map.easeTo({ center: [editor.live.record.lon, editor.live.record.lat] });
        renderToolbar();
      });
      toolbar.append(f);
    }
  }
  for (const ev of ["dragstart", "wheel"]) {
    map.on(ev, () => {
      if (editor.live?.follow === false) toolbar.querySelector("button.follow")?.classList.remove("on");
    });
  }

  // select mode: clicks select, handled by the map's select event in app.js
  editor.registerMode("select", { label: "select", title: "click selects, shift-click extends, drag a selected item" });

  async function addAt(kind, lat, lon) {
    const name = nextName(state.plan, KIND_PREFIX[kind]);
    const item = newItem(kind, name, lat, lon);
    if (kind === "station" || kind === "mooring") {
      const d = await api.depth(lat, lon).catch(() => ({ depth: null, grid: null }));
      item.depth = d.depth;
      item.depth_grid = d.grid;
    }
    state.apply(`add ${kind}`, (p) => {
      const sel = [...state.selection][0];
      const idx = sel ? p.items.findIndex((it) => it.id === sel) : -1;
      p.items.splice(idx >= 0 ? idx + 1 : p.items.length, 0, item);
    });
    state.select(item.id);
    return item;
  }

  for (const kind of ["station", "mooring"]) {
    editor.registerMode(kind, {
      label: `+ ${kind}`,
      title: `click the map to add a ${kind}`,
      onClick: ({ lat, lng }) => addAt(kind, lat, lng),
    });
  }

  // tow: first click sets the start, the second the end
  let towStart = null;
  editor.registerMode("tow", {
    label: "+ tow",
    title: "click the start, then the end of the tow line",
    onEnter: () => (towStart = null),
    onExit: () => (towStart = null),
    onClick: ({ lat, lng }) => {
      if (!towStart) {
        towStart = [lat, lng];
        return;
      }
      const name = nextName(state.plan, KIND_PREFIX.tow);
      const item = newItem("tow", name, towStart[0], towStart[1]);
      item.end = { lat, lon: lng };
      towStart = null;
      state.apply("add tow", (p) => {
        const sel = [...state.selection][0];
        const idx = sel ? p.items.findIndex((it) => it.id === sel) : -1;
        p.items.splice(idx >= 0 ? idx + 1 : p.items.length, 0, item);
      });
      state.select(item.id);
      editor.setMode("select");
    },
    onMouseMove: ({ lat, lng }) => {
      if (!towStart) return;
      handle.setPreview(lineFeature([towStart, [lat, lng]]));
    },
  });

  // hazard: clicks add points, a double click finishes
  let hazardPts = [];
  editor.registerMode("hazard", {
    label: "+ hazard",
    title: "click the points of a cable or obstacle, double-click to finish",
    onEnter: () => (hazardPts = []),
    onExit: () => (hazardPts = []),
    onClick: ({ lat, lng }) => {
      hazardPts.push([lat, lng]);
      handle.setPreview(lineFeature(hazardPts));
    },
    onDblClick: () => {
      if (!hazardPts.length) return;
      // the double click's own clicks added the last point twice
      const pts = hazardPts.filter((p, k) => k === 0 || p[0] !== hazardPts[k - 1][0] || p[1] !== hazardPts[k - 1][1]);
      const name = nextName(state.plan, KIND_PREFIX.hazard);
      const item = newItem("hazard", name, pts[0][0], pts[0][1]);
      item.points = pts.map(([a, b]) => ({ lat: a, lon: b }));
      hazardPts = [];
      state.apply("add hazard", (p) => p.items.push(item));
      state.select(item.id);
      editor.setMode("select");
    },
    onMouseMove: ({ lat, lng }) => {
      if (hazardPts.length) handle.setPreview(lineFeature([...hazardPts, [lat, lng]]));
    },
  });

  function lineFeature(latlons, props = {}) {
    const coords = latlons.map(([a, b]) => [b, a]);
    const features = [{ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: coords } }];
    for (const c of coords) features.push({ type: "Feature", properties: props, geometry: { type: "Point", coordinates: c } });
    return { type: "FeatureCollection", features };
  }

  map.on("click", (ev) => {
    if (mode === "select") return;
    modes[mode]?.onClick?.(ev.lngLat, ev);
  });
  map.on("dblclick", (ev) => {
    if (mode === "select" || !modes[mode]?.onDblClick) return;
    ev.preventDefault();
    modes[mode].onDblClick(ev.lngLat, ev);
  });
  document.addEventListener("keydown", (ev) => {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (ev.key === "Escape") editor.setMode("select");
    if (ev.key === "s" || ev.key === "S") snapKey = true;
    if ((ev.key === "Delete" || ev.key === "Backspace") && state.selection.size) {
      const ids = new Set(state.selection);
      state.apply("delete", (p) => {
        p.items = p.items.filter((it) => !ids.has(it.id));
      });
      state.clearSelection();
    }
  });
  document.addEventListener("keyup", (ev) => {
    if (ev.key === "s" || ev.key === "S") snapKey = false;
  });

  // ----- readout ----------------------------------------------------------

  const fetchDepth = debounce(async (lat, lon) => {
    const d = await api.depth(lat, lon).catch(() => null);
    lastDepth = d;
    showReadout(lat, lon);
  }, 50);

  let readoutExtra = ""; // a transient mode message, cleared by the modes
  let gridText = ""; // the grid layer values under the cursor, set from app.js
  let lastPos = null;
  function showReadout(lat, lon) {
    lastPos = [lat, lon];
    const depth = lastDepth?.depth == null ? "" : ` · ${lastDepth.depth.toFixed(0)} m (${lastDepth.grid})`;
    const grid = gridText ? ` · ${gridText}` : "";
    readout.textContent = `${formatLat(lat, "dm")} ${formatLon(lon, "dm")} · ${formatLat(lat, "decimal")} ${formatLon(lon, "decimal")}${depth}${readoutExtra}${grid}`;
  }
  editor.setGridReadout = (text) => {
    if (text === gridText) return;
    gridText = text;
    if (lastPos) showReadout(...lastPos);
  };
  map.on("mousemove", (ev) => {
    const { lat, lng } = ev.lngLat;
    showReadout(lat, lng);
    fetchDepth(lat, lng);
    if (mode !== "select") modes[mode]?.onMouseMove?.(ev.lngLat, ev);
  });

  // ----- dragging ---------------------------------------------------------

  let drag = null; // {ids, start: {lat, lng}, vertex, itemId, group: [{id, pos: [[lat, lon], ...]}], snapped}

  function positionedSelection() {
    return [...state.selection]
      .map((id) => state.plan.items.find((it) => it.id === id))
      .filter((it) => it && itemPositions(it).length);
  }

  function startDrag(ev, feature) {
    const id = feature.properties.id;
    if (!state.selection.has(id)) return; // an unselected item never drags: the map pans
    ev.preventDefault();
    const items = positionedSelection();
    const vertex = feature.properties.vertex;
    drag = {
      itemId: id,
      vertex: vertex === undefined || vertex === null || vertex === "" ? null : Number(vertex),
      start: ev.lngLat,
      items: items.map((it) => ({ id: it.id, kind: it.kind, pos: itemPositions(it) })),
      snapped: null,
    };
    map.getCanvas().style.cursor = "grabbing";
  }
  map.on("mousedown", "points", (ev) => {
    if (mode !== "select" || !ev.features?.length) return;
    startDrag(ev, ev.features[0]);
  });
  map.on("mousedown", "line-ends", (ev) => {
    if (mode !== "select" || !ev.features?.length) return;
    startDrag(ev, ev.features[0]);
  });

  // The positions the drag would produce for a cursor at lngLat.
  function dragged(lngLat) {
    const { lat: lat0, lng: lon0 } = drag.start;
    const dLocal = toLocal([[lngLat.lat, lngLat.lng]], lat0, lon0)[0];
    return drag.items.map((it) => {
      const single = drag.items.length === 1 && it.id === drag.itemId;
      const pos = it.pos.map(([a, b], k) => {
        if (single && drag.vertex !== null && k !== drag.vertex) return [a, b];
        const [x, y] = toLocal([[a, b]], lat0, lon0)[0];
        return fromLocal([x + dLocal[0], y + dLocal[1]], lat0, lon0);
      });
      return { ...it, pos };
    });
  }

  function previewOf(moved) {
    const features = [];
    for (const it of moved) {
      const coords = it.pos.map(([a, b]) => [b, a]);
      if (coords.length > 1) features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } });
      for (const c of coords) features.push({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: c } });
    }
    return { type: "FeatureCollection", features };
  }

  const snapTo = debounce(async (lat, lon) => {
    if (!drag || !snapKey || lastDepth?.depth == null) return;
    const level = nearestContourLevel(lastDepth.depth);
    const hit = await api.snap(lat, lon, level, SNAP_RADIUS_NM).catch(() => null);
    if (!drag) return;
    drag.snapped = hit ? { lat: hit.lat, lng: hit.lon, level } : null;
    readoutExtra = hit ? ` · snap ${level} m` : ` · no ${level} m isobath within ${SNAP_RADIUS_NM} nm`;
    if (hit) handle.setPreview(previewOf(dragged(drag.snapped)));
  }, 80);

  // Contour levels drawn on screen: the interval multiples, the thick levels, the shore
  // contour, and the highlighted isobath; the one nearest the cursor depth wins.
  function nearestContourLevel(depth) {
    const interval = Number(document.getElementById("contour-interval")?.value) || manifest.contour_interval_m || 200;
    const levels = new Set([Math.round(depth / interval) * interval, ...(manifest.thick_contours_m ?? []), manifest.shore_contour_m ?? 100]);
    const iso = Number(document.getElementById("isobath")?.value);
    if (iso > 0) levels.add(iso);
    let best = null;
    for (const l of levels) if (best === null || Math.abs(l - depth) < Math.abs(best - depth)) best = l;
    return best;
  }

  map.on("mousemove", (ev) => {
    if (!drag) return;
    handle.setPreview(previewOf(dragged(ev.lngLat)));
    if (snapKey) snapTo(ev.lngLat.lat, ev.lngLat.lng);
    else {
      drag.snapped = null;
      readoutExtra = "";
    }
  });

  map.on("mouseup", async (ev) => {
    if (!drag) return;
    const at = drag.snapped ?? ev.lngLat;
    const moved = dragged(at);
    const d = drag;
    drag = null;
    readoutExtra = "";
    handle.setPreview(EMPTY);
    map.getCanvas().style.cursor = "";
    if (moved.length === 1 && moved[0].pos.length === 1) {
      await moveItemTo(moved[0].id, moved[0].pos[0][0], moved[0].pos[0][1]);
      return;
    }
    await applyGroupMove(moved, d.items.length > 1 ? "move group" : "move");
  });

  // Write new positions for several items at once, with grid depths for stations
  // and moorings whose depth was not typed.
  async function applyGroupMove(moved, label) {
    const need = moved.filter((m) => m.kind === "station" || m.kind === "mooring");
    const depths = need.length ? await api.depths(need.map((m) => ({ lat: m.pos[0][0], lon: m.pos[0][1] }))).catch(() => []) : [];
    const depthById = new Map(need.map((m, k) => [m.id, depths[k]]));
    (editor.ui.flashIds ??= []).push(...moved.map((m) => m.id));
    state.apply(label, (p) => {
      for (const m of moved) {
        const it = p.items.find((x) => x.id === m.id);
        if (!it) continue;
        if (it.position) {
          it.position = { lat: m.pos[0][0], lon: m.pos[0][1] };
          const d = depthById.get(m.id);
          if (d && it.depth_source !== "user") {
            it.depth = d.depth;
            it.depth_grid = d.grid;
          }
        } else if (it.kind === "tow") {
          it.start = { lat: m.pos[0][0], lon: m.pos[0][1] };
          it.end = { lat: m.pos[1][0], lon: m.pos[1][1] };
        } else if (it.kind === "hazard") {
          it.points = m.pos.map(([a, b]) => ({ lat: a, lon: b }));
        }
      }
    });
  }
  editor.applyGroupMove = applyGroupMove;

  // ----- rotate handle for a multi-selection ------------------------------

  let rotate = null;
  function centroidOf(items) {
    const pts = items.flatMap((it) => itemPositions(it));
    const lat = pts.reduce((s, p) => s + p[0], 0) / pts.length;
    const lon = pts.reduce((s, p) => s + p[1], 0) / pts.length;
    return [lat, lon];
  }
  function drawRotateHandle() {
    const items = positionedSelection();
    if (items.length < 2 || mode !== "select" || drag) {
      handle.setPreview(EMPTY);
      return;
    }
    const [lat, lon] = centroidOf(items);
    const c = map.project([lon, lat]);
    const h = map.unproject([c.x, c.y - 60]);
    handle.setPreview({
      type: "FeatureCollection",
      features: [
        { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: [[lon, lat], [h.lng, h.lat]] } },
        { type: "Feature", properties: { handle: "rotate" }, geometry: { type: "Point", coordinates: [h.lng, h.lat] } },
      ],
    });
  }
  document.addEventListener("modcruise:render", drawRotateHandle);
  map.on("moveend", () => {
    if (!drag && !rotate) drawRotateHandle();
  });
  map.on("mousedown", "preview-points", (ev) => {
    if (mode !== "select" || ev.features?.[0]?.properties?.handle !== "rotate") return;
    const items = positionedSelection();
    if (items.length < 2) return;
    ev.preventDefault();
    const [lat, lon] = centroidOf(items);
    const c = map.project([lon, lat]);
    rotate = {
      center: [lat, lon],
      centerPx: c,
      startAngle: Math.atan2(ev.point.y - c.y, ev.point.x - c.x),
      items: items.map((it) => ({ id: it.id, kind: it.kind, pos: itemPositions(it) })),
    };
    map.getCanvas().style.cursor = "grabbing";
  });
  function rotated(point) {
    const angle = Math.atan2(point.y - rotate.centerPx.y, point.x - rotate.centerPx.x) - rotate.startAngle;
    const [lat0, lon0] = rotate.center;
    const cos = Math.cos(-angle);
    const sin = Math.sin(-angle);
    return rotate.items.map((it) => ({
      ...it,
      pos: it.pos.map(([a, b]) => {
        const [x, y] = toLocal([[a, b]], lat0, lon0)[0];
        return fromLocal([x * cos - y * sin, x * sin + y * cos], lat0, lon0);
      }),
    }));
  }
  map.on("mousemove", (ev) => {
    if (!rotate) return;
    const moved = rotated(ev.point);
    handle.setPreview(previewOf(moved));
    const deg = ((Math.atan2(ev.point.y - rotate.centerPx.y, ev.point.x - rotate.centerPx.x) - rotate.startAngle) * 180) / Math.PI;
    readoutExtra = ` · rotate ${deg.toFixed(0)}°`;
  });
  map.on("mouseup", async (ev) => {
    if (!rotate) return;
    const moved = rotated(ev.point);
    rotate = null;
    readoutExtra = "";
    map.getCanvas().style.cursor = "";
    await applyGroupMove(moved, "rotate group");
  });

  // ----- isobath highlight and shore contour ------------------------------

  const isobathInput = document.getElementById("isobath");
  let isobathBusy = false;
  async function refreshIsobath() {
    const depth = Number(isobathInput.value);
    const shore = manifest.shore_contour_m;
    if (map.getZoom() < ISOBATH_MIN_ZOOM || isobathBusy) {
      if (map.getZoom() < ISOBATH_MIN_ZOOM) handle.setIsobathGeoJSON(EMPTY);
      return;
    }
    isobathBusy = true;
    try {
      const b = map.getBounds();
      const args = [b.getWest(), b.getEast(), b.getSouth(), b.getNorth()];
      const features = [];
      const wanted = [];
      if (shore > 0) wanted.push([shore, "shore"]);
      if (depth > 0) wanted.push([depth, "isobath"]);
      for (const [level, kind] of wanted) {
        const f = await api.isobath(level, ...args).catch(() => null);
        if (f?.geometry?.coordinates?.length) features.push({ ...f, properties: { ...f.properties, kind } });
      }
      handle.setIsobathGeoJSON({ type: "FeatureCollection", features });
    } finally {
      isobathBusy = false;
    }
  }
  const refreshIsobathSoon = debounce(refreshIsobath, 300);
  isobathInput.addEventListener("change", refreshIsobath);
  map.on("moveend", refreshIsobathSoon);
  if (map.loaded()) refreshIsobathSoon();
  else map.on("load", refreshIsobathSoon);
  editor.refreshIsobath = refreshIsobath;

  // The rotate handle shares the preview source with the modes; redraw it on selection changes.
  state.on("change", (ev) => {
    if (ev.label === "select" && !drag && !rotate) drawRotateHandle();
  });
  drawRotateHandle();
  renderToolbar();
  return { setMode: editor.setMode, registerMode: editor.registerMode, bearingDeg };
}
