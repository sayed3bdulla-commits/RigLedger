import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { cloneElement, type ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";

import { theme } from "../../theme";
import { overviewData } from "./fixtures";
import { Pulse } from "./Pulse";

// jsdom has no layout, so the chart gets a fixed size here to draw at all.
vi.mock("recharts", async (original) => {
  const real = await original<typeof import("recharts")>();
  return {
    ...real,
    ResponsiveContainer: ({ children }: { children: ReactElement<{ width?: number; height?: number }> }) =>
      <div>{cloneElement(children, { width: 640, height: 200 })}</div>,
  };
});

describe("overview: earnings pulse chart", () => {
  it("draws income, electricity and net as three lines, with no bars", () => {
    const { container } = render(<MantineProvider theme={theme}><Pulse data={overviewData()} loading={false} /></MantineProvider>);
    expect(screen.getByRole("region", { name: "آخر 7 أيام" })).toBeInTheDocument();
    expect(container.querySelectorAll(".recharts-line")).toHaveLength(3);
    expect(container.querySelector(".recharts-bar")).toBeNull();
    expect(container.querySelectorAll("path.recharts-line-curve")).toHaveLength(3);
  });
});
