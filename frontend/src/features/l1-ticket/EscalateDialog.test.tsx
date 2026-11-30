import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { HandoffView } from "@/shared/api/types";
import { RoleProvider } from "@/shared/lib/role";

import { EscalateDialog } from "./EscalateDialog";

const HANDOFF: HandoffView = {
  asset_id: "PRN-0048-P1",
  error_text: "A steady red light",
  steps_tried: ["Restarted the printer: still not printing"],
  store_impact: "One device is down, with a way around it",
  summary: "The receipt printer shows a steady red light.",
  recommendation: "Check the printer's error code first.",
  complete: true,
  missing_fields: [],
  check_state: "passed",
};

type Call = { url: string; body: Record<string, unknown> };

describe("EscalateDialog", () => {
  let calls: Call[];

  beforeEach(() => {
    calls = [];
    // jsdom has no modal dialog support; open the native dialog element by hand.
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
      this.open = true;
    };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
      this.open = false;
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init: RequestInit = {}) => {
        calls.push({ url, body: JSON.parse(String(init.body ?? "{}")) as Record<string, unknown> });
        return Promise.resolve(new Response(JSON.stringify({ accepted: true }), { status: 200 }));
      }),
    );
  });

  function renderDialog(onSent = vi.fn()) {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RoleProvider initial={{ role: "l1", storeId: "SW-0048" }}>
          <EscalateDialog
            ticketId="INC-9000001"
            waitId="RUN-1-L2"
            handoff={HANDOFF}
            isOpen
            onOpenChange={vi.fn()}
            onSent={onSent}
          />
        </RoleProvider>
      </QueryClientProvider>,
    );
    return onSent;
  }

  it("opens with the recommended handoff and sends the edited one to L2", async () => {
    const onSent = renderDialog();
    expect(screen.getByLabelText(/Asset id/)).toHaveValue("PRN-0048-P1");
    expect(screen.getByLabelText(/Summary for L2/)).toHaveValue(HANDOFF.summary);
    const summary = screen.getByLabelText(/Summary for L2/);
    await userEvent.clear(summary);
    await userEvent.type(summary, "Red light after a restart; the cover is closed.");
    await userEvent.type(screen.getByLabelText(/Note to L2/), "Store manager on site until 6 pm");
    await userEvent.click(screen.getByRole("button", { name: "Send to L2" }));

    expect(calls.map((c) => c.url)).toEqual([
      "/api/v1/l1/tickets/INC-9000001/handoff",
      "/api/v1/l1/tickets/INC-9000001/escalate",
    ]);
    expect(calls[0]?.body).toMatchObject({
      asset_id: "PRN-0048-P1",
      summary: "Red light after a restart; the cover is closed.",
      steps_tried: ["Restarted the printer: still not printing"],
    });
    expect(calls[1]?.body).toEqual({ wait_id: "RUN-1-L2", note: "Store manager on site until 6 pm" });
    expect(onSent).toHaveBeenCalled();
  });

  it("needs the four fields of the escalation procedure before it sends", async () => {
    renderDialog();
    await userEvent.clear(screen.getByLabelText(/Exact error code or message/));
    const send = screen.getByRole("button", { name: "Send to L2" });
    expect(send).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(send);
    expect(calls).toEqual([]);
    expect(screen.getByText(/Fill in Exact error code or message/)).toBeInTheDocument();
  });
});
