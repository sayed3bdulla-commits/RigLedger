import { createContext, useContext, useState, type ReactNode } from "react";

/** Graphics cards and ASIC machines are two separate businesses on this panel: every page shows one. */
export type Section = "gpu" | "asic";
const KEY = "panel-section";

function remembered(): Section {
  try {
    return localStorage.getItem(KEY) === "asic" ? "asic" : "gpu";
  } catch {
    return "gpu";
  }
}

const Context = createContext<{ section: Section; setSection: (s: Section) => void }>({ section: "gpu", setSection: () => {} });

export function SectionProvider({ children }: { children: ReactNode }) {
  const [section, set] = useState<Section>(remembered);
  const setSection = (next: Section) => {
    set(next);
    try {
      localStorage.setItem(KEY, next);
    } catch {
      // A blocked store only means the choice isn't remembered.
    }
  };
  return <Context.Provider value={{ section, setSection }}>{children}</Context.Provider>;
}

export const useSection = () => useContext(Context);
