// Every text colour must be readable on everything it can stand on, in both themes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const css = readFileSync(new URL("./style.css", import.meta.url), "utf8");
const colors: Record<string, [string, string]> = {}; // light, dark
for (const [, name, light, dark, both] of
  css.matchAll(/--([\w-]+): (?:light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)|(#[0-9a-f]{6}));/g))
  colors[name] = [light ?? both, dark ?? both];

const HUES = ["blue", "teal", "violet", "pink", "indigo", "steel"];

/** How bright a colour is, by the rules of WCAG. */
function light(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16) / 255)
    .map((part) => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function check(texts: string[], backgrounds: string[]) {
  for (const text of texts)
    for (const ground of backgrounds)
      for (const theme of [0, 1]) {
        const [high, low] = [light(colors[text][theme]), light(colors[ground][theme])].sort((a, b) => b - a);
        const contrast = (high + 0.05) / (low + 0.05);
        assert.ok(contrast >= 5, `${text} on ${ground}, ${theme ? "dark" : "light"}: ${contrast.toFixed(2)}`);
      }
}

test("text can be read on every background", () => {
  check(["ink", "muted", "accent", "agent", "check", "good", "wait", "bad"],
        ["page", "panel", "soft", ...HUES.map((hue) => `${hue}-tint`)]);
});

test("each colour can be read on its own tint, and black text on its band", () => {
  for (const hue of HUES) check([hue], ["page", "panel", `${hue}-tint`]);
  check(["ink"], HUES.map((hue) => `${hue}-band`));
});

test("the bar and the main button can be read", () => {
  check(["on-bar", "bar-muted"], ["bar"]);
  check(["on-accent"], ["accent"]);
});
