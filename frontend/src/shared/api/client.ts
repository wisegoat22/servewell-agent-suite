import { useCallback } from "react";

import { roleHeaders, useRole, type Identity } from "@/shared/lib/role-context";

// A small fetch wrapper. Errors carry a plain message for the screen and never a stack trace or error code.

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const PLAIN: Record<number, string> = {
  403: "You do not have access to this with the current role.",
  404: "We could not find that.",
  409: "This was already handled or is no longer current. The page will refresh.",
  422: "Some of the details are not valid.",
};

export async function apiFetch<T>(identity: Identity, path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", ...roleHeaders(identity), ...(init.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "The service cannot be reached right now. Please try again in a moment.");
  }
  if (!response.ok) {
    let detail = "";
    try {
      const body = (await response.json()) as { detail?: unknown };
      detail = typeof body.detail === "string" ? body.detail : "";
    } catch {
      // A body that is not JSON keeps the plain message below.
    }
    const plain =
      response.status >= 500 ? "Something went wrong on our side. Please try again." : PLAIN[response.status];
    throw new ApiError(
      response.status,
      detail && response.status < 500 ? detail : (plain ?? "The request did not work."),
    );
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function useApi() {
  const { role, storeId } = useRole();
  return useCallback(
    <T>(path: string, init: RequestInit = {}) => apiFetch<T>({ role, storeId }, path, init),
    [role, storeId],
  );
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
