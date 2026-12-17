export const brandKinds = new Set(["jira", "gitlab"]);

export function brandGlyph(kind) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "ui-icon brand-glyph");   // not "brand": that is the sidebar logo's class
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `/assets/icons.svg#brand-${kind}`);
  svg.append(use);
  return svg;
}
