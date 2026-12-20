#!/usr/bin/env node
// Converts the page's script and styles for browsers that cannot read them, down to Chrome 49
// and Firefox 52. Current browsers never load the result. The sources stay in index.html.
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { transform } from "esbuild-wasm";
import postcss from "postcss";

const webapp = path.dirname(fileURLToPath(import.meta.url));

// Grids whose rows line up with each other although one column follows its content.
const FIXED_COLUMNS = new Map([[".about-panel dl", "1fr 2fr"]]);
// Rows with an auto column that also hold a child as wide as the whole row.
const WRAPPING_ROWS = new Set(["header"]);
const OLD_DIALOG = `
dialog { display: none; }
dialog[open] {
  display: block; position: fixed; top: 16px; right: 0; left: 0; z-index: 1001;
  max-height: calc(100vh - 32px); margin: 0 auto; overflow: auto;
}
.dialog-backdrop { position: fixed; top: 0; right: 0; bottom: 0; left: 0; z-index: 1000; background: rgba(30, 41, 48, 0.5); }
`;

// Without "sticky", the header would scroll away with the tabs.
const OLD_HEADER = `
@supports not (position: sticky) {
  body > header { position: fixed; right: 0; left: 0; }
  body { padding-top: var(--header-height, 41px); }
}
`;

// Without a width, Firefox 52 makes the row of the toolbar too high when a view first opens.
const OLD_TOOLBAR = `
.viewer-grid > .toolbar { width: 100%; }
`;

/** Split at a separator outside of parentheses. */
export function splitTop(value, separator) {
  const parts = [""];
  let depth = 0;
  for (const char of value.trim()) {
    if (char === "(") depth += 1;
    if (char === ")") depth -= 1;
    if (depth === 0 && (separator === " " ? /\s/ : separator).test?.(char)) parts.push("");
    else if (depth === 0 && char === separator) parts.push("");
    else parts[parts.length - 1] += char;
  }
  return parts.map((part) => part.trim()).filter(Boolean);
}

/** Replace min(), max() and clamp() by one of their arguments. */
export function withoutMath(value, isSize = false) {
  const start = value.search(/\b(?:min|max|clamp)\(/);
  if (start < 0) return value;
  const open = value.indexOf("(", start);
  let end = open + 1;
  for (let depth = 1; depth; end += 1) {
    if (value[end] === "(") depth += 1;
    if (value[end] === ")") depth -= 1;
  }
  const name = value.slice(start, open);
  const options = splitTop(value.slice(open + 1, end - 1), ",");
  const relative = options.find((option) => /%|v[wh]/.test(option));
  const kept =
    name === "clamp" ? options[2] : name === "max" ? options[0] : (isSize && relative) || options[0];
  return withoutMath(value.slice(0, start) + kept + value.slice(end), isSize);
}

/** "auto minmax(0, 1fr) 320px" becomes [{auto}, {share: 1, least: "0"}, {width: "320px"}]. */
export function readTracks(value) {
  return splitTop(value, " ").flatMap((track) => {
    const repeated = track.match(/^repeat\((\d+|auto-fit|auto-fill),\s*(.+)\)$/);
    if (repeated) {
      const inner = readTracks(repeated[2]);
      if (repeated[1].startsWith("auto")) return [{ ...inner[0], repeats: true }];
      return Array.from({ length: Number(repeated[1]) }, () => inner).flat();
    }
    const [least, most] = track.startsWith("minmax(")
      ? splitTop(track.slice(7, -1), ",")
      : ["0", track];
    if (most.endsWith("fr")) return [{ share: Number.parseFloat(most), least }];
    if (/^[\d.]+(px|%)$/.test(most)) return [{ width: most, least }];
    return [{ auto: true }];
  });
}

const plain = (prop, value) => postcss.decl({ prop, value });

function ruleFor(selectors, suffix, declarations) {
  // The header of a dialog has its own arrangement, so "header" means the one of the page here.
  const exact = selectors.map((one) => (one === "header" ? "body > header" : one) + suffix);
  const rule = postcss.rule({ selector: exact.join(",\n") });
  for (const [prop, value] of Object.entries(declarations)) rule.append(plain(prop, value));
  return rule;
}

function gaps(value) {
  const [row, column = row] = splitTop(value || "0px", " ");
  return { row: row === "0" ? "0px" : row, column: column === "0" ? "0px" : column };
}

function flexGapRules(selectors, box) {
  const { row, column } = gaps(box.gap);
  if (box["flex-direction"]?.startsWith("column"))
    return [ruleFor(selectors, " > * + *", { "margin-top": row })];
  if (box["flex-wrap"] === "wrap")
    return [ruleFor(selectors, " > *", { "margin-right": column, "margin-bottom": row })];
  return [
    ruleFor(selectors, " > * + *", { "margin-left": column }),
    // Plain text next to a checkbox or an icon is no element, so the space belongs to the latter.
    ruleFor(selectors, " > input[type=checkbox]:only-child", { "margin-right": column }),
    ruleFor(selectors, " > svg:only-child", { "margin-right": column }),
  ];
}

/** The same arrangement as a grid, for browsers that only have flexible boxes. */
function gridRules(selectors, box, isChange) {
  const { row, column } = gaps(box.gap);
  const known = selectors.map((one) => FIXED_COLUMNS.get(one)).find(Boolean);
  const tracks = readTracks(known || box["grid-template-columns"] || "1fr");
  const every = (suffix, declarations) =>
    ruleFor(selectors, ` > *:nth-child(${suffix})`, declarations);
  // With fewer columns than before, an item that had a space on its left can now be the first.
  const reset = { "min-width": "0", ...(isChange ? { "margin-left": "0" } : {}) };
  if (tracks[0].repeats) {
    return [
      ruleFor(selectors, "", { display: "flex", "flex-flow": "row wrap" }),
      every("n", {
        ...reset,
        flex: `1 1 ${tracks[0].least}`,
        "margin-right": column,
        "margin-bottom": row,
      }),
    ];
  }
  if (tracks.length === 1) {
    const rules = [
      ruleFor(selectors, "", { display: "flex", "flex-flow": "column nowrap", "align-items": "stretch" }),
      every("n", { ...reset, flex: "none", width: "auto", "max-width": "100%" }),
      every("n + 2", { "margin-top": row }),
    ];
    readTracks(box["grid-template-rows"] || "").forEach((track, index) => {
      if (track.share) {
        rules.push(every(String(index + 1), { flex: `${track.share} 1 auto`, "min-height": track.least }));
      }
    });
    return rules;
  }
  const count = tracks.length;
  if (tracks.some((track) => track.auto)) {
    const isWrapping = selectors.some((one) => WRAPPING_ROWS.has(one));
    return [
      ruleFor(selectors, "", { display: "flex", "flex-flow": isWrapping ? "row wrap" : "row nowrap" }),
      every("n", { ...reset, width: "auto" }),
      every("n + 2", { "margin-left": column }),
      ...tracks.map((track, index) =>
        every(
          String(index + 1),
          track.share
            ? { flex: `${track.share} 1 ${track.least === "0" ? "0%" : track.least}` }
            : { flex: track.width ? `0 1 ${track.width}` : "none" }
        )
      ),
    ];
  }
  // Every width is known, so the rows of such a grid line up without a grid.
  const taken = [
    ...tracks.filter((track) => track.width).map((track) => track.width),
    ...Array.from({ length: count - 1 }, () => column),
  ];
  const shares = tracks.reduce((sum, track) => sum + (track.share || 0), 0);
  return [
    ruleFor(selectors, "", { display: "flex", "flex-flow": "row wrap" }),
    every("n", { ...reset, flex: "none", "max-width": "none" }),
    every(`n + ${count + 1}`, { "margin-top": row }),
    ...tracks.map((track, index) =>
      every(count === 1 ? "n" : `${count}n + ${index + 1}`, {
        ...(index ? { "margin-left": column } : {}),
        width:
          track.width ||
          // A pixel to spare keeps rounding from pushing the last column to the next line.
          `calc((100% - ${taken.join(" - ")} - 1px) * ${+(track.share / shares).toFixed(4)})`,
      })
    ),
  ];
}

const BOX = /^(display|flex-direction|flex-wrap|gap|grid-template-columns|grid-template-rows)$/;

export function convertStyles(source) {
  const root = postcss.parse(source);
  root.walkAtRules("container", (rule) => {
    // The width of the window stands in for the width of the panel.
    rule.name = "media";
    rule.params = "(max-width: 1100px)";
  });
  root.walkRules(/::backdrop/, (rule) => rule.remove());
  root.walkRules(/:focus-visible/, (rule) => {
    rule.selectors = rule.selectors.map((one) => one.replace(/:focus-visible/g, ":focus"));
  });
  root.walkDecls((decl) => {
    const { prop } = decl;
    if (prop === "inset") {
      const [top, right = top, bottom = top, left = right] = splitTop(decl.value, " ");
      decl.replaceWith(
        Object.entries({ top, right, bottom, left }).map(([side, value]) => plain(side, value))
      );
      return;
    }
    // Old browsers ignore a weight like 650, and "start" outside of a grid.
    if (prop === "font-weight" && /^\d50$/.test(decl.value)) decl.value = "bold";
    if (prop === "align-items" && decl.value === "start") decl.value = "flex-start";
    if (prop === "user-select") {
      decl.before(plain("-webkit-user-select", decl.value));
      decl.before(plain("-moz-user-select", decl.value));
    }
    if (prop === "overflow-wrap" && decl.value === "anywhere") {
      decl.value = "break-word";
      decl.after(plain("word-break", "break-word"));
    }
    if (prop.startsWith("grid-") || !/\b(min|max|clamp)\(/.test(decl.value)) return;
    const original = decl.value;
    decl.value = withoutMath(original, /width|height/.test(prop));
    const limit = original.match(/^min\((?:(\d+px),.*|.*, (\d+px))\)$/);
    if (prop === "width" && limit) decl.after(plain("max-width", limit[1] || limit[2]));
    if (prop === "min-width") decl.value = "0";
  });

  // A rule for a narrow window often changes only one part, so remember the rest of the box.
  const boxes = new Map();
  const boxOf = (selector) => {
    // ".photo-panel .table-tools.wide" builds on what is known about ".table-tools".
    const names = selector.split(/[\s>+~]+/).pop().match(/^[a-z]+|[.#][\w-]+/g) || [];
    return Object.assign({}, ...names.map((name) => boxes.get(name)), boxes.get(selector));
  };
  const rules = [];
  root.walkRules((rule) => {
    if (!/keyframes$/.test(rule.parent.name || "")) rules.push(rule);
  });
  rules.forEach((rule) => {
    const own = {};
    rule.walkDecls(BOX, (decl) => {
      own[decl.prop] = decl.value;
    });
    const isSpanning = rule.some((node) => node.prop === "grid-column" && node.value === "1 / -1");
    const order = rule.nodes.find((node) => node.prop === "grid-row")?.value;
    const extra = [];
    if (isSpanning) {
      // Twice the class outweighs the width that the row gives its children.
      const strong = rule.selectors.map((one) => `body ${one}${one.includes(".") ? one.match(/\.[\w-]+/)[0] : ""}`);
      extra.push(ruleFor(strong, ":nth-child(n)", { flex: "0 0 100%", "margin-left": "0" }));
    }
    if (rule.some((node) => node.prop === "justify-self" && node.value === "start"))
      extra.push(ruleFor(rule.selectors, "", { "align-self": "flex-start" }));
    const height = rule.nodes.find((node) => node.prop === "min-height")?.value;
    const lists = rule.selectors.filter((one) => /\bselect$/.test(one));
    // Firefox 52 writes the choice at the top of a list that only has a least height.
    if (height && lists.length) rule.after(ruleFor(lists, "", { height }));
    if (order) extra.push(ruleFor(rule.selectors, "", { order: order === "1" ? "-1" : order }));
    const isInMedia = rule.parent.type === "atrule";
    const groups = new Map();
    const isChange = rule.selectors.some((one) => boxOf(one).display);
    const wasFlex = new Set(rule.selectors.filter((one) => boxOf(one).display?.endsWith("flex")));
    if (Object.keys(own).length) {
      for (const one of rule.selectors) {
        const box = { ...boxOf(one), ...own };
        if (!isInMedia) boxes.set(one, box);
        const key = JSON.stringify(box);
        groups.set(key, [...(groups.get(key) || []), one]);
      }
    }
    const spaced = [];
    const forGrid = [];
    for (const [key, selectors] of groups) {
      const box = JSON.parse(key);
      const isGrid = box.display?.endsWith("grid");
      // Firefox 52 shares out the space of a grid only if the grid has a height.
      if (isGrid && height?.includes("vh") && box["grid-template-rows"]?.includes("fr"))
        forGrid.push(ruleFor(selectors, "", { height }));
      if (isGrid && selectors.some((one) => wasFlex.has(one))) {
        forGrid.push(ruleFor(selectors, "", { "grid-gap": box.gap }));
        forGrid.push(ruleFor(selectors, " > * + *", { "margin-left": "0" }));
      }
      if ((own.gap || own["grid-template-columns"]) && !box.display) {
        throw new Error(`Give ${selectors.join(", ")} its "display" in the same rule, or before it`);
      }
      if (isGrid) extra.push(...gridRules(selectors, box, isChange));
      else if (box.display?.endsWith("flex") && box.gap) spaced.push(...flexGapRules(selectors, box));
    }
    rule.walkDecls("gap", (decl) => {
      const isGrid = [...groups.keys()].some((key) => JSON.parse(key).display?.endsWith("grid"));
      // Where a browser knows the gap of a flexible box after all, the margins replace it.
      if (isGrid) decl.prop = "grid-gap";
      else decl.value = "0";
    });
    for (const [params, changes] of [
      ["not (display: grid)", extra],
      ["(display: grid)", forGrid],
    ]) {
      if (changes.length) rule.after(postcss.atRule({ name: "supports", params, nodes: changes }));
    }
    if (spaced.length) rule.after(spaced);
  });
  return root.toString() + OLD_DIALOG + OLD_HEADER + OLD_TOOLBAR;
}

export async function convertScript(source) {
  // Chrome 49 only knows the older name in the markup that the script writes.
  const { code, warnings } = await transform(source.replace(/<use href=/g, "<use xlink:href="), {
    target: "es2015",
    minify: true,
    charset: "utf8",
  });
  // esbuild lets newer regular expressions and numbers through, and they fail in the old browser.
  const late = warnings[0]?.text || code.match(/new RegExp\("[^\n]{0,60}/)?.[0];
  if (late) throw new Error(`Old browsers cannot run this: ${late}`);
  return code;
}

/** The page's own style and script. Scripts with a source and the small ES5 checks are not it. */
export function inlineParts(html) {
  const style = html.match(/<style>([\s\S]*?)<\/style>/)?.[1];
  const script = html.match(/<script id="workbenchScript">([\s\S]*?)<\/script>/)?.[1];
  if (!style || !script) throw new Error("index.html has no inline style or workbench script");
  return { style, script };
}

async function main() {
  const read = (file) => readFile(path.join(webapp, file), "utf8");
  const { style, script } = inlineParts(await read("index.html"));
  const scripts = [await read("assets/js/photo-markers.js"), await read("assets/js/restored-photos.js"), script];
  const out = path.join(webapp, "assets/old-browsers");
  await mkdir(out, { recursive: true });
  const styles = `${style}\n${await read("assets/css/photo-markers.css")}`;
  await writeFile(path.join(out, "workbench.css"), convertStyles(styles));
  await writeFile(path.join(out, "workbench.js"), await convertScript(scripts.join("\n;\n")));
  process.stdout.write("Converted the workbench for old browsers\n");
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
