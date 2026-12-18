import "@mantine/core/styles.css";
import "@mantine/notifications/styles.css";
import "./styles.css";

import { DirectionProvider, MantineProvider } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { AuthProvider } from "./auth/AuthProvider";
import i18n, { applyDocumentLanguage, directionOf, type Language } from "./i18n";
import { theme } from "./theme";

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { refetchOnWindowFocus: true, retry: 1 } },
  });
}

export function Providers({ children, queryClient }: { children: ReactNode; queryClient?: QueryClient }) {
  const [client] = useState(() => queryClient ?? makeQueryClient());
  const lang = (i18n.language as Language) ?? "en";
  applyDocumentLanguage(lang);
  return (
    <DirectionProvider initialDirection={directionOf(lang)} detectDirection={false}>
      {/* Dark navy on a first visit; a choice made with the theme switch is kept in this browser and wins. */}
      <MantineProvider theme={theme} defaultColorScheme="dark">
        <Notifications />
        <QueryClientProvider client={client}>
          <AuthProvider>{children}</AuthProvider>
        </QueryClientProvider>
      </MantineProvider>
    </DirectionProvider>
  );
}
