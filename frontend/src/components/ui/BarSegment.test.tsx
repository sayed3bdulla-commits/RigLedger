import { render } from "@testing-library/react";
import type { BarShapeProps } from "recharts";
import { describe, expect, it } from "vitest";

import { Segment, type Row } from "./BarSegment";

const ROW: Row = { day: "2026-12-01", label: "1/12", total: "3", values: {}, s0: 2, s1: 1, s2: -1, top: 1, bottom: 2 };
const path = (position: number, height: number) => {
  const p = { x: 0, y: 10, width: 10, height, fill: "red", payload: ROW } as unknown as BarShapeProps;
  const { container } = render(<svg><Segment {...p} position={position} /></svg>);
  return container.querySelector("path")?.getAttribute("d") ?? null;
};

describe("a stacked bar's segment", () => {
  it("rounds only the outer end of the stack, above zero and below it", () => {
    expect(path(1, 20)).toBe("M0,30 V14 Q0,10 4,10 H6 Q10,10 10,14 V30 Z"); // the top one
    expect(path(2, 20)).toBe("M0,10 V26 Q0,30 4,30 H6 Q10,30 10,26 V10 Z"); // the lowest, below zero
    expect(path(0, 20)).toBe("M0,30 V12 Q0,12 0,12 H10 Q10,12 10,12 V30 Z"); // inside: square, with a gap over it
  });

  it("draws nothing for a day without this part", () => {
    expect(path(0, 0)).toBeNull();
  });
});
