import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { ApiError } from "../../api/client";
import i18n from "../../i18n";
import { errorMessage, isCancelled } from "../../lib/format";
import { theme } from "../../theme";
import { ErrorAlert } from "./ErrorAlert";

const show = (error: unknown) => render(<MantineProvider theme={theme}><ErrorAlert error={error} /></MantineProvider>);

describe("a cancelled action password says nothing", () => {
  it("has no words and no alert for a cancel, and words for anything else", () => {
    const t = i18n.getFixedT("ar");
    const cancelled = new ApiError(0, "action_cancelled");
    expect(isCancelled(cancelled)).toBe(true);
    expect(errorMessage(t, cancelled)).toBe("");
    expect(isCancelled(new ApiError(403, "forbidden"))).toBe(false);
    expect(errorMessage(t, new ApiError(403, "forbidden"))).toBe("لا تملك صلاحية لهذه الصفحة.");
  });

  it("renders nothing for no error or a cancel, the red alert for a real failure", () => {
    const { unmount } = show(null);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    unmount();
    const again = show(new ApiError(0, "action_cancelled"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    again.unmount();
    show(new ApiError(0, "network_error"));
    expect(screen.getByRole("alert")).toHaveTextContent(i18n.getFixedT("ar")("errors.network_error"));
  });

  it("hides, on every page, a red alert left with no words (pages that print the message without asking first)", () => {
    const css = readFileSync("src/styles.css", "utf8");
    expect(css).toContain(".mantine-Alert-root:has(> .mantine-Alert-wrapper > .mantine-Alert-body:empty) { display: none; }");
  });
});
