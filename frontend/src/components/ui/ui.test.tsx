import { DirectionProvider, MantineProvider } from "@mantine/core";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { theme } from "../../theme";
import { ChartFrame } from "./ChartFrame";
import { FigureTile } from "./FigureTile";
import { KpiCard } from "./KpiCard";
import { PageHeader } from "./PageHeader";
import { Panel } from "./Panel";
import { PeriodSummary } from "./PeriodSummary";
import { RangePicker } from "./RangePicker";
import { partnerColor, seriesColor } from "./series";
import { SourceTag, StatusDot } from "./StatusDot";
import { StatusPill } from "./StatusPill";

const show = (ui: ReactNode) => render(<MantineProvider theme={theme}>{ui}</MantineProvider>);

describe("seriesColor", () => {
  it("follows the fixed palettes and folds the ninth series on into Other", () => {
    expect(seriesColor(0, "light")).toBe("#2a78d6");
    expect(seriesColor(7, "light")).toBe("#e34948");
    expect(seriesColor(0, "dark")).toBe("#3987e5");
    expect(seriesColor(8, "dark")).toBe("#6b7389");
    expect(seriesColor(12, "light")).toBe("#848b9e");
  });
});

describe("partnerColor", () => {
  const OTHER = ["#848b9e", "#6b7389"];
  it.each([1, 2, 7, 8, 9, 60])("gives %i partners a colour each, none of them the grey of «the rest»", (count) => {
    for (const scheme of ["light", "dark"] as const) {
      const colours = Array.from({ length: count }, (_, i) => partnerColor(i, scheme));
      expect(new Set(colours).size).toBe(count);
      for (const c of colours) expect(OTHER).not.toContain(c);
    }
  });

  it("starts with the series palette, so few partners look as before, and is the same every time", () => {
    for (let i = 0; i < 8; i++) expect(partnerColor(i, "light")).toBe(seriesColor(i, "light"));
    expect(partnerColor(8, "light")).toMatch(/^hsl\(\d+ 62% 42%\)$/);
    expect(partnerColor(8, "dark")).toMatch(/^hsl\(\d+ 62% 62%\)$/);
    expect(partnerColor(23, "dark")).toBe(partnerColor(23, "dark"));
    expect(partnerColor(-1, "light")).toBe("#848b9e"); // not found
  });
});

describe("ChartFrame", () => {
  const legend = [
    { key: "a", label: "RTX 3090", color: "#2a78d6" },
    { key: "b", label: "RTX 4090", color: "#eb6834" },
  ];

  it("shows the period first and opens the days from a labelled, pressed-state button, no table", async () => {
    show(
      <ChartFrame title="الربح اليومي" legend={legend} summary={<div data-testid="summary" />}>
        <div data-testid="chart" />
      </ChartFrame>,
    );
    expect(screen.getByTestId("summary")).toBeInTheDocument();
    expect(screen.queryByTestId("chart")).not.toBeInTheDocument();
    expect(screen.queryByText("RTX 3090")).not.toBeInTheDocument(); // the summary names its parts
    expect(screen.queryByRole("button", { name: "عرض كجدول" })).not.toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "الأيام" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("chart")).toBeInTheDocument();
    expect(screen.getByText("RTX 3090")).toBeInTheDocument(); // legend for two series
    expect(screen.queryByTestId("summary")).not.toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows the bars and no button when there is no summary, and no legend for one series", () => {
    show(
      <ChartFrame title="الكهرباء" legend={[legend[0]]}>
        <div data-testid="chart" />
      </ChartFrame>,
    );
    expect(screen.getByTestId("chart")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "الأيام" })).not.toBeInTheDocument();
    expect(screen.queryByText("RTX 3090")).not.toBeInTheDocument();
  });
});

describe("PeriodSummary", () => {
  it("gives the total and each part with its share of what was earned", () => {
    show(
      <PeriodSummary total="10" totalLabel="صافي 7 أيام" format={(v) => `$${Number(v).toFixed(2)}`}
        items={[{ key: "a", label: "RTX 3090", color: "#111", value: "7.5" }, { key: "b", label: "RTX 4080", color: "#222", value: "2.5" }]} />,
    );
    expect(screen.getByText("صافي 7 أيام")).toBeInTheDocument();
    expect(screen.getByText("$10.00")).toBeInTheDocument();
    expect(screen.getByText("$7.50")).toBeInTheDocument();
    expect(screen.getByText("75%")).toBeInTheDocument();
    expect(screen.getByText("25%")).toBeInTheDocument();
  });
});

describe("Panel, FigureTile, StatusPill", () => {
  it("render their title, hint, figure and a pill that never rests on colour alone", () => {
    show(
      <Panel title="الأجهزة" hint="آخر قراءة قبل دقيقة" actions={<button type="button">تحديث</button>}>
        <FigureTile label="صافي اليوم" value="$12.40" sub="أمس $10.00" tone="hero" />
        <StatusPill tone="good" icon={<span>●</span>} label="يعمل" />
      </Panel>,
    );
    expect(screen.getByRole("heading", { name: "الأجهزة" })).toBeInTheDocument();
    expect(screen.getByText("آخر قراءة قبل دقيقة")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "تحديث" })).toBeInTheDocument();
    expect(screen.getByText("$12.40")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("صافي اليوم")).toBeInTheDocument();
    expect(screen.getByText("يعمل").closest("[data-tone]")).toHaveAttribute("data-tone", "good");
  });
});

describe("PageHeader", () => {
  it("gives the page its one h1 with a small eyebrow, one line under it and the actions", () => {
    show(<PageHeader eyebrow="مساحة العمل" title="نظرة عامة" subtitle="كل الأجهزة في مكان واحد." actions={<button type="button">تصدير</button>} />);
    expect(screen.getByRole("heading", { level: 1, name: "نظرة عامة" })).toBeInTheDocument();
    expect(screen.getByText("مساحة العمل")).toHaveClass("gp-eyebrow");
    expect(screen.getByText("كل الأجهزة في مكان واحد.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "تصدير" })).toBeInTheDocument();
  });
});

describe("Panel", () => {
  it("is a region named by its title, with the eyebrow above it", () => {
    show(<Panel eyebrow="الأرباح" title="صافي آخر 30 يوم"><p>x</p></Panel>);
    const region = screen.getByRole("region", { name: "صافي آخر 30 يوم" });
    expect(within(region).getByText("الأرباح")).toHaveClass("gp-eyebrow");
  });

  it("draws no head when it has nothing to put in one", () => {
    const { container } = show(<Panel><p>x</p></Panel>);
    expect(container.querySelector(".gp-panel-head")).toBeNull();
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });
});

describe("KpiCard", () => {
  it("shows the label, the number left-to-right and the line under it, with its edge colour", () => {
    show(<KpiCard label="صافي اليوم" value="$12.40" sub="أمس $10.00" accent="green" hero />);
    const card = screen.getByRole("group", { name: "صافي اليوم" });
    expect(card).toHaveAttribute("data-accent", "green");
    expect(card).toHaveAttribute("data-hero");
    expect(within(card).getByText("$12.40")).toHaveAttribute("dir", "ltr");
    expect(within(card).getByText("أمس $10.00")).toBeInTheDocument();
    expect(card).not.toHaveAttribute("data-estimate");
  });

  it("marks an estimate with the word and the hatched edge, and a loss in the bad colour", () => {
    show(<KpiCard label="ربح التعدين" value="-$1.20" estimate negative accent="violet" />);
    const card = screen.getByRole("group", { name: "ربح التعدين" });
    expect(card).toHaveAttribute("data-estimate");
    expect(card).toHaveAttribute("data-negative");
    expect(within(card).getByText("تقديري")).toBeInTheDocument();
  });

  it("holds the place while loading and says «—» when there is no figure", () => {
    show(<>
      <KpiCard label="الكهرباء" value="$3.00" loading />
      <KpiCard label="الإيجار" value={null} />
    </>);
    const loading = screen.getByRole("group", { name: "الكهرباء" });
    expect(loading).toHaveAttribute("aria-busy", "true");
    expect(within(loading).queryByText("$3.00")).not.toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "الإيجار" })).getByText("—")).toBeInTheDocument();
  });
});

describe("RangePicker", () => {
  const options = [
    { value: "1", label: "24 ساعة" }, { value: "7", label: "7 أيام" },
    { value: "30", label: "30 يوم", disabled: true }, { value: "all", label: "الكل" },
  ];
  function Picker({ onChange }: { onChange: (v: string) => void }) {
    const [value, setValue] = useState("7");
    return <RangePicker label="الفترة" value={value} options={options} onChange={(v) => { setValue(v); onChange(v); }} />;
  }
  const rtl = (ui: ReactNode) => render(
    <DirectionProvider initialDirection="rtl" detectDirection={false}><MantineProvider theme={theme}>{ui}</MantineProvider></DirectionProvider>,
  );

  it("is a radio group with one tab stop on the chosen option, chosen by a click", async () => {
    const onChange = vi.fn();
    rtl(<Picker onChange={onChange} />);
    const group = screen.getByRole("radiogroup", { name: "الفترة" });
    const radios = within(group).getAllByRole("radio");
    expect(radios.map((r) => r.getAttribute("tabindex"))).toEqual(["-1", "0", "-1", "-1"]);
    expect(screen.getByRole("radio", { name: "7 أيام" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("radio", { name: "24 ساعة" }));
    expect(onChange).toHaveBeenLastCalledWith("1");
    expect(screen.getByRole("radio", { name: "24 ساعة" })).toHaveAttribute("aria-checked", "true");
  });

  it("moves with the arrows in the reading direction, skips a disabled option, and jumps with Home and End", async () => {
    const onChange = vi.fn();
    rtl(<Picker onChange={onChange} />);
    screen.getByRole("radio", { name: "7 أيام" }).focus();
    await userEvent.keyboard("{ArrowLeft}"); // next in Arabic, over the disabled «30 يوم»
    expect(onChange).toHaveBeenLastCalledWith("all");
    expect(screen.getByRole("radio", { name: "الكل" })).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith("7");
    await userEvent.keyboard("{Home}");
    expect(onChange).toHaveBeenLastCalledWith("1");
    await userEvent.keyboard("{End}");
    expect(onChange).toHaveBeenLastCalledWith("all");
  });
});

describe("StatusDot and SourceTag", () => {
  it("say the state in words, never by colour alone", () => {
    show(<>
      <StatusDot state="salad" />
      <StatusDot state="rented" label={false} />
      <SourceTag source="mining" coin="xmr" />
      <SourceTag source="clore" />
    </>);
    expect(screen.getByText("على Salad").closest("[data-state]")).toHaveAttribute("data-state", "salad");
    expect(screen.getByRole("img", { name: "مؤجّر" })).toHaveAttribute("data-state", "rented");
    expect(screen.getByText("تعدين XMR")).toHaveAttribute("data-source", "mining");
    expect(screen.getByText("Clore")).toHaveAttribute("data-source", "clore");
  });
});
