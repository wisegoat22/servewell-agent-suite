import { render, screen as view } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { screen } from "@/test-fixtures";

import { QuestionScreen } from "./QuestionScreen";

const questionScreen = screen({
  kind: "question",
  title: "A few quick questions about your problem",
  lines: [],
  questions: [
    {
      id: "q1",
      fact: "device",
      text: "Which receipt printer is not working?",
      choices: [
        { id: "p1", label: "Star printer PRN-0111-P1", asset_id: "PRN-0111-P1" },
        { id: "p2", label: "Epson printer PRN-0111-P2", asset_id: "PRN-0111-P2" },
      ],
      source: null,
    },
  ],
});

describe("QuestionScreen", () => {
  it("adds something else and not sure, and sends the chosen asset", async () => {
    const onAnswer = vi.fn();
    render(<QuestionScreen screen={questionScreen} onAnswer={onAnswer} busy={false} />);
    expect(view.getByLabelText("Something else")).toBeInTheDocument();
    expect(view.getByLabelText("I am not sure")).toBeInTheDocument();
    const send = view.getByRole("button", { name: "Send my answers" });
    expect(send).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(send);
    expect(onAnswer).not.toHaveBeenCalled();
    await userEvent.click(view.getByLabelText("Epson printer PRN-0111-P2"));
    await userEvent.click(send);
    expect(onAnswer).toHaveBeenCalledWith({
      screen_id: "RUN-1-S1",
      action: "submit",
      entries: [{ question_id: "q1", kind: "choice", choice_id: "p2" }],
    });
  });

  it("needs a short text for something else", async () => {
    const onAnswer = vi.fn();
    render(<QuestionScreen screen={questionScreen} onAnswer={onAnswer} busy={false} />);
    await userEvent.click(view.getByLabelText("Something else"));
    expect(view.getByRole("button", { name: "Send my answers" })).toHaveAttribute("aria-disabled", "true");
    await userEvent.type(view.getByLabelText(/Your answer to/), "The kitchen printer");
    await userEvent.click(view.getByRole("button", { name: "Send my answers" }));
    expect(onAnswer.mock.calls[0]?.[0].entries).toEqual([
      { question_id: "q1", kind: "other", text: "The kitchen printer" },
    ]);
  });

  it("offers a person at any time", async () => {
    const onAnswer = vi.fn();
    render(<QuestionScreen screen={questionScreen} onAnswer={onAnswer} busy={false} />);
    await userEvent.click(view.getByRole("button", { name: "I need a person" }));
    expect(onAnswer.mock.calls[0]?.[0].action).toBe("need_person");
    expect(view.getByText(/AI assistant of L1 support/)).toBeInTheDocument();
  });

  it("shows an open question with its own free-text label and hint", async () => {
    const onAnswer = vi.fn();
    const open = screen({
      kind: "question",
      title: "A few quick questions about your problem",
      lines: [],
      questions: [
        {
          id: "q1",
          fact: "steps_tried",
          text: "What have you tried already?",
          choices: [{ id: "nothing", label: "Nothing yet", asset_id: "" }],
          source: null,
          other_label: "We tried something",
          other_hint: "Tell us what you tried and what happened",
        },
      ],
    });
    render(<QuestionScreen screen={open} onAnswer={onAnswer} busy={false} />);
    expect(view.queryByLabelText("Something else")).not.toBeInTheDocument();
    await userEvent.click(view.getByLabelText("We tried something"));
    const box = view.getByLabelText(/Your answer to/);
    expect(box).toHaveAttribute("placeholder", "Tell us what you tried and what happened");
    await userEvent.type(box, "Turned it off and on, still nothing");
    await userEvent.click(view.getByRole("button", { name: "Send my answers" }));
    expect(onAnswer.mock.calls[0]?.[0].entries).toEqual([
      { question_id: "q1", kind: "other", text: "Turned it off and on, still nothing" },
    ]);
  });
});
