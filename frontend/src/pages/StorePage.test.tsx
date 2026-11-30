import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LatestMessage } from "./StorePage";

const ASSISTANT_LINE = /This comes from the AI assistant of L1 support/;

describe("LatestMessage", () => {
  it("shows only the newest message, with the assistant line", () => {
    render(
      <LatestMessage
        messages={[
          { author: "assistant", text: "Thanks, we understand the printer stopped printing." },
          { author: "assistant", text: "The print service was restarted with your approval (simulated)." },
          { author: "assistant", text: "The test print came out, so the printer is working again." },
        ]}
      />,
    );
    expect(screen.getByRole("heading", { name: "From the assistant" })).toBeInTheDocument();
    expect(screen.getByText(/The test print came out/)).toBeInTheDocument();
    expect(screen.queryByText(/we understand the printer stopped/)).not.toBeInTheDocument();
    expect(screen.queryByText(/print service was restarted/)).not.toBeInTheDocument();
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument();
  });

  it("names L1 support when a person wrote the newest message, without the assistant line", () => {
    render(
      <LatestMessage
        messages={[
          { author: "assistant", text: "An L1 support person has your ticket now." },
          { author: "l1", text: "I have ordered a new printer. It arrives tomorrow." },
        ]}
      />,
    );
    expect(screen.getByRole("heading", { name: "From L1 support" })).toBeInTheDocument();
    expect(screen.getByText(/ordered a new printer/)).toBeInTheDocument();
    expect(screen.queryByText(ASSISTANT_LINE)).not.toBeInTheDocument();
  });

  it("shows nothing before the first message", () => {
    const { container } = render(<LatestMessage messages={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
