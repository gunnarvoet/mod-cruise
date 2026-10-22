// One function per server route. Every call returns parsed JSON or throws an
// Error carrying the status and the server's detail text.

// Well above the slowest real compute (a long plan with zones takes well under a second).
const COMPUTE_TIMEOUT_MS = 60_000;

class ApiError extends Error {
  constructor(status, detail, body) {
    super(`${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

async function call(method, url, body, { timeoutMs } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  // a request that never settles would otherwise hold the editor's compute pipeline
  if (timeoutMs) init.signal = AbortSignal.timeout(timeoutMs);
  const r = await fetch(url, init);
  const text = await r.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (e) {
    data = text;
  }
  if (!r.ok) {
    const detail = data && typeof data === "object" ? JSON.stringify(data.detail ?? data) : String(data);
    throw new ApiError(r.status, detail, data);
  }
  return data;
}

const q = (params) =>
  "?" +
  Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join("&");

export const api = {
  ApiError,
  getCruise: () => call("GET", "/api/cruise"),
  getPlan: (version) => call("GET", version == null ? "/api/plan" : `/api/plan/${version}`),
  compute: (plan, drop) => call("POST", `/api/compute${drop ? q({ drop }) : ""}`, plan, { timeoutMs: COMPUTE_TIMEOUT_MS }),
  savePlan: (plan, message, force = false) =>
    call("POST", "/api/plan/save", { plan, message, force }),
  restore: (version, message) => call("POST", "/api/plan/restore", { version, message }),
  depth: (lat, lon) => call("GET", `/api/depth${q({ lat, lon })}`),
  depths: (positions) => call("POST", "/api/depths", positions),
  profile: (lat1, lon1, lat2, lon2, n = 200) =>
    call("GET", `/api/profile${q({ lat1, lon1, lat2, lon2, n })}`),
  snap: (lat, lon, depth_m, radius_nm) =>
    call("GET", `/api/snap${q({ lat, lon, depth_m, radius_nm })}`),
  isobath: (depth_m, west, east, south, north) =>
    call("GET", `/api/isobath${q({ depth_m, west, east, south, north })}`),
  importItems: (format, as, content) => call("POST", "/api/import", { format, as, content }),
  layers: () => call("GET", "/api/layers"),
  getLayer: (name) => call("GET", `/api/layers/${encodeURIComponent(name)}`),
  trackData: (name, stamp) =>
    call(
      "GET",
      `/api/layers/${encodeURIComponent(name)}/track?v=${encodeURIComponent(stamp)}`,
    ),
  layerValues: (lat, lon, sel) => call("GET", `/api/layers/value${q({ lat, lon, sel })}`),
  putScratch: (fc) => call("PUT", "/api/layers/scratch", fc),
  colormaps: () => call("GET", "/api/colormaps"),
  exportUrl: (fmt, coords) => `/api/export/${fmt}${q({ coords })}`,
  live: () => call("GET", "/api/live"),
  trackUrl: (since) => `/api/track${since ? q({ since }) : ""}`,
  track: (since) => call("GET", `/api/track${since ? q({ since }) : ""}`),
  // Server-sent events. `handlers` is {version, position, projection, layers}; each
  // present handler gets the parsed event data. A bare function means {version: fn}.
  events(handlers) {
    const h = typeof handlers === "function" ? { version: handlers } : handlers ?? {};
    const es = new EventSource("/api/events");
    for (const kind of ["version", "position", "projection", "layers"]) {
      if (h[kind]) es.addEventListener(kind, (ev) => h[kind](JSON.parse(ev.data)));
    }
    return es;
  },
};
