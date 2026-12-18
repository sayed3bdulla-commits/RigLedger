import { IconChartLine, IconLayoutDashboard, IconSettings, IconTrendingUp } from "@tabler/icons-react";
import type { ComponentType } from "react";

import type { Permission } from "./api/types";

export type NavGroup = "workspace" | "account";
/** Sidebar groups in menu order; labels under nav_group.*. */
export const NAV_GROUPS: NavGroup[] = ["workspace", "account"];

export interface NavItem {
  key: string; // i18n key under nav.*
  path: string;
  icon: ComponentType<{ size?: number; stroke?: number }>;
  /** Who sees the item. Settings shows for anyone who can see one of its tabs (each tab checks its own). */
  permission: Permission;
  group: NavGroup;
  /** A page that only exists on one side of the panel. */
  only?: "gpu" | "asic";
  /** Reached from another page, not listed in the menu. */
  hidden?: boolean;
}

/** The whole panel in four pages (the owner, 2026-12-17: two or three pages plus settings). */
export const NAV_ITEMS: NavItem[] = [
  { key: "overview", path: "/", icon: IconLayoutDashboard, permission: "view", group: "workspace" },
  { key: "earnings", path: "/earnings", icon: IconChartLine, permission: "view", group: "workspace" },
  // Graphics cards only: Salad's demand and the rent platforms are about cards (the owner, round 5).
  { key: "market", path: "/market", icon: IconTrendingUp, permission: "view", group: "workspace", only: "gpu" },
  { key: "settings", path: "/settings", icon: IconSettings, permission: "view", group: "account" },
];

/** Old addresses of pages folded into the four: each goes to the page that holds its content now,
 *  keeping its query (`/dues?partner=3` → `/?partner=3`); a target's own query is added to it. */
export const REDIRECTS: Record<string, string> = {
  "/partners": "/",
  "/dues": "/",
  "/projects": "/",
  "/comparison": "/",
  "/reports": "/earnings",
  "/electricity": "/earnings",
  "/devices": "/earnings",
  "/mining": "/earnings",
  "/rentals": "/earnings",
  "/monitoring": "/earnings",
  "/calculator": "/market",
  "/integrations": "/settings?tab=links",
  "/users": "/settings?tab=users",
};

/** The address an old one goes to, its own query kept and the target's added. */
export function redirectTarget(to: string, search: string, hash = ""): string {
  const [path, query = ""] = to.split("?");
  const params = new URLSearchParams(search);
  new URLSearchParams(query).forEach((value, key) => params.set(key, value));
  const qs = params.toString();
  return `${path}${qs ? `?${qs}` : ""}${hash}`;
}
