/** WCAG contrast for every token pair, both themes (spec section 11.4). */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(path.join(process.cwd(), "styles/tokens.css"), "utf8");

function block(selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
}

function lum(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: string, b: string): number {
  const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m);
  return (x + 0.05) / (y + 0.05);
}

const THEMES = { light: block('[data-theme="light"]'), dark: block('[data-theme="dark"]') };

// [foreground, background, minimum ratio]
const PAIRS: [string, string, number][] = [
  ["ink", "paper", 4.5],
  ["ink", "surface", 4.5],
  ["ink", "mist", 4.5],
  ["ink-muted", "paper", 4.5],
  ["ink-muted", "surface", 4.5],
  ["on-pine", "pine", 4.5],
  ["pine", "paper", 4.5],
  ["pine", "surface", 4.5],
  ["on-marigold", "marigold", 4.5],
  ["tomato", "paper", 4.5],
  ["tomato", "surface", 4.5],
  ["border", "paper", 3],
  ["border", "surface", 3],
  // The focus ring's Pine outline must stand out against the page; Marigold is the outer accent.
  ["pine", "mist", 3],
];

describe.each(Object.entries(THEMES))("%s theme contrast", (_name, t) => {
  it.each(PAIRS)("%s on %s", (fg, bg, min) => {
    const light = THEMES.light;
    const f = t[fg] ?? light[fg];
    const b = t[bg] ?? light[bg];
    expect(f, `missing token ${fg}`).toBeTruthy();
    expect(contrast(f, b)).toBeGreaterThanOrEqual(min);
  });
});
