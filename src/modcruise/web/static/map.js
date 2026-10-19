// The map: basemap layers from the terrain tiles, plus the item layers and
// interaction modes added by later modules. The ship page imports this with
// `editable: false`.

// The vendored ES build has named exports only, so import the namespace.
import * as maplibregl from "./vendor/maplibre-gl.mjs";
import mlcontour from "./vendor/maplibre-contour.mjs";

const TERRAIN_URL = "/basemap/terrain/{z}/{x}/{y}.png";
const GLYPHS_URL = "/static/vendor/fonts/{fontstack}/{range}.pbf";
const FONT = ["Open Sans Regular"];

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
    const maj = Math.max(major, minor);
    out[z] = [minor, maj];
  }
  return out;
}

export function createMap(container, manifest, options = {}) {
  const editable = Boolean(options.editable);
  const maxZoom = manifest.max_zoom ?? 14;
  const box = manifest.box ?? [-180, 180, -60, 60];
  let interval = manifest.contour_interval_m ?? 200;
  let thick = manifest.thick_contours_m ?? [1000, 2000, 3000, 4000];
  let major = thick.length > 1 ? thick[1] - thick[0] : thick[0] ?? 1000;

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
        terrain: {
          type: "raster-dem",
          tiles: [TERRAIN_URL],
          encoding: "mapbox",
          tileSize: 256,
          maxzoom: maxZoom,
        },
        isobath: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
      },
      layers: [
        { id: "background", type: "background", paint: { "background-color": "#9ecae1" } },
        {
          id: "relief",
          type: "color-relief",
          source: "terrain",
          paint: {
            "color-relief-color": ["interpolate", ["linear"], ["elevation"], ...flatten(DEFAULT_STOPS)],
            "color-relief-opacity": 1,
          },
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
          paint: { "line-color": "#ffd166", "line-width": 2.5 },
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
    (window.__errors ??= []).push(`map: ${text}`);
    console.error("map error", ev?.error ?? ev);
  });

  const contourLayers = ["contours", "contour-labels"];
  let contoursVisible = true;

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
        paint: {
          "line-color": "#1f3b55",
          "line-opacity": 0.8,
          "line-width": ["match", ["get", "level"], 1, 1.4, 0.6],
        },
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
          "text-size": 10,
          "text-field": ["to-string", ["*", -1, ["get", "ele"]]],
          "text-font": FONT,
          "text-max-angle": 30,
        },
        paint: { "text-color": "#1f3b55", "text-halo-color": "#ffffff", "text-halo-width": 1.2 },
      },
      "isobath",
    );
  }

  function removeContours() {
    for (const id of contourLayers) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource("contours")) map.removeSource("contours");
  }

  map.on("load", addContours);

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
      map.getSource("isobath").setData(fc ?? { type: "FeatureCollection", features: [] });
    },
    setColormap(stops) {
      map.setPaintProperty("relief", "color-relief-color", [
        "interpolate",
        ["linear"],
        ["elevation"],
        ...flatten(stops),
      ]);
    },
    setLayerVisible(name, visible) {
      const v = visible ? "visible" : "none";
      if (name === "contours") {
        contoursVisible = visible;
        for (const id of contourLayers) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", v);
      } else if (map.getLayer(name)) {
        map.setLayoutProperty(name, "visibility", v);
      }
    },
  };
  return handle;
}
