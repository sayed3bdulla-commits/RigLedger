import { Alert, AppShell, Badge, Burger, Button, Menu, NavLink, UnstyledButton, VisuallyHidden } from "@mantine/core";
import { useDisclosure, useMediaQuery } from "@mantine/hooks";
import { notifications } from "@mantine/notifications";
import { IconChevronDown, IconExternalLink, IconKey, IconLogout, IconRefresh } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";

import { ApiError } from "../api/client";
import { intApi, type SyncStatus } from "../api/integrations";
import { opsApi } from "../api/operations";
import { partnersApi } from "../api/partners";
import { saladApi } from "../api/salad";
import { useAuth } from "../auth/AuthProvider";
import { ActionPasswordGate, ChangeActionPassword } from "../components/ActionPasswordGate";
import { ChangePasswordModal } from "../components/ChangePasswordModal";
import { LanguageToggle } from "../components/LanguageToggle";
import { RangePicker } from "../components/ui/RangePicker";
import { LogoMark, Wordmark } from "../components/ui/Wordmark";
import { PartnerCardProvider } from "../components/PartnerCard";
import { ThemeSwitch } from "../components/ThemeSwitch";
import { EditSessionProvider, EditToggle } from "../edits/EditSession";
import type { Language } from "../i18n";
import { errorMessage, formatDateTime, isCancelled, locale } from "../lib/format";
import { useNow } from "../lib/figures";
import { applyPanelSettings } from "../lib/panel";
import { NAV_GROUPS, NAV_ITEMS } from "../navigation";
import { SectionProvider, useSection } from "../section";

export function AppLayout() {
  // The partner card reads the side it opens on, so it sits inside the section.
  // Edits gather above the partner card, so a price changed from a card joins the same list.
  return <SectionProvider><EditSessionProvider><PartnerCardProvider><Shell /></PartnerCardProvider></EditSessionProvider></SectionProvider>;
}

/** "just now", «قبل دقيقتين», «قبل 3 ساعات», «أمس»: how long ago, in the reader's language. */
export function sinceText(iso: string, now: number, lang: Language, justNow: string): string {
  const minutes = Math.floor((now - Date.parse(iso)) / 60_000);
  if (minutes < 1) return justNow;
  const format = new Intl.RelativeTimeFormat(locale(lang), { numeric: "auto" });
  if (minutes < 60) return format.format(-minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return format.format(-hours, "hour");
  return format.format(-Math.floor(hours / 24), "day");
}

type SyncState = "ok" | "failing" | "none";
/** From real sync runs only: "none" until a pass has actually succeeded. */
/** The server or the network failed (not a refusal or a missing route): worth saying on screen. */
function unreachable(err: unknown): boolean {
  return !!err && !(err instanceof ApiError && err.status >= 400 && err.status < 500);
}

function syncState(s: SyncStatus | undefined): SyncState {
  if (s?.failing) return "failing";
  return s?.last_success_at ? "ok" : "none";
}

/** Salad's own site, where the owner reads their earnings (the panel never signs in there). */
export const SALAD_URL = "https://salad.com";

function Brand() {
  return (
    <div className="app-brand">
      <LogoMark />
      <span className="app-brand-name"><Wordmark /></span>
    </div>
  );
}

function Shell() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { me, can, logout } = useAuth();
  const qc = useQueryClient();
  const sync = useQuery({ queryKey: ["int", "status"], queryFn: intApi.status, refetchInterval: 300_000, retry: false });
  // The install's time zone and local currency, for every date and currency name on every page
  // (the same query as the settings tab, so a change made there shows at once).
  const panel = useQuery({ queryKey: ["settings", "current"], queryFn: opsApi.settings, staleTime: 300_000, retry: false });
  useEffect(() => { if (panel.data) applyPanelSettings(panel.data); }, [panel.data]);
  const [opened, { toggle, close }] = useDisclosure();
  // On a computer the menu runs the full height beside the header; on a phone it slides in under it.
  const wide = useMediaQuery("(min-width: 48em)", true, { getInitialValueInEffect: false });
  const [pwOpen, setPwOpen] = useState(false);
  const [actionOpen, setActionOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const { section, setSection } = useSection();
  const now = useNow(30_000);
  // The overview's badge: how many (partner, month) lines of ended months are still open.
  const dues = useQuery({ queryKey: ["dues", "count", section], queryFn: () => partnersApi.duesCount(section), refetchInterval: 600_000, retry: false, enabled: can("view") });
  const openDues = dues.data?.open_count ?? 0;
  const items = NAV_ITEMS.filter((item) => !item.hidden && can(item.permission) && (!item.only || item.only === section));
  useEffect(() => {
    // A page that belongs to the other side has nothing to show here.
    const here = NAV_ITEMS.find((item) => item.path !== "/" && location.pathname.startsWith(item.path));
    if (here?.only && here.only !== section) navigate("/", { replace: true });
  }, [section, location.pathname, navigate]);
  // «Open Salad» only once a machine is on Salad (the same list the settings card reads); Salad rents
  // graphics cards only, so the ASIC side never asks.
  const salad = useQuery({ queryKey: ["salad", "overview"], queryFn: saladApi.overview, refetchInterval: 300_000, retry: false, enabled: can("view") && section === "gpu" });
  const onSalad = section === "gpu" && (salad.data?.machines ?? []).some((m) => m.until === null);
  // «تحديث البيانات»: one sync pass now, then every figure on screen is fetched again. It asks for no
  // action password (the owner, 2026-12-18): signing in and the permission are enough.
  const refresh = useMutation({
    mutationFn: intApi.runSync,
    onSuccess: () => {
      void qc.invalidateQueries();
      notifications.show({ message: t("header.refresh_done") });
    },
    onError: (e) => { if (!isCancelled(e)) notifications.show({ color: "bad", message: errorMessage(t, e) }); },
  });

  const onLogout = async () => {
    await logout();
    navigate("/login", { replace: true });
  };

  // A status that can't be read says so (red), rather than the pill quietly saying nothing ran.
  const unread = unreachable(sync.error) && !sync.data;
  const state: SyncState = unread ? "failing" : syncState(sync.data);
  const lastAt = sync.data?.last_success_at ?? null;
  const since = lastAt ? sinceText(lastAt, now, lang, t("header.just_now")) : null;
  const syncText = unread ? t("header.sync_unread") : state === "failing"
    ? t("header.sync_failing", { count: sync.data?.failing ?? 0 })
    : since ? t("header.sync_ok", { when: since }) : t("header.sync_none");
  const exact = lastAt ? formatDateTime(lastAt, lang) : undefined;
  // Said aloud only when the state itself changes (not on every "N minutes ago" tick).
  const announce = state === "failing" ? syncText : state === "ok" ? t("header.data_ok") : "";
  const refreshButton = (compact: boolean) => (
    <Button size={compact ? "compact-sm" : "xs"} variant={compact ? "light" : "filled"} loading={refresh.isPending}
      leftSection={<IconRefresh size={compact ? 13 : 15} stroke={2} aria-hidden />} onClick={() => refresh.mutate()}>
      {t("header.refresh")}
    </Button>
  );
  const saladButton = (compact: boolean) => onSalad ? (
    <Button component="a" href={SALAD_URL} target="_blank" rel="noopener noreferrer" size={compact ? "compact-sm" : "xs"}
      variant="default" className="app-salad" leftSection={<span className="app-salad-dot" aria-hidden />}
      rightSection={<IconExternalLink size={compact ? 12 : 14} stroke={1.8} aria-hidden />}
      aria-label={t("header.open_salad_label")}>
      {t("header.open_salad")}
    </Button>
  ) : null;
  const role = me ? (me.user.is_owner ? t("users.owner") : t(`roles.${me.user.role}`)) : "";

  return (
    <AppShell
      layout={wide ? "alt" : "default"}
      header={{ height: { base: 92, sm: 64 } }}
      navbar={{ width: 248, breakpoint: "sm", collapsed: { mobile: !opened } }}
      padding="lg"
    >
      <AppShell.Header px="md">
        <div className="app-header">
          <div className="app-header-brand">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label={t("header.toggle_nav")} />
            <Brand />
          </div>
          {/* One side or the other: a radio group (arrow keys move, reading direction kept). */}
          <RangePicker className="section-switch" label={t("section.label")} value={section} onChange={setSection}
            options={(["gpu", "asic"] as const).map((s) => ({ value: s, label: t(`section.${s}`) }))} />
          <VisuallyHidden role="status">{announce}</VisuallyHidden>
          {/* The data: how fresh it is, Salad's own site, a pass now. On a phone it moves to the menu's foot. */}
          {wide && (
            <div className="app-header-status" role="group" aria-label={t("header.data")}>
              <span className="sync-pill" title={exact ? `${syncText} · ${exact}` : syncText}>
                <span className="sync-dot" data-state={state} aria-hidden />
                <span>{syncText}</span>
              </span>
              {saladButton(false)}
              {can("admin") && refreshButton(false)}
            </div>
          )}
          {/* The viewer's own choices, apart from the data by a hairline. */}
          <div className="app-header-actions">
            <ThemeSwitch />
            <LanguageToggle />
            {(can("edit_operations") || can("manage_partners")) && <EditToggle />}
            <Menu position="bottom-end" withinPortal>
              <Menu.Target>
                <UnstyledButton aria-label={t("header.account_menu", { name: me?.user.display_name ?? "" })} className="app-user">
                  <span className="app-user-avatar" aria-hidden>{me?.user.display_name.trim().charAt(0).toUpperCase()}</span>
                  <span className="app-user-name">{me?.user.display_name}</span>
                  <IconChevronDown size={14} aria-hidden />
                </UnstyledButton>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>{role}</Menu.Label>
                <Menu.Item leftSection={<IconKey size={16} />} onClick={() => setPwOpen(true)}>
                  {t("account.change_password")}
                </Menu.Item>
                {me?.user.is_owner && (
                  <Menu.Item leftSection={<IconKey size={16} />} onClick={() => setActionOpen(true)}>
                    {t("action_password.change")}
                  </Menu.Item>
                )}
                <Menu.Item leftSection={<IconLogout size={16} />} onClick={onLogout}>
                  {t("header.logout")}
                </Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </div>
        </div>
      </AppShell.Header>

      <AppShell.Navbar p="sm" aria-label={t("nav.label")}>
        {wide && <div className="nav-brand"><Brand /></div>}
        <div className="nav-groups">
          {NAV_GROUPS.map((group) => {
            const inGroup = items.filter((item) => item.group === group);
            if (!inGroup.length) return null;
            return (
              <div key={group} role="group" aria-labelledby={`nav-group-${group}`} className="nav-group">
                <div id={`nav-group-${group}`} className="nav-group-label">{t(`nav_group.${group}`)}</div>
                {inGroup.map((item) => {
                  const active =
                    item.path === "/" ? location.pathname === "/" : location.pathname.startsWith(item.path);
                  return (
                    <NavLink
                      key={item.key}
                      component={Link}
                      to={item.path}
                      label={t(`nav.${item.key}`)}
                      leftSection={<item.icon size={18} stroke={1.6} />}
                      rightSection={item.key === "overview" && openDues > 0
                        ? <Badge size="sm" circle color="warn" aria-label={t("duesPage.badge", { count: openDues })} data-testid="dues-badge">{openDues}</Badge>
                        : undefined}
                      active={active}
                      onClick={close}
                      aria-current={active ? "page" : undefined}
                    />
                  );
                })}
              </div>
            );
          })}
        </div>
        {/* Who is signed in and how fresh the figures are; on a phone the header has no room for the sync. */}
        <div className="nav-foot">
          <span className="nav-foot-avatar" aria-hidden>{me?.user.display_name.trim().charAt(0).toUpperCase()}</span>
          <span className="nav-foot-name">{me?.user.display_name}</span>
          <span className="nav-foot-role">{role}</span>
          {(!wide || since) && (
            <div className="nav-foot-sync" title={exact}>
              <span className="sync-dot" data-state={state} aria-hidden />
              <span>{!wide ? syncText : t("header.last_sync", { when: since })}</span>
              {!wide && saladButton(true)}
              {!wide && can("admin") && refreshButton(true)}
            </div>
          )}
        </div>
      </AppShell.Navbar>

      <AppShell.Main>
        {/* Without them every date falls back to UTC and every amount to dollars: said, not hidden. */}
        {unreachable(panel.error) && !panel.data && <Alert color="bad" variant="light" mb="md" role="alert">{t("header.settings_unread")}</Alert>}
        <Outlet />
      </AppShell.Main>
      <ChangePasswordModal opened={pwOpen} onClose={() => setPwOpen(false)} />
      <ChangeActionPassword opened={actionOpen} onClose={() => setActionOpen(false)} />
      <ActionPasswordGate />
    </AppShell>
  );
}
