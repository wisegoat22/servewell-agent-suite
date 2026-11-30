import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ValueComparison } from "@/features/review/ValueComparison";
import { useApi } from "@/shared/api/client";
import type { Described } from "@/shared/api/types";
import { words } from "@/shared/lib/format";
import { Loading, Muted, Notice, Panel, Tag } from "@/shared/ui/ui";

interface StatsView {
  spend: { total_usd: number; cap_usd: number; left_usd: number; by_purpose: Record<string, number> };
  runs: { total: number; by_status: Record<string, number>; by_outcome: Record<string, number> };
  tokens: Record<string, number>;
  by_step: Record<string, { avg_seconds: number; avg_cost_usd: number; count: number }>;
  retries: number;
  failed_runs: number;
  limits_reached: number;
  assistant: string;
  llm_mode: string;
  keyword_search_only: boolean;
  note: string;
}

interface Summary {
  runs: number;
  first_reply_seconds: Described;
  first_question_seconds: Described;
  agent_seconds: Described;
  cost_usd: Described;
}

interface TicketNumbers {
  note: string;
  one_pass: { guided: Summary; handover: Summary };
  interactive: Summary;
}

type MeasureRow = { id: string; label: string; d: Described; digits: number };

type StepRow = { step: string; avg_seconds: number; avg_cost_usd: number; count: number };

function fmt(value: number | null, digits = 1): string {
  return value == null ? "–" : value.toFixed(digits);
}

const MEASURE_COLUMNS: TableColumn<MeasureRow>[] = [
  { key: "label", header: "Measure" },
  { key: "mean", header: "Average", align: "end", renderCell: (r) => fmt(r.d.mean, r.digits) },
  { key: "median", header: "Median", align: "end", renderCell: (r) => fmt(r.d.median, r.digits) },
  {
    key: "range",
    header: "Range",
    align: "end",
    renderCell: (r) => `${fmt(r.d.min, r.digits)} to ${fmt(r.d.max, r.digits)}`,
  },
  { key: "n", header: "n", align: "end", renderCell: (r) => r.d.n },
];

const STEP_COLUMNS: TableColumn<StepRow>[] = [
  { key: "step", header: "Step", renderCell: (r) => words(r.step) },
  {
    key: "avg_seconds",
    header: "Average seconds",
    align: "end",
    renderCell: (r) => r.avg_seconds.toFixed(1),
  },
  {
    key: "avg_cost_usd",
    header: "Average cost",
    align: "end",
    renderCell: (r) => `$${r.avg_cost_usd.toFixed(4)}`,
  },
  { key: "count", header: "Count", align: "end" },
];

function SummaryTable({ title, s }: { title: string; s: Summary }) {
  const rows: MeasureRow[] = [
    { id: "first_reply", label: "Seconds to the first checked reply", d: s.first_reply_seconds, digits: 1 },
    { id: "first_question", label: "Seconds to the first question", d: s.first_question_seconds, digits: 1 },
    { id: "agent", label: "Agent working seconds", d: s.agent_seconds, digits: 1 },
    { id: "cost", label: "Cost in US dollars", d: s.cost_usd, digits: 3 },
  ];
  return (
    <VStack gap={2}>
      <HStack gap={2} align="center" wrap="wrap">
        <Heading level={3}>{title}</Heading>
        <Tag label={`${s.runs} runs`} />
      </HStack>
      {s.runs === 0 ? (
        <Muted>No live runs yet.</Muted>
      ) : (
        <Table data={rows} columns={MEASURE_COLUMNS} idKey="id" density="compact" />
      )}
    </VStack>
  );
}

/** One headline number: a small label over a large value. */
function StatTile({ label, value }: { label: string; value: number }) {
  return (
    <Card variant="muted" padding={3}>
      <VStack gap={1}>
        <Text type="supporting" color="secondary">
          {label}
        </Text>
        <Text size="2xl" weight="semibold" hasTabularNumbers>
          {value}
        </Text>
      </VStack>
    </Card>
  );
}

export function Stats() {
  const api = useApi();
  const client = useQueryClient();
  const stats = useQuery({
    queryKey: ["stats"],
    queryFn: () => api<StatsView>("/api/v1/stats"),
    refetchInterval: 10000,
  });
  const numbers = useQuery({
    queryKey: ["stats-tickets"],
    queryFn: () => api<TicketNumbers>("/api/v1/stats/tickets"),
  });
  const toggle = useMutation({
    mutationFn: (down: boolean) =>
      api("/api/v1/demo/assistant", { method: "POST", body: JSON.stringify({ down }) }),
    onSettled: () => void client.invalidateQueries({ queryKey: ["stats"] }),
  });
  const s = stats.data;
  if (!s) return <Loading label="Loading the stats…" />;
  const used = Math.min(100, (s.spend.total_usd / s.spend.cap_usd) * 100);
  const stepRows: StepRow[] = Object.entries(s.by_step).map(([step, v]) => ({ step, ...v }));
  return (
    <VStack gap={4}>
      {s.keyword_search_only ? (
        <Notice tone="warning" title="The embedding model did not load, so search uses keywords only." />
      ) : null}
      <Panel title="Spend against the cap" actions={<Tag label={s.llm_mode} />}>
        <VStack gap={2}>
          <ProgressBar label="Spend against the cap" isLabelHidden max={100} value={used} />
          <Text as="p" display="block">
            ${s.spend.total_usd.toFixed(2)} of ${s.spend.cap_usd.toFixed(2)} spent, $
            {s.spend.left_usd.toFixed(2)} left.
          </Text>
          <Muted>
            By purpose:{" "}
            {Object.entries(s.spend.by_purpose)
              .map(([k, v]) => `${k} $${v.toFixed(2)}`)
              .join(", ")}
          </Muted>
        </VStack>
      </Panel>
      <Panel title="The numbers for one ticket">
        {numbers.data ? (
          <VStack gap={4}>
            <Muted>{numbers.data.note}</Muted>
            <SummaryTable title="One pass, guided" s={numbers.data.one_pass.guided} />
            <SummaryTable title="One pass, handovers" s={numbers.data.one_pass.handover} />
            <SummaryTable title="In the browser (interactive)" s={numbers.data.interactive} />
          </VStack>
        ) : (
          <Loading label="Loading…" />
        )}
      </Panel>
      <Panel title="Time and cost per step">
        <Table data={stepRows} columns={STEP_COLUMNS} idKey="step" density="compact" emptyState={false} />
      </Panel>
      <Panel title="Outcomes and problems">
        <Grid columns={{ minWidth: 160, max: 4, repeat: "fit" }} gap={3}>
          <StatTile label="Live runs" value={s.runs.total} />
          <StatTile label="Retries" value={s.retries} />
          <StatTile label="Failed runs" value={s.failed_runs} />
          <StatTile label="Limits reached" value={s.limits_reached} />
        </Grid>
        <MetadataList>
          <MetadataListItem label="By status">
            {Object.entries(s.runs.by_status)
              .map(([k, v]) => `${words(k)} ${v}`)
              .join(", ")}
          </MetadataListItem>
          <MetadataListItem label="By outcome">
            {Object.entries(s.runs.by_outcome)
              .map(([k, v]) => `${words(k)} ${v}`)
              .join(", ")}
          </MetadataListItem>
          <MetadataListItem label="Tokens">
            {Object.entries(s.tokens)
              .map(([k, v]) => `${words(k)} ${v.toLocaleString()}`)
              .join(", ")}
          </MetadataListItem>
        </MetadataList>
        <Muted>{s.note}</Muted>
      </Panel>
      <ValueComparison />
      <Panel
        title="Assistant switch (dev only)"
        actions={<Tag tone={s.assistant === "ok" ? "success" : "danger"} label={s.assistant} />}
      >
        <HStack gap={2} align="center" wrap="wrap">
          <Button
            label="Turn the assistant off"
            variant="secondary"
            isDisabled={toggle.isPending}
            onClick={() => toggle.mutate(true)}
          />
          <Button
            label="Turn it on again"
            variant="secondary"
            isDisabled={toggle.isPending}
            onClick={() => toggle.mutate(false)}
          />
        </HStack>
      </Panel>
    </VStack>
  );
}
