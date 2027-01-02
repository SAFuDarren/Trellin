import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./styles/workbench.css";
import "./styles/foundation.css";
import { i18nReady, isI18nReadySync } from "./i18n";
import { App } from "./App";
import { readSession } from "./api/client";
import { startAppearance } from "./appearance";
import { startShortcuts } from "./shortcuts";

startAppearance();
startShortcuts();
const session = readSession();
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } });
const root = document.getElementById("root");

function mount() {
  if (!root) return;
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <App session={session} />
      </QueryClientProvider>
    </StrictMode>,
  );
}

if (isI18nReadySync()) {
  mount();
} else {
  await i18nReady();
  mount();
}
