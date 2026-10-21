// The live client: the latest fix, the projection, and the server clock, fed by
// /api/live once and then by the position and projection events. The state
// part has no DOM use and is tested with node; attachLive draws it on a map.

import { api } from "./api.js";

const ISO = (ms) => new Date(ms).toISOString().slice(0, 19) + "Z";

export function createLiveState({ staleAfterS = 60, logIntervalS = 10, wall = () => Date.now() } = {}) {
  const listeners = { position: [], projection: [], stale: [] };
  const st = {
    record: null,
    receivedAt: null,
    projection: null,
    feed: null,
    feedError: null,
    currentVersion: null,
    follow: false,
    serverNowMs: null, // server "now" of the last event
    serverNowWall: null, // our wall clock when it arrived
    lastStale: false,
  };

  function emit(kind, value) {
    for (const fn of listeners[kind]) fn(value);
  }
  function setClock(nowIso) {
    if (!nowIso) return;
    st.serverNowMs = Date.parse(nowIso);
    st.serverNowWall = wall();
  }
  function nowMs() {
    return st.serverNowMs == null ? wall() : st.serverNowMs + (wall() - st.serverNowWall);
  }

  const live = {
    get record() {
      return st.record;
    },
    get receivedAt() {
      return st.receivedAt;
    },
    get projection() {
      return st.projection;
    },
    get feed() {
      return st.feed;
    },
    get feedError() {
      return st.feedError;
    },
    get currentVersion() {
      return st.currentVersion;
    },
    get follow() {
      return st.follow;
    },
    staleAfterS,
    logIntervalS,
    now: () => new Date(nowMs()),
    nowIso: () => ISO(nowMs()),
    // Seconds since the fix's own time on the server clock; null without a fix.
    ageS() {
      if (!st.record) return null;
      return (nowMs() - Date.parse(st.record.time)) / 1000;
    },
    stale() {
      const a = live.ageS();
      return a != null && a > staleAfterS;
    },
    // "14:32:07 UTC (underway)" from the record time and the source before the colon.
    lastFixLabel() {
      if (!st.record) return "";
      const kind = String(st.record.source ?? "").split(":")[0];
      return `${st.record.time.slice(11, 19)} UTC (${kind})`;
    },
    applySnapshot(s) {
      st.record = s.record ?? null;
      st.receivedAt = s.received_at ?? null;
      st.projection = s.projection ?? null;
      st.feed = s.feed ?? null;
      st.feedError = s.feed?.error ?? s.feed_error ?? null;
      st.currentVersion = s.current_version ?? null;
      setClock(s.now);
      if (st.record) emit("position", st.record);
      if (st.projection) emit("projection", st.projection);
      live.tick();
    },
    applyPosition(ev) {
      st.record = ev.record ?? null;
      st.receivedAt = ev.received_at ?? null;
      st.feedError = ev.feed_error ?? null;
      setClock(ev.now);
      if (st.record) emit("position", st.record);
      live.tick();
    },
    applyProjection(ev) {
      st.projection = ev.summary ?? null;
      if (ev.current_version != null) st.currentVersion = ev.current_version;
      setClock(ev.now);
      emit("projection", st.projection);
    },
    on(kind, fn) {
      listeners[kind].push(fn);
      return () => {
        const i = listeners[kind].indexOf(fn);
        if (i >= 0) listeners[kind].splice(i, 1);
      };
    },
    setFollow(v) {
      st.follow = Boolean(v);
    },
    userMoved() {
      st.follow = false;
    },
    // Called once a second by the page; fires "stale" on each transition.
    tick() {
      const s = live.stale();
      if (s !== st.lastStale) {
        st.lastStale = s;
        emit("stale", s);
      }
    },
  };
  return live;
}

// The browser-side track: one point per log interval, capped, so a page left open for
// days does not re-tile a growing line every second. reset() takes the server's
// decimated track on a refetch.
export function createTrackBuffer({ intervalS = 10, max = 6000 } = {}) {
  let coords = [];
  let lastMs = null;
  return {
    get coords() {
      return coords;
    },
    push(lon, lat, timeIso) {
      const ms = Date.parse(timeIso);
      if (lastMs != null && ms - lastMs < intervalS * 1000) return false;
      lastMs = ms;
      coords.push([lon, lat]);
      if (coords.length > max) {
        // drop every other older point, keep the recent tail dense
        const keep = Math.floor(max / 2);
        const head = coords.slice(0, coords.length - keep).filter((_, i) => i % 2 === 0);
        coords = head.concat(coords.slice(coords.length - keep));
      }
      return true;
    },
    reset(newCoords) {
      coords = Array.isArray(newCoords) ? newCoords.slice() : [];
      lastMs = null;
    },
  };
}

// True while the focused element sits inside one of the containers: a re-render would
// throw away what is being typed.
export function shouldDeferRender(active, containers) {
  if (!active) return false;
  return containers.some((c) => c && c.contains(active));
}

// True while text is being entered inside one of the containers. A focused button or
// checkbox does not count: its action wants the fresh render.
const NOT_TEXT_INPUT = new Set(["button", "submit", "checkbox", "radio"]);
export function isTypingIn(active, containers) {
  if (!shouldDeferRender(active, containers)) return false;
  const tag = active.tagName;
  // a select counts too: arrow keys step its value and a panel rebuild would drop the focus
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  return tag === "INPUT" && !NOT_TEXT_INPUT.has(active.type);
}

export function formatAge(seconds) {
  if (seconds == null) return "";
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`;
  return `${Math.floor(seconds / 3600)} h ${Math.floor((seconds % 3600) / 60)} min`;
}

// The ship page's age line: the fix age, or the reason there is none. A feed error
// after a fix is shown beside the age, so a dead socket is not read as a slow feed.
export function ageLine({ ageS, stale, feedError, feedLabel }) {
  const error = feedError ? `feed error: ${feedError}` : "";
  if (ageS == null) {
    if (error) return { text: error, cls: "age stale" };
    return { text: feedLabel ? `waiting for ${feedLabel}` : "no position feed", cls: "age dim" };
  }
  const age = `${stale ? "last fix" : "fix"} ${formatAge(ageS)} ago`;
  if (error) return { text: `${age} · ${error}`, cls: "age stale" };
  return { text: age, cls: stale ? "age stale" : "age dim" };
}

// Whether the ship page counts down to the first port's departure: the projection
// targets the plan's first item, a port, in transit. A missing eta alone is not the
// sign; the projection leaves eta null for every transit target while there is no fix.
export function leavingFirstPort(proj, plan) {
  if (proj?.state !== "transit" || proj.eta || proj.target_id == null) return false;
  const first = plan?.items?.[0];
  return first?.kind === "port" && first.id === proj.target_id;
}

// Draw the live state on a map handle: ship marker, track, follow, and the stale
// banner in a dedicated element. Returns { stop() }.
export function attachLive(handle, live, { banner, feedLabel, refetchS = 300 } = {}) {
  const track = createTrackBuffer({ intervalS: live.logIntervalS ?? 10 });
  let trackLoaded = false;

  function setTrack() {
    const coords = track.coords;
    handle.setTrack(
      coords.length > 1
        ? { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } }
        : null,
    );
  }

  function loadTrack() {
    return api
      .track()
      .then((fc) => {
        track.reset(fc?.geometry?.type === "LineString" ? fc.geometry.coordinates : []);
        trackLoaded = true;
        if (live.record) track.push(live.record.lon, live.record.lat, live.record.time);
        setTrack();
      })
      .catch(() => {
        trackLoaded = true;
      });
  }

  function showBanner() {
    if (!banner) return;
    const label = feedLabel ?? live.feed?.label ?? "feed";
    if (!live.record) {
      const err = live.feedError ? ` · ${live.feedError}` : "";
      banner.textContent = `waiting for position feed (${label})${err}`;
      banner.hidden = false;
    } else if (live.stale()) {
      banner.textContent = `no position for ${formatAge(live.ageS())} · last fix ${live.lastFixLabel()}`;
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }
  }

  function drawShip() {
    handle.setShip(live.record, { stale: live.stale() });
  }

  const offs = [
    live.on("position", (rec) => {
      if (trackLoaded && track.push(rec.lon, rec.lat, rec.time)) setTrack();
      drawShip();
      showBanner();
      if (live.follow) handle.map.easeTo({ center: [rec.lon, rec.lat], duration: 500 });
    }),
    live.on("stale", () => {
      drawShip();
      showBanner();
    }),
  ];
  const onUser = () => live.userMoved();
  handle.map.on("dragstart", onUser);
  handle.map.on("wheel", onUser);

  loadTrack();
  drawShip();
  showBanner();
  const timer = setInterval(() => {
    live.tick();
    if (!live.record || live.stale()) showBanner(); // keep the counter and the error current
  }, 1000);
  const refetch = setInterval(loadTrack, refetchS * 1000); // the server's decimated track

  return {
    stop() {
      clearInterval(timer);
      clearInterval(refetch);
      for (const off of offs) off();
      handle.map.off("dragstart", onUser);
      handle.map.off("wheel", onUser);
    },
  };
}
