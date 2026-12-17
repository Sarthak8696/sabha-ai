import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

const assets = new URL("../sabha/web_assets/", import.meta.url);
const read = name => readFileSync(new URL(name, assets), "utf8");
const files = extension => readdirSync(assets).filter(name => name.endsWith(extension));

// brand-glyph.js is a browser module, so read its source instead of importing it.
const source = read("brand-glyph.js");
const GLYPH_CLASS = source.match(/"ui-icon ([\w-]+)"/)?.[1];
const brandKinds = source.match(/new Set\(\[([^\]]*)\]\)/)?.[1].match(/\w+/g) ?? [];
const token = new RegExp(`\\.${GLYPH_CLASS}(?![\\w-])`);

// The Jira and GitLab marks were drawn white because their class, "brand", was already the
// sidebar logo's class, and the logo's near-white text colour overrode the brand colours.
test("no other component shares the class the Jira and GitLab marks use", () => {
  for (const name of files(".css")) {
    const selectors = [...read(name).matchAll(/([^{}]+)\{/g)].flatMap(([, list]) => list.split(","));
    for (const selector of selectors.map(item => item.trim()).filter(item => token.test(item))) {
      assert.match(selector, /\.ui-icon\.|\.ui-icon\b.*\./, `${name}: "${selector}" would also style other elements`);
      assert.ok(selector.includes(`.ui-icon.${GLYPH_CLASS}`), `${name}: "${selector}" should target the icon only`);
    }
  }
  for (const name of files(".html")) {
    const classes = [...read(name).matchAll(/class="([^"]*)"/g)].flatMap(([, value]) => value.split(/\s+/));
    assert.equal(classes.includes(GLYPH_CLASS), false, `${name} uses the icon class on another element`);
  }
});

test("the icon class is styled with the brand colours, so the marks are not left inheriting white", () => {
  const css = files(".css").map(read).join("\n");
  assert.deepEqual([...brandKinds].sort(), ["gitlab", "jira"]);
  assert.ok(GLYPH_CLASS, "brand-glyph.js should give the icon a class");
  assert.match(css, new RegExp(`\\.ui-icon\\.${GLYPH_CLASS}\\s*\\{[^}]*fill:\\s*currentColor`));
  assert.match(css, /connector-mark\[data-kind="gitlab"\][^{]*\{\s*color:\s*#fc6d26/);
  assert.match(css, /connector-mark\[data-kind="jira"\][^{]*\{\s*color:\s*#2684ff/);
});

test("the sidebar logo keeps its own class", () => {
  assert.match(read("admin.html"), /class="brand"/);
  assert.notEqual(GLYPH_CLASS, "brand");
});
