import { createTheme, type MantineColorsTuple } from "@mantine/core";

// The palette follows the design tokens in styles.css (--gp-*): dark navy by default (the owner's
// reference screenshots, 2026-12-17) with a light scheme beside it, a blue brand, and one hue per
// money meaning so income, electricity and net are never confused. Actual vs estimate is encoded by
// fill (solid vs hatched, see styles.css), not colour.
// primaryShade is 6 in the light scheme and 4 in the dark one for every colour below, so shade 6 is
// the light token and shade 4 the dark one. Brand: #2f63d6 (white text 5.4:1) / #3d6fe0 (white
// 4.6:1; the screenshots' #5b8def carries white at only 3.2:1, so filled controls use this step and
// #6d9bff, shade 3, is the accent for links and active text).
const brand: MantineColorsTuple = [
  "#eaf1ff", "#d3e1ff", "#a9c3ff", "#6d9bff", "#3d6fe0",
  "#3669db", "#2f63d6", "#2856bd", "#2048a0", "#1a3a82",
];
// Slate built on the light text tokens (ink #141b2d, ink-2 #46506a, muted #5f6880).
const ink: MantineColorsTuple = [
  "#f3f5fa", "#e2e6ef", "#c2c8d8", "#98a0b5", "#737c93",
  "#5f6880", "#46506a", "#353e57", "#232b42", "#141b2d",
];
const revenue: MantineColorsTuple = [
  "#e3f5ec", "#c6ebd8", "#97d8b9", "#62c497", "#34d399",
  "#1b9a68", "#128a5e", "#0f7b55", "#0b6446", "#074d36",
];
const energy: MantineColorsTuple = [
  "#fdf4e3", "#f8e5bf", "#f1d08c", "#e9b95a", "#fbbf24",
  "#c98e1c", "#b77b0a", "#a86a00", "#8a5700", "#6b4400",
];
const net: MantineColorsTuple = [
  "#e8f1fc", "#cde0f8", "#9fc3f1", "#6ea4e9", "#6d9bff",
  "#3987e5", "#2a78d6", "#2466b8", "#1d5396", "#164075",
];
// Status colours for Mantine components (Alert, Badge, Button, Text c=...): good #0f7b55 / #34d399,
// bad #c9302c / #f87171, warn #8a5700 (a darker step than the #a86a00 token, which is 4.4:1 on
// white) / #fbbf24. The dark steps are light enough that filled controls take dark ink (autoContrast).
const good: MantineColorsTuple = [
  "#e3f5ec", "#c6ebd8", "#97d8b9", "#62c497", "#34d399",
  "#1b9a68", "#0f7b55", "#0b6446", "#0a5a3f", "#074d36",
];
const bad: MantineColorsTuple = [
  "#fde9e8", "#fad0ce", "#f5a8a5", "#f48a88", "#f87171",
  "#dc4743", "#c9302c", "#a82724", "#8a1f1d", "#6b1816",
];
const warn: MantineColorsTuple = [
  "#fbf1de", "#f6e2b9", "#efce8a", "#e8bb5f", "#fbbf24",
  "#c48a12", "#8a5700", "#704600", "#5a3800", "#463000",
];
const violet: MantineColorsTuple = [
  "#f1edfe", "#e0d8fc", "#c4b5fa", "#b39ffb", "#a78bfa",
  "#8b6ef0", "#6d4fd8", "#5a3fbd", "#48329a", "#38277a",
];
// Dark scheme greys from the dark tokens: text 0, ink-2 1, muted 2, placeholder 3, input border 4,
// line 5 (hover), raise 6 (inputs, default buttons), surface 7, page 8.
const dark: MantineColorsTuple = [
  "#e6ebf5", "#c5cde0", "#8b97b0", "#6b7894", "#2a3756",
  "#1e2a44", "#16213a", "#111a2e", "#0b1120", "#070c18",
];

export const theme = createTheme({
  primaryColor: "brand",
  primaryShade: { light: 6, dark: 4 },
  // Filled controls pick ink or white text by contrast: white on both brand steps, dark ink on the
  // bright dark-scheme status colours.
  autoContrast: true,
  luminanceThreshold: 0.25,
  black: "#141b2d",
  white: "#ffffff",
  // `accent` is the brand under the name some components ask for (the edit toggle).
  colors: { brand, accent: brand, ink, revenue, energy, net, good, bad, warn, violet, dark },
  fontFamily: '"IBM Plex Sans Arabic", system-ui, sans-serif',
  headings: {
    fontFamily: '"Readex Pro", "IBM Plex Sans Arabic", system-ui, sans-serif',
    fontWeight: "700",
    sizes: {
      h1: { fontSize: "1.625rem", lineHeight: "1.35" },
      h2: { fontSize: "1.375rem", lineHeight: "1.4" },
      h3: { fontSize: "1.125rem", lineHeight: "1.45" },
    },
  },
  defaultRadius: "md",
  radius: { xs: "4px", sm: "6px", md: "10px", lg: "14px", xl: "20px" },
  cursorType: "pointer",
  focusRing: "always",
  components: {
    Badge: { defaultProps: { radius: "xl" } },
    Card: { defaultProps: { radius: "lg", withBorder: true } },
    Paper: { defaultProps: { radius: "lg" } },
    Accordion: { defaultProps: { radius: "lg" } },
    Table: { defaultProps: { highlightOnHover: true } },
    // The active segment is brand-filled with brand ink, light and dark alike (styles.css).
    SegmentedControl: { classNames: { indicator: "gp-seg-indicator", label: "gp-seg-label" } },
  },
});
