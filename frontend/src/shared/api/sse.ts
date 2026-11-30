import { useEffect, useRef } from "react";

import { roleHeaders, useRole } from "@/shared/lib/role-context";

// Server-sent events through fetch, because EventSource cannot send the role headers. A dropped stream
// reconnects after a short wait, and the caller reloads the run from the API when an event arrives.

export function useRunEvents(runId: string | null, onEvent: (event: Record<string, unknown>) => void) {
  const { role, storeId } = useRole();
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    if (!runId) {
      return undefined;
    }
    const controller = new AbortController();
    let stopped = false;

    async function listen() {
      while (!stopped) {
        try {
          const response = await fetch(`/api/v1/runs/${runId}/events`, {
            headers: roleHeaders({ role, storeId }),
            signal: controller.signal,
          });
          if (!response.body) {
            throw new Error("no stream");
          }
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = "";
          for (;;) {
            const { done, value } = await reader.read();
            if (done) {
              break;
            }
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split("\n\n");
            buffer = parts.pop() ?? "";
            for (const part of parts) {
              const line = part.split("\n").find((l) => l.startsWith("data: "));
              if (line) {
                try {
                  handler.current(JSON.parse(line.slice(6)) as Record<string, unknown>);
                } catch {
                  // A malformed event is skipped; the next reload shows the truth.
                }
              }
            }
          }
        } catch {
          if (stopped) {
            return;
          }
        }
        await new Promise((resolve) => setTimeout(resolve, 3000));
      }
    }
    void listen();
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [runId, role, storeId]);
}
