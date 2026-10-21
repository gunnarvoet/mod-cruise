// Feature-layer sync for the ship page: which layers of a /api/layers listing to
// fetch again, keyed on the manifest stamp. No DOM use, tested with node.

// Fetch and apply every features layer whose stamp moved. `stamps` maps a layer name
// to the stamp of its last successful fetch and is updated in place, after `apply`
// returned: a fetch that failed (a 404 while a sync is half landed) leaves no stamp,
// so the next layers event tries again. A layer without a stamp is fetched every
// time. Returns the set of features-layer names in the listing.
export async function syncFeatureLayers(layers, stamps, { fetchLayer, apply, onError }) {
  const names = new Set();
  for (const l of layers ?? []) {
    if (l.kind !== "features") continue;
    names.add(l.name);
    if (l.stamp && stamps[l.name] === l.stamp) continue;
    try {
      const fc = await fetchLayer(l.name);
      apply(l, fc);
      stamps[l.name] = l.stamp;
    } catch (e) {
      onError(l, e);
    }
  }
  return names;
}
