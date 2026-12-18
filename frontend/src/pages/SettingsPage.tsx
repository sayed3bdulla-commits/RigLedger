import { Tabs } from "@mantine/core";
import type { ComponentType } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";

import type { Permission } from "../api/types";
import { useAuth } from "../auth/AuthProvider";
import { PageHeader } from "../components/ui/PageHeader";
import { ElectricityTab } from "./settings/ElectricityTab";
import { FeesTab } from "./settings/FeesTab";
import { GeneralTab } from "./settings/GeneralTab";
import { LinksTab } from "./settings/LinksTab";
import { QuickSettings } from "./settings/QuickSettings";
import { UsersTab } from "./settings/UsersTab";

export type SettingsTab = "links" | "electricity" | "fees" | "users" | "general";

/** The tabs in their order, each with the permission that shows it (the server checks again).
 *  Editing inside a tab needs more: electricity edits need edit_operations, fees manage_partners. */
export const SETTINGS_TABS: { key: SettingsTab; permission: Permission; Body: ComponentType }[] = [
  { key: "links", permission: "view", Body: LinksTab },
  { key: "electricity", permission: "view", Body: ElectricityTab },
  { key: "fees", permission: "view", Body: FeesTab },
  { key: "users", permission: "admin", Body: UsersTab },
  { key: "general", permission: "admin", Body: GeneralTab },
];

/** «الإعدادات»: one page, one tab per kind of setting; the tab is in the address (`?tab=users`),
 *  so old links (/users, /integrations) and a reload open the same tab. */
export function SettingsPage() {
  const { t } = useTranslation();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const allowed = SETTINGS_TABS.filter((tab) => can(tab.permission));
  const asked = params.get("tab");
  const known = SETTINGS_TABS.find((tab) => tab.key === asked);
  // A tab named in the address that this account may not open says so instead of showing another one.
  const forbidden = known !== undefined && !allowed.includes(known);
  const current = (known && !forbidden ? known : allowed[0])?.key ?? null;
  const open = (key: string | null) => {
    if (!key) return;
    const next = new URLSearchParams(params);
    next.set("tab", key);
    setParams(next, { replace: true });
  };

  return (
    <div className="settings">
      <PageHeader eyebrow={t("settings.eyebrow")} title={t("settings.title")} subtitle={t("settings.subtitle")} />
      <QuickSettings />
      <Tabs value={forbidden ? null : current} onChange={open} keepMounted={false} className="settings-tabs">
        <Tabs.List aria-label={t("settings.title")}>
          {allowed.map((tab) => <Tabs.Tab key={tab.key} value={tab.key}>{t(`settings.tabs.${tab.key}`)}</Tabs.Tab>)}
        </Tabs.List>
        {forbidden ? (
          <p role="alert" className="settings-forbidden">{t("errors.forbidden")}</p>
        ) : allowed.map((tab) => (
          <Tabs.Panel key={tab.key} value={tab.key}><tab.Body /></Tabs.Panel>
        ))}
      </Tabs>
    </div>
  );
}
