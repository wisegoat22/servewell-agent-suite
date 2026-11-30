import type { Role } from "@/shared/api/types";

// The four roles of the role switcher, the page each one opens and the store the demo starts with.

export const DEFAULT_STORE = "SW-0048";

export const ROLES: { role: Role; name: string; path: string; description: string }[] = [
  {
    role: "store_manager",
    name: "Store manager",
    path: "/store",
    description: "Raise a ticket and follow the steps",
  },
  { role: "l1", name: "L1 support", path: "/l1", description: "Every ticket, closures and escalations" },
  { role: "l2", name: "L2 engineer", path: "/l2", description: "Escalated tickets and reports back" },
  { role: "reviewer", name: "Reviewer", path: "/review", description: "Tests, timelines, scores and stats" },
];

export function roleName(role: Role): string {
  return ROLES.find((r) => r.role === role)?.name ?? role;
}

export function rolePath(role: Role): string {
  return ROLES.find((r) => r.role === role)?.path ?? "/";
}
