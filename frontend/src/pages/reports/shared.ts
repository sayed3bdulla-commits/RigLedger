import { trimDecimal } from "../../lib/format";

export interface ProjectShare { partner_id: number; project_id: number; project: string; percent: string; net_usd: string }
export interface Partner { id: number; code: string; name: string }

export const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;
export const n = (v: string | null | undefined) => Number(v ?? 0);
export const percentText = (v: string) => `${Number(v).toFixed(Number(v) % 1 === 0 ? 0 : 1)}%`;

/** kWh for reading: at most 2 decimals. */
export function qty(v: unknown) {
  const s = trimDecimal(String(v ?? "0"));
  return s.includes(".") ? s.replace(/(\.\d{2})\d+$/, "$1") : s;
}
