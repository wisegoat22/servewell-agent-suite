import { Selector } from "@astryxdesign/core/Selector";
import { VStack } from "@astryxdesign/core/VStack";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Timeline } from "@/features/timeline/Timeline";
import { useApi } from "@/shared/api/client";
import type { RunListItem, StepEvent } from "@/shared/api/types";
import { statusTone, words } from "@/shared/lib/format";
import { Empty, Panel, Tag } from "@/shared/ui/ui";

function runLabel(run: RunListItem): string {
  const cost = run.cost_usd != null ? ` · $${run.cost_usd.toFixed(3)}` : "";
  return `${run.started_at.slice(0, 16).replace("T", " ")} · ${run.ticket_id} · ${run.mode} · ${words(run.status)}${cost}`;
}

export function RunTimeline() {
  const api = useApi();
  const [runId, setRunId] = useState<string>("");
  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: () => api<RunListItem[]>("/api/v1/runs?limit=100"),
    refetchInterval: 8000,
  });
  const steps = useQuery({
    queryKey: ["steps", runId],
    enabled: Boolean(runId),
    queryFn: () => api<StepEvent[]>(`/api/v1/runs/${runId}/steps`),
    refetchInterval: 5000,
  });
  const status = runs.data?.find((r) => r.run_id === runId)?.status ?? "";
  return (
    <VStack gap={4}>
      <Panel title="Runs">
        <Selector
          label="Pick a run"
          placeholder="Choose…"
          width="100%"
          hasClear
          hasSearch
          searchPlaceholder="Search runs"
          options={(runs.data ?? []).map((run) => ({ value: run.run_id, label: runLabel(run) }))}
          value={runId || null}
          onChange={(value) => setRunId(value ?? "")}
        />
      </Panel>
      {runId ? (
        <Panel
          title={`Timeline of ${runId}`}
          actions={status ? <Tag tone={statusTone(status)} label={words(status)} /> : null}
        >
          <Timeline steps={steps.data ?? []} showCosts />
        </Panel>
      ) : (
        <Empty>Pick a run to see every step with its sources, tool calls, checks, time and cost.</Empty>
      )}
    </VStack>
  );
}
