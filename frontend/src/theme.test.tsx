import { MantineProvider, SegmentedControl } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { Providers } from "./Providers";
import { theme } from "./theme";

const luminance = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

describe("theme", () => {
  it("fills the active segment of every segmented control with the brand colour and its ink", () => {
    render(
      <MantineProvider theme={theme}>
        <SegmentedControl aria-label="s" value="a" onChange={() => undefined} data={[{ value: "a", label: "A" }, { value: "b", label: "B" }]} />
      </MantineProvider>,
    );
    const label = screen.getByText("A").closest("label") as HTMLElement;
    expect(label.className).toMatch(/gp-seg-label/);
    expect(document.querySelector(".gp-seg-indicator")).not.toBeNull();
    const css = readFileSync("src/styles.css", "utf8");
    expect(css).toMatch(/\.gp-seg-indicator[^{]*\{[^}]*background:\s*var\(--gp-brand\)/);
    expect(css).toMatch(/\.gp-seg-label\[data-active\][^{]*\{[^}]*color:\s*var\(--gp-brand-ink\)/);
  });

  it("keeps the active label above 4.5:1 in both schemes", () => {
    const css = readFileSync("src/styles.css", "utf8");
    const light = /--gp-brand:\s*(#\w+);\s*--gp-brand-ink:\s*(#\w+)/.exec(css)!;
    const dark = /data-mantine-color-scheme="dark"\][^}]*--gp-brand:\s*(#\w+);\s*--gp-brand-ink:\s*(#\w+)/.exec(css)!;
    expect(contrast(light[1], light[2])).toBeGreaterThanOrEqual(4.5);
    expect(contrast(dark[1], dark[2])).toBeGreaterThanOrEqual(4.5);
  });
});

/** The value of a token in the light (`:root {`) or dark block of styles.css. */
const token = (scheme: "light" | "dark", name: string) => {
  const css = readFileSync("src/styles.css", "utf8");
  const head = scheme === "light" ? ":root {" : ':root[data-mantine-color-scheme="dark"] {';
  const block = css.slice(css.indexOf(head), css.indexOf("}", css.indexOf(head)));
  return new RegExp(`--${name}:\\s*(#\\w{6})`).exec(block)![1];
};

describe("colours", () => {
  it.each(["light", "dark"] as const)("keeps muted text readable on the page and the panels (%s)", (scheme) => {
    const muted = token(scheme, "gp-muted");
    for (const under of ["gp-surface", "gp-bg", "gp-raise"]) {
      expect(contrast(muted, token(scheme, under))).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(["light", "dark"] as const)("keeps the active menu item and links readable (%s)", (scheme) => {
    expect(contrast(token(scheme, "gp-accent"), token(scheme, "gp-brand-soft"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(token(scheme, "gp-accent"), token(scheme, "gp-surface"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(token(scheme, "gp-ink"), token(scheme, "gp-surface"))).toBeGreaterThanOrEqual(7);
  });

  it("puts white button text on a blue that passes in both schemes", () => {
    const brand = theme.colors!.brand!;
    expect(contrast(brand[6], "#ffffff")).toBeGreaterThanOrEqual(4.5); // light filled
    expect(contrast(brand[4], "#ffffff")).toBeGreaterThanOrEqual(4.5); // dark filled
    expect(theme.primaryShade).toEqual({ light: 6, dark: 4 });
  });

  it("names an accent colour, so the edit toggle's colour resolves", () => {
    expect(theme.colors!.accent).toEqual(theme.colors!.brand);
  });
});

describe("colour scheme", () => {
  const show = () => render(<Providers queryClient={new QueryClient()}><p>x</p></Providers>);

  it("opens in dark navy on a first visit", () => {
    window.localStorage.removeItem("mantine-color-scheme-value");
    show();
    expect(document.documentElement).toHaveAttribute("data-mantine-color-scheme", "dark");
  });

  it("keeps a choice saved in this browser", () => {
    window.localStorage.setItem("mantine-color-scheme-value", "light");
    show();
    expect(document.documentElement).toHaveAttribute("data-mantine-color-scheme", "light");
    window.localStorage.removeItem("mantine-color-scheme-value");
  });
});
