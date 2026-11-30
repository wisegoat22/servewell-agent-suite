import { render, screen as view } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { screen } from "@/test-fixtures";

import { StepScreen } from "./StepScreen";

describe("StepScreen", () => {
  it("shows the step number, Done next, and the runbook source on demand", async () => {
    const onAnswer = vi.fn();
    render(<StepScreen screen={screen()} onAnswer={onAnswer} busy={false} />);
    expect(view.getByText("Step 1 of about 3")).toBeInTheDocument();
    await userEvent.click(view.getByRole("button", { name: "Where do these steps come from?" }));
    expect(view.getByText("runbooks/printer-offline.md")).toBeInTheDocument();
    await userEvent.click(view.getByRole("button", { name: "Done, next" }));
    expect(onAnswer).toHaveBeenCalledWith({ screen_id: "RUN-1-S1", action: "done", entries: [] });
  });

  it("sends the runbook outcome the store manager picked", async () => {
    const onAnswer = vi.fn();
    const withQuestion = screen({
      questions: [
        {
          id: "q1",
          fact: "",
          text: "Did a test pattern print?",
          choices: [
            { id: "printed", label: "Yes, a test pattern printed", asset_id: "" },
            { id: "nothing", label: "Nothing printed", asset_id: "" },
          ],
          source: null,
        },
      ],
      buttons: ["submit", "works_now", "need_person", "cannot_do"],
    });
    render(<StepScreen screen={withQuestion} onAnswer={onAnswer} busy={false} />);
    await userEvent.click(view.getByLabelText("Nothing printed"));
    await userEvent.click(view.getByRole("button", { name: "Next" }));
    expect(onAnswer.mock.calls[0]?.[0].entries).toEqual([
      { question_id: "q1", kind: "choice", choice_id: "nothing" },
    ]);
    await userEvent.click(view.getByRole("button", { name: "I cannot do this" }));
    expect(onAnswer.mock.calls[1]?.[0].action).toBe("cannot_do");
  });
});
