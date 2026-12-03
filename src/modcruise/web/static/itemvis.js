// Visibility of the plan's map layers from the layer toggles. No DOM or map use,
// tested with node.
//
// `plan` switches every item layer: markers, lines, route and labels. `route` and
// `labels` switch their own layers within it, so turning the plan back on keeps a
// route or labels toggle that was off.

const GROUPS = {
  plan: ["points", "lines", "line-ends"],
  route: ["route"],
  labels: ["labels", "line-labels"],
};

export const ITEM_TOGGLES = new Set(Object.keys(GROUPS));

// `state` maps toggle name to boolean, a missing name counting as on. Returns
// layer id -> visible.
export function itemLayerVisibility(state) {
  const on = (name) => state[name] !== false;
  const out = {};
  for (const [name, ids] of Object.entries(GROUPS)) {
    for (const id of ids) out[id] = on("plan") && on(name);
  }
  return out;
}
