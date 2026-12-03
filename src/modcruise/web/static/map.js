// The map: basemap layers from the terrain tiles, the plan's items, route, zones,
// ghosts, and selection. Editing modes come from editing.js (Task 13). The
// ship page imports this with `editable: false`.

// The vendored ES build has named exports only, so import the namespace.
import * as maplibregl from "./vendor/maplibre-gl.mjs";
import mlcontour from "./vendor/maplibre-contour.mjs";
import { itemPositions } from "./items.js";
import { featurePaint, withoutNulls } from "./featurestyle.js";
import { ITEM_TOGGLES, itemLayerVisibility } from "./itemvis.js";

const TERRAIN_URL = "/basemap/terrain/{z}/{x}/{y}.png";
const GLYPHS_URL = "/static/vendor/fonts/{fontstack}/{range}.pbf";
const FONT = ["Open Sans Regular"];
// Dark halo for light labels over the relief; wide and slightly blurred so the
// thin regular weight stays legible over hillshade and bright shallow colors.
const HALO = { "text-halo-color": "rgba(0,0,0,0.85)", "text-halo-width": 1.8, "text-halo-blur": 0.6 };
const EMPTY = { type: "FeatureCollection", features: [] };
// Web Mercator meters per pixel at zoom 0 on the equator.
const MPP0 = 156543.03392804097;

// Default sea ramp used until the server sends colormap stops.
const DEFAULT_STOPS = [
  [-6000, "#08306b"],
  [-4500, "#2171b5"],
  [-3000, "#4292c6"],
  [-1500, "#9ecae1"],
  [-1, "#f7fbff"],
  [0, "#c8c0a8"],
  [4000, "#c8c0a8"],
];

function flatten(stops) {
  return stops.flatMap(([e, c]) => [e, c]);
}

// Contour thresholds per zoom as maplibre-contour wants them: {zoom: [minor, major]}.
// Elevations are negative; a multiple of 200 is a multiple of -200 too. Low zooms
// get coarser spacing so the globe is not a solid block of lines.
function thresholds(interval, major, maxZoom) {
  const out = {};
  for (let z = 0; z <= maxZoom; z++) {
    let minor = interval;
    if (z <= 4) minor = Math.max(interval, 2000);
    else if (z <= 7) minor = Math.max(interval, 1000);
    out[z] = [minor, Math.max(major, minor)];
  }
  return out;
}

// A zoom-scaled pixel size for a radius in nautical miles at a latitude, as a
// MapLibre expression: px = k * 2^zoom.
function zoomScaled(key) {
  return ["interpolate", ["exponential", 2], ["zoom"], 0, ["get", key], 24, ["*", ["get", key], 2 ** 24]];
}

function kFor(radiusNm, lat) {
  return (radiusNm * 1852) / (MPP0 * Math.cos((lat * Math.PI) / 180));
}

export function createMap(container, manifest, options = {}) {
  const editable = Boolean(options.editable);
  const maxZoom = manifest.max_zoom ?? 14;
  const box = manifest.box ?? [-180, 180, -60, 60];
  let interval = manifest.contour_interval_m ?? 200;
  let thick = manifest.thick_contours_m ?? [1000, 2000, 3000, 4000];
  let major = thick.length > 1 ? thick[1] - thick[0] : (thick[0] ?? 1000);

  // The contour worker runs from a blob URL and cannot resolve a root-relative
  // path, so it gets the absolute tile URL.
  const demSource = new mlcontour.DemSource({
    url: `${window.location.origin}${TERRAIN_URL}`, // string join keeps the {z}/{x}/{y} braces
    encoding: "mapbox",
    maxzoom: maxZoom,
    worker: true,
    cacheSize: 200,
  });
  demSource.setupMaplibre(maplibregl);

  const map = new maplibregl.Map({
    container,
    style: {
      version: 8,
      glyphs: GLYPHS_URL,
      sources: {
        terrain: { type: "raster-dem", tiles: [TERRAIN_URL], encoding: "mapbox", tileSize: 256, maxzoom: maxZoom },
        isobath: { type: "geojson", data: EMPTY },
        zones: { type: "geojson", data: EMPTY },
        route: { type: "geojson", data: EMPTY },
        ghosts: { type: "geojson", data: EMPTY },
        lines: { type: "geojson", data: EMPTY },
        points: { type: "geojson", data: EMPTY },
        scratch: { type: "geojson", data: EMPTY },
        preview: { type: "geojson", data: EMPTY },
        track: { type: "geojson", data: EMPTY },
        ship: { type: "geojson", data: EMPTY },
      },
      layers: [
        { id: "background", type: "background", paint: { "background-color": "#9ecae1" } },
        {
          id: "relief",
          type: "color-relief",
          source: "terrain",
          paint: { "color-relief-color": ["interpolate", ["linear"], ["elevation"], ...flatten(DEFAULT_STOPS)] },
        },
        {
          id: "hillshade",
          type: "hillshade",
          source: "terrain",
          paint: {
            "hillshade-exaggeration": 0.35,
            "hillshade-shadow-color": "#1f2d3d",
            "hillshade-highlight-color": "#ffffff",
            "hillshade-illumination-direction": 315,
          },
        },
        {
          id: "isobath",
          type: "line",
          source: "isobath",
          paint: {
            "line-color": ["match", ["get", "kind"], "shore", "#ffffff", "#ffd166"],
            "line-width": ["match", ["get", "kind"], "shore", 1.2, 2.5],
            "line-opacity": ["match", ["get", "kind"], "shore", 0.7, 1],
          },
        },
        {
          id: "zones-fill",
          type: "circle",
          source: "zones",
          filter: ["==", ["geometry-type"], "Point"],
          paint: {
            "circle-radius": zoomScaled("k"),
            "circle-color": ["match", ["get", "mode"], "hard", "#ff6b6b", "#ffd166"],
            "circle-opacity": 0.12,
            "circle-stroke-color": ["match", ["get", "mode"], "hard", "#ff6b6b", "#ffd166"],
            "circle-stroke-width": 1,
          },
        },
        {
          id: "zones-line",
          type: "line",
          source: "zones",
          filter: ["==", ["geometry-type"], "LineString"],
          layout: { "line-cap": "round", "line-join": "round" },
          paint: {
            "line-width": zoomScaled("k2"),
            "line-color": ["match", ["get", "mode"], "hard", "#ff6b6b", "#ffd166"],
            "line-opacity": 0.18,
          },
        },
        {
          id: "ghost-lines",
          type: "line",
          source: "ghosts",
          filter: ["==", ["geometry-type"], "LineString"],
          paint: { "line-color": "#aaaaaa", "line-width": 1.5, "line-dasharray": [2, 2] },
        },
        {
          id: "ghost-points",
          type: "circle",
          source: "ghosts",
          filter: ["==", ["geometry-type"], "Point"],
          paint: { "circle-radius": 5, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": "#aaaaaa", "circle-stroke-width": 1.5 },
        },
        {
          id: "route",
          type: "line",
          source: "route",
          paint: { "line-color": "#dddddd", "line-width": 1.5, "line-dasharray": [3, 3] },
        },
        {
          id: "track",
          type: "line",
          source: "track",
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-color": "#ffd166", "line-width": 2 },
        },
        {
          id: "scratch-fill",
          type: "fill",
          source: "scratch",
          filter: ["==", ["geometry-type"], "Polygon"],
          paint: { "fill-color": "#7bd88f", "fill-opacity": 0.15, "fill-outline-color": "#7bd88f" },
        },
        {
          id: "scratch-line",
          type: "line",
          source: "scratch",
          filter: ["any", ["==", ["geometry-type"], "LineString"], ["==", ["geometry-type"], "Polygon"]],
          paint: { "line-color": "#7bd88f", "line-width": 1.5 },
        },
        {
          id: "scratch-points",
          type: "circle",
          source: "scratch",
          filter: ["==", ["geometry-type"], "Point"],
          paint: { "circle-radius": 4, "circle-color": "#7bd88f" },
        },
        {
          id: "scratch-labels",
          type: "symbol",
          source: "scratch",
          layout: { "text-field": ["get", "label"], "text-font": FONT, "text-size": 12, "text-offset": [0, 1.2], "text-anchor": "top" },
          paint: { "text-color": "#7bd88f", ...HALO },
        },
        {
          id: "lines",
          type: "line",
          source: "lines",
          layout: { "line-cap": "round" },
          paint: {
            "line-color": ["case", ["get", "selected"], "#ffd166", ["==", ["get", "kind"], "hazard"], "#ff6b6b", ["get", "done"], "#777777", "#ffffff"],
            "line-width": ["case", ["get", "selected"], 4, 2.5],
            "line-dasharray": ["case", ["==", ["get", "kind"], "hazard"], ["literal", [4, 2]], ["literal", [1, 0]]],
          },
        },
        {
          id: "line-ends",
          type: "circle",
          source: "lines",
          filter: ["==", ["geometry-type"], "Point"],
          paint: {
            "circle-radius": 4,
            "circle-color": ["case", ["get", "selected"], "#ffd166", "#ffffff"],
          },
        },
        {
          id: "points",
          type: "circle",
          source: "points",
          layout: { "circle-sort-key": ["case", ["get", "selected"], 1, 0] },
          paint: {
            "circle-radius": ["case", ["get", "selected"], 8, ["==", ["get", "kind"], "port"], 6, 5],
            "circle-color": ["case", ["get", "done"], "#555555", ["==", ["get", "kind"], "port"], "#dddddd", "rgba(0,0,0,0.3)"],
            "circle-stroke-color": ["case", ["get", "selected"], "#ffd166", ["get", "hard"], "#ff6b6b", ["get", "warn"], "#ffb347", ["==", ["get", "priority"], "optional"], "#8a8a8a", "#ffffff"],
            "circle-stroke-width": ["case", ["get", "selected"], 3, 2],
          },
        },
        {
          id: "labels",
          type: "symbol",
          source: "points",
          layout: {
            "text-field": ["get", "label"],
            "text-font": FONT,
            "text-size": ["case", ["get", "selected"], 15, 12],
            "text-offset": [0.9, 0],
            "text-anchor": "left",
            "text-allow-overlap": true,
            "symbol-sort-key": ["case", ["get", "selected"], 1, 0],
          },
          paint: {
            "text-color": ["case", ["get", "selected"], "#ffd166", ["get", "done"], "#999999", "#ffffff"],
            ...HALO,
          },
        },
        {
          id: "line-labels",
          type: "symbol",
          source: "lines",
          filter: ["==", ["geometry-type"], "LineString"],
          layout: { "symbol-placement": "line-center", "text-field": ["get", "label"], "text-font": FONT, "text-size": ["case", ["get", "selected"], 15, 12], "text-offset": [0, -1] },
          paint: { "text-color": ["case", ["get", "selected"], "#ffd166", "#ffffff"], ...HALO },
        },
        {
          id: "preview-line",
          type: "line",
          source: "preview",
          paint: { "line-color": "#ffd166", "line-width": 1.5, "line-dasharray": [2, 2] },
        },
        {
          id: "preview-fill",
          type: "fill",
          source: "preview",
          filter: ["==", ["geometry-type"], "Polygon"],
          paint: { "fill-color": "#ffd166", "fill-opacity": 0.12 },
        },
        {
          id: "preview-points",
          type: "circle",
          source: "preview",
          filter: ["==", ["geometry-type"], "Point"],
          paint: { "circle-radius": 5, "circle-color": "rgba(255,209,102,0.5)", "circle-stroke-color": "#ffd166", "circle-stroke-width": 1.5 },
        },
        {
          id: "preview-labels",
          type: "symbol",
          source: "preview",
          filter: ["has", "label"],
          layout: { "text-field": ["get", "label"], "text-font": FONT, "text-size": 12, "text-offset": [0, -1.2], "text-allow-overlap": true },
          paint: { "text-color": "#ffd166", ...HALO },
        },
        {
          id: "ship-icon",
          type: "symbol",
          source: "ship",
          layout: {
            "icon-image": ["get", "icon"],
            "icon-rotate": ["get", "rotation"],
            "icon-rotation-alignment": "map",
            "icon-allow-overlap": true,
            "icon-ignore-placement": true,
          },
        },
        {
          id: "ship-label",
          type: "symbol",
          source: "ship",
          layout: { "text-field": ["get", "label"], "text-font": FONT, "text-size": 12, "text-offset": [0, 1.4], "text-anchor": "top", "text-allow-overlap": true },
          paint: { "text-color": ["case", ["get", "stale"], "#ffd166", "#ffffff"], ...HALO },
        },
      ],
    },
    bounds: [
      [box[0], box[2]],
      [box[1], box[3]],
    ],
    maxZoom: maxZoom + 2,
    canvasContextAttributes: { preserveDrawingBuffer: true },
    attributionControl: false,
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
  map.addControl(new maplibregl.ScaleControl({ unit: "nautical" }), "bottom-right");
  // Map errors (bad tiles, style problems) are collected where the page's error
  // handler can show them; MapLibre otherwise only logs them to the console.
  map.on("error", (ev) => {
    const text = ev?.error?.message ?? String(ev?.error ?? ev);
    // Box tiles exist only inside the box above the global zoom, so a 404 for a
    // terrain tile is expected there and the parent tile shows instead.
    if (/404/.test(text) && /\/basemap\/terrain\//.test(text)) return;
    (window.__errors ??= []).push(`map: ${text}`);
    console.error("map error", ev?.error ?? ev);
  });

  const contourLayers = ["contours", "contour-labels"];
  let contoursVisible = true;
  const itemToggles = {}; // plan, route and labels toggles, combined by itemLayerVisibility
  const featureVisible = {}; // visibility of features layers by source name, kept across reloads
  const gridVisible = {}; // the same for grid layers
  const trackVisible = {}; // the same for track layers, by layer id `track-<name>`
  const trackStyles = {}; // track layer name -> last paint and filter, applied on (re)creation
  // A track layer goes below the track layer `beforeName` when that one is on the map,
  // else at the top of the track layers: directly below the scratch drawings, which
  // puts every track layer above the ship's own `track` line.
  const trackBefore = (beforeName) =>
    beforeName && map.getLayer(`track-${beforeName}`) ? `track-${beforeName}` : "scratch-fill";
  function applyTrackStyle(name) {
    const id = `track-${name}`;
    const st = trackStyles[name];
    if (!st || !map.getLayer(id)) return;
    map.setPaintProperty(id, "line-color", st.color);
    map.setFilter(id, st.filter);
  }
  const gridEntries = {}; // grid entries by name, for the stamp in the tile URL
  const gridTileUrl = (name, sel, stamp) =>
    `/api/layers/${encodeURIComponent(name)}/${encodeURIComponent(sel)}/{z}/{x}/{y}.png?v=${encodeURIComponent(stamp ?? "")}`;

  function addContours() {
    const url = demSource.contourProtocolUrl({
      thresholds: thresholds(interval, major, maxZoom + 2),
      contourLayer: "contours",
      elevationKey: "ele",
      levelKey: "level",
      extent: 4096,
      buffer: 1,
    });
    map.addSource("contours", { type: "vector", tiles: [url], maxzoom: maxZoom + 2 });
    map.addLayer(
      {
        id: "contours",
        type: "line",
        source: "contours",
        "source-layer": "contours",
        filter: ["<=", ["get", "ele"], 0],
        layout: { visibility: contoursVisible ? "visible" : "none" },
        paint: { "line-color": "#1f3b55", "line-opacity": 0.8, "line-width": ["match", ["get", "level"], 1, 1.4, 0.6] },
      },
      "isobath",
    );
    map.addLayer(
      {
        id: "contour-labels",
        type: "symbol",
        source: "contours",
        "source-layer": "contours",
        filter: ["all", [">", ["get", "level"], 0], ["<", ["get", "ele"], 0]],
        layout: {
          visibility: contoursVisible ? "visible" : "none",
          "symbol-placement": "line",
          "text-size": 11,
          "text-field": ["to-string", ["*", -1, ["get", "ele"]]],
          "text-font": FONT,
          "text-max-angle": 30,
        },
        paint: { "text-color": "#1f3b55", "text-halo-color": "rgba(255,255,255,0.9)", "text-halo-width": 1.6, "text-halo-blur": 0.4 },
      },
      "isobath",
    );
  }

  function removeContours() {
    for (const id of contourLayers) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource("contours")) map.removeSource("contours");
  }

  map.on("load", addContours);

  // Source data set before the style has loaded is applied on the load event.
  // `isStyleLoaded()` is false again whenever tiles are loading, so a flag set
  // once on load decides, never that method.
  const pending = {};
  let styleReady = false;
  function setData(source, data) {
    if (!styleReady) {
      pending[source] = data;
      return;
    }
    const s = map.getSource(source);
    if (s) s.setData(data);
  }
  // Ship marker images: a filled white triangle, and a hollow amber one for a stale fix.
  function shipImage(stale) {
    const size = 48; // drawn at 2x and declared with pixelRatio 2
    const c = document.createElement("canvas");
    c.width = c.height = size;
    const g = c.getContext("2d");
    g.beginPath();
    g.moveTo(size / 2, 3);
    g.lineTo(size - 8, size - 6);
    g.lineTo(size / 2, size - 14);
    g.lineTo(8, size - 6);
    g.closePath();
    g.lineWidth = 4;
    if (stale) {
      g.strokeStyle = "#ffd166";
      g.stroke();
    } else {
      g.fillStyle = "#ffffff";
      g.fill();
      g.strokeStyle = "#000000";
      g.lineWidth = 2;
      g.stroke();
    }
    return { data: g.getImageData(0, 0, size, size), options: { pixelRatio: 2 } };
  }
  map.on("load", () => {
    styleReady = true;
    for (const [name, stale] of [["ship", false], ["ship-stale", true]]) {
      if (!map.hasImage(name)) {
        const img = shipImage(stale);
        map.addImage(name, img.data, img.options);
      }
    }
    for (const [source, data] of Object.entries(pending)) map.getSource(source)?.setData(data);
  });

  const selectListeners = [];
  const ITEM_LAYERS = ["points", "lines", "line-ends"];
  map.on("click", (ev) => {
    const hits = map.queryRenderedFeatures(ev.point, { layers: ITEM_LAYERS });
    const id = hits.length ? hits[0].properties.id : null;
    for (const fn of selectListeners) fn({ id, extend: ev.originalEvent.shiftKey, lngLat: ev.lngLat });
  });
  for (const layer of ITEM_LAYERS) {
    map.on("mouseenter", layer, () => {
      map.getCanvas().style.cursor = "pointer";
    });
    map.on("mouseleave", layer, () => {
      map.getCanvas().style.cursor = "";
    });
  }

  function featuresFor(plan, result, selection) {
    const rowsById = new Map((result?.rows ?? []).map((r) => [r.item_id, r]));
    const hardIds = new Set((result?.violations ?? []).filter((v) => v.mode === "hard").map((v) => v.item_id));
    const softIds = new Set((result?.violations ?? []).filter((v) => v.mode === "soft").map((v) => v.item_id));
    const points = [];
    const lines = [];
    for (const item of plan.items) {
      const row = rowsById.get(item.id);
      const props = {
        id: item.id,
        kind: item.kind,
        label: item.name,
        priority: item.priority,
        selected: selection.has(item.id),
        done: Boolean(row?.frozen),
        warn: Boolean(row?.warnings?.length) || softIds.has(item.id),
        hard: hardIds.has(item.id),
      };
      if (item.position) {
        points.push({ type: "Feature", properties: props, geometry: { type: "Point", coordinates: [item.position.lon, item.position.lat] } });
      } else if (item.kind === "tow") {
        const coords = [
          [item.start.lon, item.start.lat],
          [item.end.lon, item.end.lat],
        ];
        lines.push({ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: coords } });
        coords.forEach((c, k) => lines.push({ type: "Feature", properties: { ...props, label: "", vertex: k }, geometry: { type: "Point", coordinates: c } }));
      } else if (item.kind === "hazard") {
        const coords = item.points.map((p) => [p.lon, p.lat]);
        if (coords.length > 1) lines.push({ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: coords } });
        coords.forEach((c, k) => lines.push({ type: "Feature", properties: { ...props, label: coords.length > 1 ? "" : item.name, vertex: k }, geometry: { type: "Point", coordinates: c } }));
      }
    }
    return { points: { type: "FeatureCollection", features: points }, lines: { type: "FeatureCollection", features: lines } };
  }

  function routeFor(result) {
    const coords = [];
    for (const r of result?.rows ?? []) {
      if (r.arrive_position) coords.push([r.arrive_position.lon, r.arrive_position.lat]);
      if (r.depart_position && (r.depart_position.lon !== r.arrive_position?.lon || r.depart_position.lat !== r.arrive_position?.lat)) {
        coords.push([r.depart_position.lon, r.depart_position.lat]);
      }
    }
    return coords.length > 1
      ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } }] }
      : EMPTY;
  }

  // Active zones: watch circles of moorings in the water (deploy to recover) and
  // every hazard standoff, scaled from nautical miles to pixels by zoom.
  function zonesFor(plan) {
    const p = plan.params ?? {};
    const features = [];
    const deployed = new Map();
    for (const item of plan.items) {
      if (item.kind === "mooring") {
        if (item.action === "deploy") deployed.set(item.mooring_id, item);
        const radius = item.watch_radius_nm ?? p.mooring?.watch_radius_nm ?? 1;
        const mode = item.zone_mode ?? p.mooring?.zone_mode ?? "soft";
        features.push({
          type: "Feature",
          properties: { id: item.id, mode, k: kFor(radius, item.position.lat) },
          geometry: { type: "Point", coordinates: [item.position.lon, item.position.lat] },
        });
      } else if (item.kind === "hazard") {
        const radius = item.standoff_nm ?? p.hazard?.standoff_nm ?? 0.5;
        const mode = item.zone_mode ?? p.hazard?.zone_mode ?? "hard";
        const lat0 = item.points[0].lat;
        if (item.points.length === 1) {
          features.push({ type: "Feature", properties: { id: item.id, mode, k: kFor(radius, lat0) }, geometry: { type: "Point", coordinates: [item.points[0].lon, lat0] } });
        } else {
          features.push({
            type: "Feature",
            properties: { id: item.id, mode, k2: 2 * kFor(radius, lat0) },
            geometry: { type: "LineString", coordinates: item.points.map((q) => [q.lon, q.lat]) },
          });
        }
      }
    }
    return { type: "FeatureCollection", features };
  }

  const handle = {
    map,
    editable,
    manifest,
    demSource,
    contour: mlcontour,
    setContourInterval(m) {
      interval = m;
      if (map.loaded()) {
        removeContours();
        addContours();
      }
    },
    setThickContours(list) {
      thick = list;
      major = list.length > 1 ? list[1] - list[0] : list[0];
      if (map.loaded()) {
        removeContours();
        addContours();
      }
    },
    // GeoJSON for the highlighted isobath and the shore contour; null clears it.
    setIsobathGeoJSON(fc) {
      setData("isobath", fc ?? EMPTY);
    },
    setColormap(stops) {
      const apply = () => map.setPaintProperty("relief", "color-relief-color", ["interpolate", ["linear"], ["elevation"], ...flatten(stops)]);
      if (styleReady) apply();
      else map.once("load", apply);
    },
    setLayerVisible(name, visible) {
      const v = visible ? "visible" : "none";
      if (ITEM_TOGGLES.has(name)) {
        itemToggles[name] = visible;
        for (const [id, on] of Object.entries(itemLayerVisibility(itemToggles))) {
          if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
        }
        return;
      }
      const groups = {
        contours: contourLayers,
        zones: ["zones-fill", "zones-line"],
        scratch: ["scratch-fill", "scratch-line", "scratch-points", "scratch-labels"],
        ghosts: ["ghost-lines", "ghost-points"],
        track: ["track"],
        ship: ["ship-icon", "ship-label"],
      };
      if (name === "contours") contoursVisible = visible;
      let ids = groups[name] ?? [name];
      if (name.startsWith("feat-")) ids = [`${name}-fill`, `${name}-line`, `${name}-points`, `${name}-labels`];
      if (name.startsWith("grid-")) ids = [name, `${name}-fp`];
      if (name.startsWith("feat-")) featureVisible[name] = visible;
      if (name.startsWith("grid-")) gridVisible[name] = visible;
      // `track-<name>` is one track layer; the exact name `track` is the ship's track group
      if (name.startsWith("track-")) trackVisible[name] = visible;
      for (const id of ids) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", v);
    },
    // A grid layer from the layers folder: one raster source of server-rendered tiles
    // under the contours, plus a dashed footprint above them. null removes both. A
    // changed entry (new stamp) is removed and added again, since bounds and maxzoom
    // cannot be changed on a live source.
    setGridLayer(name, entry, { before: beforeName = null } = {}) {
      const src = `grid-${name}`;
      const fp = `${src}-fp`;
      const apply = () => {
        for (const id of [src, fp]) if (map.getLayer(id)) map.removeLayer(id);
        for (const id of [src, fp]) if (map.getSource(id)) map.removeSource(id);
        if (!entry) {
          delete gridEntries[name];
          return;
        }
        gridEntries[name] = entry;
        const sel = entry.dims?.length ? entry.dims.map((d) => d.default).join("-") : "0";
        const vis = gridVisible[src] === false ? "none" : "visible";
        // below the next grid in list order when given, else at the top of the grids
        const next = beforeName && map.getLayer(`grid-${beforeName}`) ? `grid-${beforeName}` : null;
        const before = next ?? (map.getLayer("contours") ? "contours" : "isobath");
        map.addSource(src, { type: "raster", tiles: [gridTileUrl(name, sel, entry.stamp)], tileSize: 256, bounds: entry.bounds, maxzoom: entry.maxzoom });
        map.addLayer(
          {
            id: src,
            type: "raster",
            source: src,
            layout: { visibility: vis },
            paint: { "raster-opacity": entry.opacity ?? 0.7, "raster-resampling": entry.interp === "nearest" ? "nearest" : "linear" },
          },
          before,
        );
        const fpData = entry.footprint ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: entry.footprint }] } : EMPTY;
        map.addSource(fp, { type: "geojson", data: fpData });
        map.addLayer(
          { id: fp, type: "line", source: fp, layout: { visibility: vis }, paint: { "line-color": "#dddddd", "line-width": 1, "line-dasharray": [3, 2], "line-opacity": 0.7 } },
          "isobath",
        );
      };
      if (styleReady) apply();
      else map.once("load", apply);
    },
    // Move an existing grid layer below the grid `before`, or to the top of the grids.
    moveGridLayer(name, { before: beforeName = null } = {}) {
      const apply = () => {
        const src = `grid-${name}`;
        if (!map.getLayer(src)) return;
        const next = beforeName && map.getLayer(`grid-${beforeName}`) ? `grid-${beforeName}` : null;
        map.moveLayer(src, next ?? (map.getLayer("contours") ? "contours" : "isobath"));
      };
      if (styleReady) apply();
      else map.once("load", apply);
    },
    // Point the grid layer's tiles at another slice (`sel` as in the tile URL).
    setGridSelection(name, sel) {
      const apply = () => {
        const entry = gridEntries[name];
        const source = map.getSource(`grid-${name}`);
        if (entry && source) source.setTiles([gridTileUrl(name, sel, entry.stamp)]);
      };
      if (styleReady) apply();
      else map.once("load", apply);
    },
    // A features layer from the layers directory, drawn as one source with fill, line,
    // point, and label layers created on first use. null removes it. `style` is the
    // listing entry's manifest style (featurestyle.js); a later call restyles the layer.
    setFeatureLayer(name, fc, style = {}) {
      const src = `feat-${name}`;
      const apply = () => {
        const ids = [`${src}-fill`, `${src}-line`, `${src}-points`, `${src}-labels`];
        if (!fc) {
          for (const id of ids) if (map.getLayer(id)) map.removeLayer(id);
          if (map.getSource(src)) map.removeSource(src);
          return;
        }
        const paint = featurePaint(style);
        if (!map.getSource(src)) {
          map.addSource(src, { type: "geojson", data: fc });
          const before = map.getLayer("lines") ? "lines" : undefined;
          const vis = featureVisible[src] === false ? "none" : "visible";
          map.addLayer({ id: ids[0], type: "fill", source: src, filter: ["==", ["geometry-type"], "Polygon"], layout: { visibility: vis }, paint: paint.fill }, before);
          map.addLayer({ id: ids[1], type: "line", source: src, filter: ["any", ["==", ["geometry-type"], "LineString"], ["==", ["geometry-type"], "Polygon"]], layout: { visibility: vis }, paint: withoutNulls(paint.line) }, before);
          map.addLayer({ id: ids[2], type: "circle", source: src, filter: ["==", ["geometry-type"], "Point"], layout: { visibility: vis }, paint: paint.points }, before);
          map.addLayer({ id: ids[3], type: "symbol", source: src, filter: ["has", "label"], layout: { visibility: vis, "text-field": ["get", "label"], "text-font": FONT, "text-size": 12, "text-offset": [0, 1.1], "text-anchor": "top" }, paint: { ...paint.labels, ...HALO } }, before);
        } else {
          map.getSource(src).setData(fc);
          // a manifest edit restyles in place; a null dash resets to a solid line
          const groups = [paint.fill, paint.line, paint.points, paint.labels];
          ids.forEach((id, i) => {
            for (const [k, v] of Object.entries(groups[i])) map.setPaintProperty(id, k, v);
          });
        }
      };
      if (styleReady) apply();
      else map.once("load", apply);
    },
    // A track layer from the layers folder: a GeoJSON source of short segments with
    // properties `t` and `v`, drawn as one 5 px line above the ship's track and below the
    // scratch drawings. Later calls replace the data on the existing source; null removes
    // the layer. `before` is the track layer this one goes below, null for the top.
    setTrackLayer(name, fc, { before: beforeName = null } = {}) {
      const id = `track-${name}`;
      const apply = () => {
        if (!fc) {
          if (map.getLayer(id)) map.removeLayer(id);
          if (map.getSource(id)) map.removeSource(id);
          delete trackStyles[name];
          return;
        }
        if (map.getSource(id)) {
          map.getSource(id).setData(fc);
          return;
        }
        map.addSource(id, { type: "geojson", data: fc });
        map.addLayer(
          {
            id,
            type: "line",
            source: id,
            layout: { visibility: trackVisible[id] === false ? "none" : "visible", "line-cap": "round", "line-join": "round" },
            paint: { "line-color": "#888888", "line-width": 5 },
          },
          trackBefore(beforeName),
        );
        applyTrackStyle(name);
      };
      if (styleReady) apply();
      else map.once("load", apply);
    },
    // The colors and the clip of a track layer: `stops` are [fraction, color] pairs
    // scaled to vmin..vmax over the segment value `v`; t0 and t1 (seconds, either may be
    // null) keep the segments whose time `t` lies between them. Kept, so a layer added
    // later starts with it.
    setTrackStyle(name, { stops, vmin, vmax, t0 = null, t1 = null }) {
      const span = vmax - vmin;
      const scaled = stops.length
        ? stops.flatMap(([f, c]) => [vmin + f * span, c])
        : [vmin, "#888888", vmax, "#888888"];
      const clip = [];
      if (t0 != null) clip.push([">=", ["get", "t"], t0]);
      if (t1 != null) clip.push(["<=", ["get", "t"], t1]);
      trackStyles[name] = {
        color: ["interpolate", ["linear"], ["get", "v"], ...scaled],
        filter: clip.length ? ["all", ...clip] : null,
      };
      if (styleReady) applyTrackStyle(name);
    },
    // Move an existing track layer below the track layer `before`, or to the top of them.
    moveTrackLayer(name, { before: beforeName = null } = {}) {
      const apply = () => {
        const id = `track-${name}`;
        if (map.getLayer(id)) map.moveLayer(id, trackBefore(beforeName));
      };
      if (styleReady) apply();
      else map.once("load", apply);
    },
    // The topmost rendered track segment within `px` pixels of a screen point, or null.
    trackFeatureAt(point, px = 8) {
      if (!styleReady) return null;
      const layers = Object.keys(trackStyles)
        .map((name) => `track-${name}`)
        .filter((id) => map.getLayer(id) && map.getLayoutProperty(id, "visibility") !== "none");
      if (!layers.length) return null;
      const box = [
        [point.x - px, point.y - px],
        [point.x + px, point.y + px],
      ];
      return map.queryRenderedFeatures(box, { layers })[0] ?? null;
    },
    // Draw the plan's items, the route through the compute rows, and the active zones.
    setPlan(plan, result, selection = new Set()) {
      const { points, lines } = featuresFor(plan, result, selection);
      setData("points", points);
      setData("lines", lines);
      setData("route", routeFor(result));
      setData("zones", zonesFor(plan));
    },
    setGhosts(plan) {
      if (!plan) {
        setData("ghosts", EMPTY);
        return;
      }
      const features = [];
      for (const item of plan.items) {
        const pos = itemPositions(item);
        if (pos.length === 1) features.push({ type: "Feature", properties: { id: item.id }, geometry: { type: "Point", coordinates: [pos[0][1], pos[0][0]] } });
        else if (pos.length > 1) features.push({ type: "Feature", properties: { id: item.id }, geometry: { type: "LineString", coordinates: pos.map(([a, b]) => [b, a]) } });
      }
      setData("ghosts", { type: "FeatureCollection", features });
    },
    setScratch(fc) {
      setData("scratch", fc ?? EMPTY);
    },
    setPreview(fc) {
      setData("preview", fc ?? EMPTY);
    },
    // The ship marker from a position record (null clears it). Heading-up arrow,
    // course when the heading is missing, hollow amber while the fix is stale.
    setShip(record, { stale = false } = {}) {
      if (!record) {
        setData("ship", EMPTY);
        return;
      }
      const rotation = record.heading ?? record.cog ?? 0;
      const parts = [];
      if (record.sog_kn != null) parts.push(`${record.sog_kn.toFixed(1)} kn`);
      if (record.heading != null) parts.push(`${Math.round(record.heading)}°`);
      setData("ship", {
        type: "FeatureCollection",
        features: [
          {
            type: "Feature",
            properties: { rotation, label: parts.join(" "), icon: stale ? "ship-stale" : "ship", stale },
            geometry: { type: "Point", coordinates: [record.lon, record.lat] },
          },
        ],
      });
    },
    // The actual track as one GeoJSON LineString feature (null clears it).
    setTrack(feature) {
      setData("track", feature ? { type: "FeatureCollection", features: [feature] } : EMPTY);
    },
    // Frame the plan's items and the ship.
    fitAll(plan, record) {
      const pts = [];
      for (const item of plan?.items ?? []) for (const [lat, lon] of itemPositions(item)) pts.push([lon, lat]);
      if (record) pts.push([record.lon, record.lat]);
      if (!pts.length) return;
      const lons = pts.map((p) => p[0]);
      const lats = pts.map((p) => p[1]);
      map.fitBounds(
        [
          [Math.min(...lons), Math.min(...lats)],
          [Math.max(...lons), Math.max(...lats)],
        ],
        { padding: 40, maxZoom: 12, duration: 600 },
      );
    },
    on(event, fn) {
      if (event === "select") selectListeners.push(fn);
      else map.on(event, fn);
    },
    center() {
      const c = map.getCenter();
      return [c.lat, c.lng];
    },
    flyTo(lat, lon) {
      map.easeTo({ center: [lon, lat] });
    },
    // One info popup at a time: `node` is its content; `onClose` runs when the
    // viewer closes it with its button or a click elsewhere on the map.
    showPopup(lat, lon, node, onClose) {
      handle.closePopup();
      const p = new maplibregl.Popup({ maxWidth: "320px", className: "item-popup", focusAfterOpen: false });
      popup = p;
      // closePopup clears `popup` first, so only the viewer's close reaches onClose
      p.on("close", () => {
        if (popup !== p) return;
        popup = null;
        onClose?.();
      });
      p.setLngLat([lon, lat]).setDOMContent(node).addTo(map);
    },
    setPopupContent(node) {
      popup?.setDOMContent(node);
    },
    closePopup() {
      const p = popup;
      popup = null;
      p?.remove();
    },
  };
  let popup = null;
  return handle;
}
