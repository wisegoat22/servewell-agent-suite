import { render, screen as view } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { screen } from "@/test-fixtures";

import { ApprovalCard } from "./ApprovalCard";

describe("ApprovalCard", () => {
  it("shows what, where, why and the policy, marked simulated, and sends the decision", async () => {
    const onAnswer = vi.fn();
    const card = screen({
      kind: "approval",
      title: "Approve a fix?",
      approval: {
        automation: "restart_print_service",
        what_happens: "Restart the Windows print service on the POS terminal and clear its print queue.",
        target_asset_id: "POS-0048-T1",
        printer_asset_id: "PRN-0048-P1",
        why: "The print service is stopped with 3 job(s) queued (simulated).",
        interrupts: "Printing from this terminal stops for about a minute.",
        policy_ref: "POL-AUTO-001",
        policy_sample: true,
        expires_at: "2026-11-21T12:10:00+00:00",
      },
    });
    render(<ApprovalCard screen={card} onAnswer={onAnswer} busy={false} />);
    expect(view.getByText(/POS-0048-T1/)).toBeInTheDocument();
    expect(view.getByText("POL-AUTO-001", { exact: false })).toBeInTheDocument();
    expect(view.getByText("Simulated")).toBeInTheDocument();
    await userEvent.click(view.getByRole("button", { name: "Approve the fix" }));
    expect(onAnswer.mock.calls[0]?.[0].action).toBe("approve");
    await userEvent.click(view.getByRole("button", { name: "No, do not run it" }));
    expect(onAnswer.mock.calls[1]?.[0].action).toBe("decline");
  });
});
