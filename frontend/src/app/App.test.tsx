import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";

describe("App", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.pushState({}, "", "/");
    // No backend in the tests: every request fails, and the pages show their own messages.
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new Error("offline"))),
    );
  });

  it("opens on the landing hero with one action", () => {
    render(<App />);
    expect(
      screen.getByRole("heading", { level: 1, name: /Store IT help that starts in/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Raise a ticket" })).toBeInTheDocument();
  });

  it("goes straight to the store manager's form for the demo store", async () => {
    render(<App />);
    await userEvent.click(screen.getByRole("button", { name: "Raise a ticket" }));
    expect(await screen.findByRole("heading", { name: "How can we help?" })).toBeInTheDocument();
    expect(screen.getByText(/at store SW-0048/)).toBeInTheDocument();
    expect(screen.getByLabelText(/What is the problem\?/)).toBeInTheDocument();
    expect(window.location.pathname).toBe("/store");
    expect(JSON.parse(window.localStorage.getItem("servewell.identity") ?? "{}")).toEqual({
      role: "store_manager",
      storeId: "SW-0048",
    });
  });
});
