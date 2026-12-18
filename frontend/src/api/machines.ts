// Mirrors the round-5 machine routes (backend/app/api, R5-brief "Contract"). Each asks for the action
// password through the app's global prompt (api/client.ts), so none of them takes one here.
import { api } from "./client";

/** A GPU machine's code and the one command that installs its agent with it. `linux` serves HiveOS
 *  too. The code keeps working until a new one is made for the same machine. */
export interface MachineCode {
  device_id: number;
  name: string;
  code: string;
  commands: { linux: string; windows: string };
}

/** What the panel found at an ASIC's address when it was added or its address changed. */
export interface AsicAdded {
  device_id: number;
  name: string;
  reachable: boolean;
  kind: "cgminer" | "iceriver" | null;
  model: string | null;
}

const post = <T>(url: string, body: unknown) => api<T>(url, { method: "POST", body });

export const machinesApi = {
  /** A new GPU machine and its code; with no name the server gives a placeholder the machine's own
   *  name replaces when it connects. */
  newGpu: (name: string | null) => post<MachineCode>("/api/machines/code", { name }),
  /** A new code for a GPU machine already on the panel: the old code stops at once, and the old
   *  agent token once the new code is used. */
  newCode: (deviceId: number) => post<MachineCode>(`/api/machines/${deviceId}/code`, {}),
  /** An ASIC by its local address; the panel reads the rest from it. */
  addAsic: (name: string | null, ip: string) => post<AsicAdded>("/api/machines/asic", { name, ip }),
  setIp: (deviceId: number, ip: string) => api<AsicAdded>(`/api/machines/${deviceId}/ip`, { method: "PUT", body: { ip } }),
};

/** A local address the server will take: IPv4 in 10/8, 172.16/12, 192.168/16 or 100.64/10 (Tailscale).
 *  The server checks again (422 `bad_ip`); this only spares a round trip for a typo. */
export function isLocalIp(value: string): boolean {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(value.trim());
  if (!m) return false;
  const [a, b, c, d] = m.slice(1).map(Number);
  if ([a, b, c, d].some((x) => x > 255)) return false;
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127);
}
