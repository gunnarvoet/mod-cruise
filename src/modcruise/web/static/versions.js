// Which plan versions the version list shows. Pure, tested in node.

// `versions` ascending by number as the API gives them. Returns { rows, hidden }: `rows`
// newest first, each a version object or { gap: n } for n hidden versions between its
// neighbors; `hidden` counts the versions not shown. The newest `shown` are kept, plus
// `current`, `viewing` and `compare`. `current` is the newest in normal operation and is
// kept only as a guard for a hand-edited plan/current. With `all`, every version is a row.
export function visibleVersions(versions, { current = null, viewing = null, compare = null, all = false, shown = 5 } = {}) {
  const newestFirst = [...versions].reverse();
  if (all) return { rows: newestFirst, hidden: 0 };
  const keep = new Set([current, viewing, compare]);
  const rows = [];
  let gap = 0;
  let hidden = 0;
  newestFirst.forEach((v, i) => {
    if (i < shown || keep.has(v.version)) {
      if (gap) rows.push({ gap });
      gap = 0;
      rows.push(v);
    } else {
      gap += 1;
      hidden += 1;
    }
  });
  if (gap) rows.push({ gap }); // hidden versions older than the last kept row
  return { rows, hidden };
}
