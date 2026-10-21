// The one element builder for the DOM files: attributes, listeners, and children.

// el("td", { class: "lbl", onclick: fn, dataset: { id }, style: "width: 3em" }, ...children).
// `class` sets className, `style` the cssText, `dataset` is merged, `on<event>` adds a
// listener, anything else is an attribute. Null and undefined children are skipped.
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
}
