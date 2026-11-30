import { createContext, useContext } from "react";

import type { Role } from "@/shared/api/types";

// The role switcher stands in for real sign-in. The API checks the role and the store on every request.

export interface Identity {
  role: Role;
  storeId: string;
}

export interface RoleContextValue extends Identity {
  setIdentity: (identity: Identity) => void;
}

export const RoleContext = createContext<RoleContextValue | null>(null);

export function useRole(): RoleContextValue {
  const value = useContext(RoleContext);
  if (!value) {
    throw new Error("useRole must be used inside RoleProvider");
  }
  return value;
}

export function roleHeaders(identity: Identity): Record<string, string> {
  const headers: Record<string, string> = { "X-Role": identity.role };
  if (identity.role === "store_manager") {
    headers["X-Store-Id"] = identity.storeId;
  }
  return headers;
}
