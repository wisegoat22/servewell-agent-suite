import { AppShell } from "@astryxdesign/core/AppShell";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Layout as AstryxLayout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TopNav, TopNavHeading } from "@astryxdesign/core/TopNav";
import { useQuery } from "@tanstack/react-query";
import { LifeBuoy, MapPin, UserRound } from "lucide-react";
import { Outlet, useNavigate } from "react-router";

import { useApi } from "@/shared/api/client";
import type { Role, StoreSummary } from "@/shared/api/types";
import { useRole } from "@/shared/lib/role-context";
import { DEFAULT_STORE, ROLES, rolePath } from "@/shared/lib/roles";
import { ErrorBoundary } from "@/shared/ui/ui";

// The frame of every working page: the product name, the role dropdown and, for a store manager, the store.
// On a phone the name shrinks to its logo and the store shows only its id, so both dropdowns fit.

const NARROW = "(max-width: 640px)";

export function Layout() {
  return (
    <AppShell variant="wash" topNav={<TopNav heading={<Brand />} endContent={<Identity />} />}>
      <AstryxLayout
        contentWidth={1200}
        content={
          <LayoutContent role="main" label="Page" padding={5}>
            <ErrorBoundary>
              <Outlet />
            </ErrorBoundary>
          </LayoutContent>
        }
        footer={
          <LayoutFooter padding={3}>
            <Text type="supporting" color="secondary" justify="center" display="block">
              The role switcher stands in for real sign-in. Simulated readings are marked.
            </Text>
          </LayoutFooter>
        }
      />
    </AppShell>
  );
}

function Brand() {
  const narrow = useMediaQuery(NARROW);
  return narrow ? (
    <TopNavHeading
      headingHref="/"
      logo={<Icon icon={LifeBuoy} color="accent" size="md" label="ServeWell Support Assistant" />}
    />
  ) : (
    <TopNavHeading
      heading="ServeWell Support Assistant"
      headingHref="/"
      logo={<Icon icon={LifeBuoy} color="accent" size="md" />}
    />
  );
}

function Identity() {
  const api = useApi();
  const navigate = useNavigate();
  const { role, storeId, setIdentity } = useRole();
  const narrow = useMediaQuery(NARROW);
  const stores = useQuery({
    queryKey: ["stores"],
    queryFn: () => api<StoreSummary[]>("/api/v1/stores"),
    enabled: role === "store_manager",
    staleTime: 5 * 60 * 1000,
  });
  const storeOptions = (
    stores.data ?? [{ store_id: storeId || DEFAULT_STORE, name: "", city: "", store_type: "" }]
  ).map((s) => ({
    value: s.store_id,
    label: s.name ? `${s.store_id} · ${s.name}` : s.store_id,
    description: s.city || undefined,
  }));

  return (
    <HStack gap={2} align="center" wrap="wrap">
      {role === "store_manager" ? (
        <Selector
          label="Store"
          isLabelHidden
          variant="secondary"
          size="sm"
          hasSearch
          searchPlaceholder="Search stores"
          startIcon={narrow ? undefined : MapPin}
          renderValue={narrow ? (option) => option.value : undefined}
          options={storeOptions}
          value={storeId || DEFAULT_STORE}
          onChange={(value) => {
            if (value) setIdentity({ role, storeId: value });
          }}
        />
      ) : null}
      <Selector
        label="Role"
        isLabelHidden
        variant="secondary"
        size="sm"
        startIcon={narrow ? undefined : UserRound}
        options={ROLES.map((r) => ({ value: r.role, label: r.name, description: r.description }))}
        value={role}
        onChange={(value) => {
          if (!value) return;
          const next = value as Role;
          setIdentity({ role: next, storeId: storeId || DEFAULT_STORE });
          void navigate(rolePath(next));
        }}
      />
    </HStack>
  );
}
