import { useMemo, useState, type ReactNode } from "react";

import { RoleContext, type Identity, type RoleContextValue } from "./role-context";
import { DEFAULT_STORE } from "./roles";

const STORAGE_KEY = "servewell.identity";
const DEFAULT_IDENTITY: Identity = { role: "store_manager", storeId: DEFAULT_STORE };

function readStored(): Identity {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Identity>;
      if (parsed.role) {
        return { role: parsed.role, storeId: parsed.storeId || DEFAULT_IDENTITY.storeId };
      }
    }
  } catch {
    // Private windows can refuse storage; the default identity is fine then.
  }
  return DEFAULT_IDENTITY;
}

export function RoleProvider({ children, initial }: { children: ReactNode; initial?: Identity }) {
  const [identity, setIdentityState] = useState<Identity>(() => initial ?? readStored());
  const value = useMemo<RoleContextValue>(
    () => ({
      ...identity,
      setIdentity: (next) => {
        setIdentityState(next);
        try {
          window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
        } catch {
          // Storage is a convenience only.
        }
      },
    }),
    [identity],
  );
  return <RoleContext.Provider value={value}>{children}</RoleContext.Provider>;
}
