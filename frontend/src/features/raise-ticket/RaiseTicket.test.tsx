import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RoleProvider } from "@/shared/lib/role";

import { RaiseTicket } from "./RaiseTicket";

const SAMPLE = {
  ticket_id: "INC-00316",
  store_id: "SW-0048",
  subject: "Receipt printer PRN-0048-P1 not responding at counter 1",
  category: "Printers",
  subcategory: "Printer Offline",
  kind: "demo",
  description: "Staff attempted to restart the device but it remains unresponsive.",
  asset_id: "PRN-0048-P1",
  submitted_by: "Store Manager",
  contact_phone: "+91-90000-00000",
};

type Call = { url: string; method: string; body: unknown };

function fakeBackend(calls: Call[]) {
  return vi.fn((url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({ url, method, body: init.body ? JSON.parse(String(init.body)) : null });
    const reply = (body: unknown, status = 200) =>
      Promise.resolve(
        new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }),
      );
    if (url === "/api/v1/samples") return reply({ demo: [SAMPLE] });
    if (url === "/api/v1/stores/SW-0048/assets")
      return reply([
        { asset_id: "PRN-0048-P1", asset_type: "Receipt Printer", make: "Epson", model: "TM-T88VI" },
      ]);
    if (url === "/api/v1/tickets" && method === "POST") return reply({ ticket_id: "INC-9000001" }, 201);
    if (url.endsWith("/runs") && method === "POST") return reply({ run_id: "RUN-000000000001" }, 202);
    return reply({ detail: "not found" }, 404);
  });
}

function renderForm(onStarted = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RoleProvider initial={{ role: "store_manager", storeId: "SW-0048" }}>
        <RaiseTicket onStarted={onStarted} />
      </RoleProvider>
    </QueryClientProvider>,
  );
  return onStarted;
}

async function pickTheSample() {
  await userEvent.click(await screen.findByRole("combobox", { name: /Start from a sample ticket/ }));
  await userEvent.click(await screen.findByRole("option", { name: /Receipt printer PRN-0048-P1/ }));
}

describe("RaiseTicket", () => {
  let calls: Call[];

  beforeEach(() => {
    calls = [];
    vi.stubGlobal("fetch", fakeBackend(calls));
  });

  it("fills the form from a sample and runs nothing until Send", async () => {
    renderForm();
    await pickTheSample();
    expect(screen.getByLabelText(/What is the problem\?/)).toHaveValue(SAMPLE.subject);
    expect(screen.getByLabelText(/Tell us more/)).toHaveValue(SAMPLE.description);
    expect(screen.getByText("Sample ticket INC-00316 is in the form")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "POST")).toEqual([]);
  });

  it("runs the sample ticket itself when it is sent unchanged", async () => {
    const onStarted = renderForm();
    await pickTheSample();
    await userEvent.click(screen.getByRole("button", { name: "Send to support" }));
    const posts = calls.filter((c) => c.method === "POST").map((c) => c.url);
    expect(posts).toEqual(["/api/v1/tickets/INC-00316/runs"]);
    expect(onStarted).toHaveBeenCalledWith("RUN-000000000001");
  });

  it("sends a changed sample as a new ticket", async () => {
    renderForm();
    await pickTheSample();
    await userEvent.type(screen.getByLabelText(/Tell us more/), " It beeps twice.");
    expect(screen.getByText("You changed it, so it goes in as a new ticket.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send to support" }));
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.url)).toEqual(["/api/v1/tickets", "/api/v1/tickets/INC-9000001/runs"]);
    expect(posts[0]?.body).toMatchObject({
      store_id: "SW-0048",
      subject: SAMPLE.subject,
      description: `${SAMPLE.description} It beeps twice.`,
      asset_id: "PRN-0048-P1",
    });
  });
});
