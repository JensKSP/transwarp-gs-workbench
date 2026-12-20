import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { Linter } from "eslint";
import { convertScript, convertStyles, inlineParts } from "../build_old_browsers.mjs";

const read = (file) => readFile(new URL(`../${file}`, import.meta.url), "utf8");
const page = await read("index.html");
const { style, script } = inlineParts(page);

function assertReadable(code, ecmaVersion) {
  const languageOptions = { ecmaVersion, sourceType: "script" };
  assert.deepEqual(new Linter().verify(code, { languageOptions }), []);
}

test("old browsers can read every script they get", async () => {
  assertReadable(await convertScript(script), 2015);
  for (const file of ["photo-markers", "restored-photos"]) {
    assertReadable(await convertScript(await read(`assets/js/${file}.js`)), 2015);
  }
  assertReadable(await read("assets/js/old-browsers.js"), 5);
  const checks = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)];
  assert.equal(checks.length, 3);
  checks.forEach(([, code]) => assertReadable(code, 5));
});

test("Chrome 49 finds the icons that the script adds", async () => {
  const code = await convertScript(script);
  assert.match(code, /<use xlink:href=/);
  assert.doesNotMatch(code, /<use href=/);
});

test("syntax that cannot be converted stops the build", async () => {
  for (const source of ["use(/(?<=a)b/)", "use(/\\p{L}/u)", "use(10n)"]) {
    await assert.rejects(convertScript(source), /Old browsers cannot run this/);
  }
});

test("converted styles keep nothing that old browsers would drop", () => {
  const styles = convertStyles(style);
  assert.doesNotMatch(styles, /\b(min|max|clamp)\(|@container|::backdrop|:focus-visible|\binset:/);
  assert.doesNotMatch(styles, /font-weight: \d50|align-items: start/);
  assert.match(styles, /@supports not \(display: grid\)/);
});

test("Firefox 52 gets a height where a least height is not enough", () => {
  assert.match(convertStyles(".bar select { min-height: 34px; }"), /\.bar select\s*\{\s*height: 34px/);
  const grid = ".view { display: grid; grid-template-rows: auto 1fr; min-height: calc(100vh - 9px); }";
  assert.match(convertStyles(grid), /@supports \(display: grid\)[^}]*height: calc\(100vh - 9px\)/);
});

test("a row that turns into a grid loses its margins", () => {
  const styles = convertStyles(".row { display: flex; gap: 4px; } .bar .row { display: grid; grid-template-columns: 1fr 1fr; }");
  assert.match(styles, /@supports \(display: grid\)[\s\S]*grid-gap: 4px[\s\S]*margin-left: 0/);
});

test("space between the items of a row becomes a margin", () => {
  const styles = convertStyles(".row { display: flex; gap: 4px 8px; }");
  assert.match(styles, /\.row > \* \+ \*\s*\{\s*margin-left: 8px/);
  assert.throws(() => convertStyles(".row { gap: 8px; }"), /Give \.row its "display"/);
});
