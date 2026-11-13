// Paint properties of a features layer from its manifest style and per-feature
// properties. No DOM or map use, tested with node.
//
// The manifest style (`color`, `width`, `dash`, `opacity`, checked by the server)
// sets the layer, and the simplestyle properties of a feature (`stroke`,
// `stroke-width`, `stroke-opacity`, `fill`, `fill-opacity`, `marker-color`) override
// it for that feature. A missing or unusable property falls back to the layer value.
// MapLibre takes no data-driven dash, so `dash` is layer-wide.

export const FEATURE_DEFAULTS = { color: "#7aa7d9", width: 1.5, dash: [3, 2], opacity: 1 };
const FILL_OPACITY = 0.15;
const POINT_RADIUS = 4;

// the feature's property when it converts, else the layer value
const color = (prop, layer) => ["to-color", ["coalesce", ["get", prop], layer], layer];
const number = (prop, layer) => ["to-number", ["coalesce", ["get", prop], layer], layer];

// `style` is the listing entry's `style` object; a key that is absent takes the default,
// and `dash: null` is a solid line. `line-dasharray` is null for a solid line, which
// resets the property on a layer that had a dash.
export function featurePaint(style = {}) {
  const s = { ...FEATURE_DEFAULTS, ...style };
  return {
    fill: {
      "fill-color": color("fill", s.color),
      "fill-opacity": number("fill-opacity", FILL_OPACITY * s.opacity),
    },
    line: {
      "line-color": color("stroke", s.color),
      "line-width": number("stroke-width", s.width),
      "line-opacity": number("stroke-opacity", s.opacity),
      "line-dasharray": s.dash ?? null,
    },
    points: {
      "circle-radius": POINT_RADIUS,
      "circle-color": color("marker-color", s.color),
      "circle-opacity": s.opacity,
    },
    labels: { "text-color": color("stroke", s.color) },
  };
}

// A paint object for addLayer: null values left out, so the style default applies.
export function withoutNulls(paint) {
  return Object.fromEntries(Object.entries(paint).filter(([, v]) => v !== null));
}
