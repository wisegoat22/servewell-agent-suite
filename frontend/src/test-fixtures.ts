import type { Screen } from "@/shared/api/types";

export function screen(overrides: Partial<Screen> = {}): Screen {
  return {
    screen_id: "RUN-1-S1",
    run_id: "RUN-1",
    ticket_id: "INC-00316",
    audience: "store",
    kind: "steps",
    step_number: 1,
    steps_total_estimate: 3,
    actor: "store_staff",
    title: "Print a self-test page",
    lines: [
      {
        text: "Press and hold the FEED button for 3 to 5 seconds.",
        sources: [
          {
            doc_id: "runbooks/printer-offline.md",
            heading_path: "Immediate Steps (First 2 Minutes)",
            quote: "Press and hold the FEED button",
          },
        ],
        already_tried: false,
      },
    ],
    questions: [],
    buttons: ["done", "works_now", "need_person", "cannot_do"],
    expires_at: null,
    assistant_line:
      "This comes from the AI assistant of L1 support. You can ask for an L1 person at any time.",
    approval: null,
    extra: {},
    ...overrides,
  };
}
