import { LinkProvider } from "@astryxdesign/core/Link";
import { Theme } from "@astryxdesign/core/theme";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router";

import { defaultThemeSlug, themes } from "@/astryx-themes";
import { L1Page } from "@/pages/L1Page";
import { L2Page } from "@/pages/L2Page";
import { LandingPage } from "@/pages/LandingPage";
import { ReviewPage } from "@/pages/ReviewPage";
import { StorePage } from "@/pages/StorePage";
import { RoleProvider } from "@/shared/lib/role";
import { RouterLink } from "@/shared/ui/RouterLink";

import { Layout } from "./Layout";

export function App() {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }),
  );
  // Light only: the app never follows the system's dark mode.
  return (
    <Theme theme={themes[defaultThemeSlug]} mode="light">
      <QueryClientProvider client={client}>
        <RoleProvider>
          <BrowserRouter>
            <LinkProvider component={RouterLink}>
              <Routes>
                <Route path="/" element={<LandingPage />} />
                <Route element={<Layout />}>
                  <Route path="/store" element={<StorePage />} />
                  <Route path="/l1" element={<L1Page />} />
                  <Route path="/l2" element={<L2Page />} />
                  <Route path="/review" element={<ReviewPage />} />
                </Route>
                <Route path="*" element={<LandingPage />} />
              </Routes>
            </LinkProvider>
          </BrowserRouter>
        </RoleProvider>
      </QueryClientProvider>
    </Theme>
  );
}
