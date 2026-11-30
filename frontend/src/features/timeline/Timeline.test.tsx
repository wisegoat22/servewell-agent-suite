import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { StepEvent } from "@/shared/api/types";

import { Timeline } from "./Timeline";

function step(seq: number, name: string, group: string, cost = 0.05): StepEvent {
  return {
    type: "step",
    run_id: "RUN-1",
    seq,
    step: name,
    group,
    status: "done",
    summary: `${name} finished`,
    started_at: null,
    finished_at: null,
    duration_ms: 1500,
    cost_usd: cost,
  };
}

describe("Timeline", () => {
  const steps = [
    step(1, "understand", "Complete the ticket"),
    step(2, "diagnose", "Work out what to do", 0.21),
  ];

  it("groups steps by loop and shows costs for the reviewer", () => {
    render(<Timeline steps={steps} showCosts />);
    expect(screen.getByRole("heading", { name: "Complete the ticket" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Work out what to do" })).toBeInTheDocument();
    expect(screen.getByText(/\$0\.2100/)).toBeInTheDocument();
  });

  it("hides costs for L1", () => {
    render(<Timeline steps={steps} showCosts={false} />);
    expect(screen.queryByText(/\$0\./)).not.toBeInTheDocument();
    expect(screen.getByText("diagnose finished")).toBeInTheDocument();
  });
});
