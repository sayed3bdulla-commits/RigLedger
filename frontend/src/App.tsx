import { Center, Loader } from "@mantine/core";
import { lazy, Suspense, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import type { Permission } from "./api/types";
import { useAuth } from "./auth/AuthProvider";
import { AppLayout } from "./layout/AppLayout";
import { NAV_ITEMS, REDIRECTS, redirectTarget } from "./navigation";
import { LoginPage } from "./pages/LoginPage";
import { useSection, type Section } from "./section";
// The pages' own styles load here, not with the pages: they are small, and stay ahead of Mantine's and
// styles.css (loaded by Providers) whatever page opens first.
import "./pages/demand/demand.css";
import "./pages/earnings/earnings.css";
import "./pages/overview/overview.css";

// Each page is its own file, fetched when it is first opened.
const OverviewPage = lazy(() => import("./pages/overview/OverviewPage").then((m) => ({ default: m.OverviewPage })));
const EarningsPage = lazy(() => import("./pages/earnings/EarningsPage").then((m) => ({ default: m.EarningsPage })));
const DemandPage = lazy(() => import("./pages/demand/DemandPage").then((m) => ({ default: m.DemandPage })));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));
const MarketCardPage = lazy(() => import("./pages/market/MarketCardPage").then((m) => ({ default: m.MarketCardPage })));

function RequireAuth({ children }: { children: ReactNode }) {
  const { me, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return (
      <Center mih="100dvh">
        <Loader size="sm" />
      </Center>
    );
  }
  // The query comes along too: a settings tab (`/settings?tab=users`) opens again after signing in.
  if (!me) return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />;
  return <>{children}</>;
}

function RequirePermission({ permission, children }: { permission: Permission; children: ReactNode }) {
  const { can } = useAuth();
  const { t } = useTranslation();
  if (!can(permission)) return <p role="alert">{t("errors.forbidden")}</p>;
  return <Suspense fallback={<Center mih="40dvh"><Loader size="sm" /></Center>}>{children}</Suspense>;
}

/** A page of one side only (the market: graphics cards): on the other side it is never drawn, and
 *  the address goes home, so nothing of it is asked for there. */
function OnlyOn({ side, children }: { side?: Section; children: ReactNode }) {
  const { section } = useSection();
  if (side && side !== section) return <Navigate to="/" replace />;
  return <>{children}</>;
}

/** An old address: on to the page that holds its content now, its query kept. */
function Redirect({ to }: { to: string }) {
  const { search, hash } = useLocation();
  return <Navigate to={redirectTarget(to, search, hash)} replace />;
}

const PAGES: Record<string, ReactNode> = {
  overview: <OverviewPage />,
  earnings: <EarningsPage />,
  market: <DemandPage />,
  settings: <SettingsPage />,
};

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        }
      >
        {NAV_ITEMS.map((item) => (
          <Route
            key={item.key}
            path={item.path === "/" ? undefined : item.path}
            index={item.path === "/"}
            element={<OnlyOn side={item.only}><RequirePermission permission={item.permission}>{PAGES[item.key]}</RequirePermission></OnlyOn>}
          />
        ))}
        {Object.entries(REDIRECTS).map(([from, to]) => <Route key={from} path={from.slice(1)} element={<Redirect to={to} />} />)}
        {/* One card's rental prices in detail, opened from the market page. */}
        <Route path="market/:key" element={<OnlyOn side="gpu"><RequirePermission permission="view"><MarketCardPage /></RequirePermission></OnlyOn>} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
