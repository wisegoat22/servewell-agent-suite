import { Heading } from "@astryxdesign/core/Heading";
import { List, ListItem } from "@astryxdesign/core/List";
import { Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useQuery } from "@tanstack/react-query";

import { useApi } from "@/shared/api/client";
import { Loading, Muted, Notice, Panel, PlaceholderTag, Tag } from "@/shared/ui/ui";

// The comparison with the manual process. Every figure is labelled document, measured or assumption, and every
// placeholder is marked. A negative value is shown as it comes out.

type CaseResult = {
  tickets_through_agent: number;
  pilot_type_tickets: number;
  l1_minutes_saved: number;
  l2_minutes_saved: number;
  downtime_avoided_usd: number | null;
  running_cost_usd: number;
  value_usd: number;
  without_downtime: boolean;
};

type OneTicketRow = { row: string; manual: string; manual_label: string; agent: string; agent_label: string };

type CaseName = "cautious" | "middle" | "high";

interface ValueView {
  source: string;
  comparison: {
    measured: { first_reply_seconds: number; model_cost_per_ticket: number; tokens_per_ticket: number };
    one_ticket: OneTicketRow[];
    per_1000: Record<CaseName, CaseResult>;
    assumptions: Record<string, { label: string; cases: Record<string, number | null>; status: string }>;
    illustration_only: boolean;
  };
}

const ROWS: [keyof CaseResult, string][] = [
  ["tickets_through_agent", "Tickets through the agent"],
  ["pilot_type_tickets", "Pilot-type tickets"],
  ["l1_minutes_saved", "L1 minutes saved"],
  ["l2_minutes_saved", "L2 minutes saved"],
  ["downtime_avoided_usd", "Downtime avoided (US dollars)"],
  ["running_cost_usd", "Running cost (US dollars)"],
  ["value_usd", "Value (US dollars)"],
];

const CASES: readonly CaseName[] = ["cautious", "middle", "high"];

type PerThousandRow = { key: string; label: string; values: Record<CaseName, CaseResult[keyof CaseResult]> };

/** A figure with its source label beside it, such as "12 (measured)". */
function Labelled({ value, label }: { value: string; label: string }) {
  return (
    <Text>
      {value} <Text color="secondary">({label})</Text>
    </Text>
  );
}

const ONE_TICKET_COLUMNS: TableColumn<OneTicketRow>[] = [
  { key: "row", header: "", renderCell: (r) => <Text weight="medium">{r.row}</Text> },
  {
    key: "manual",
    header: "Manual today",
    renderCell: (r) => <Labelled value={r.manual} label={r.manual_label || "not applicable"} />,
  },
  {
    key: "agent",
    header: "With the agent",
    renderCell: (r) => <Labelled value={r.agent} label={r.agent_label} />,
  },
];

const PER_THOUSAND_COLUMNS: TableColumn<PerThousandRow>[] = [
  { key: "label", header: "", renderCell: (r) => <Text weight="medium">{r.label}</Text> },
  ...CASES.map((name): TableColumn<PerThousandRow> => ({
    key: name,
    header: name,
    align: "end",
    renderCell: (r) => {
      const cell = r.values[name];
      return cell === null ? "not estimated" : String(cell);
    },
  })),
];

export function ValueComparison() {
  const api = useApi();
  const value = useQuery({ queryKey: ["stats-value"], queryFn: () => api<ValueView>("/api/v1/stats/value") });
  if (value.isError)
    return <Notice tone="warning" title="The comparison could not be computed. Check the settings file." />;
  if (!value.data) return <Loading label="Loading the comparison…" />;
  const c = value.data.comparison;
  const perThousand: PerThousandRow[] = ROWS.map(([key, label]) => ({
    key,
    label,
    values: {
      cautious: c.per_1000.cautious[key],
      middle: c.per_1000.middle[key],
      high: c.per_1000.high[key],
    },
  }));
  return (
    <Panel
      title="The comparison with the manual process"
      actions={c.illustration_only ? <Tag tone="warning" label="Illustration: placeholders in use" /> : null}
    >
      <VStack gap={3}>
        <Muted>Measured on {value.data.source}.</Muted>
        <Table
          data={c.one_ticket}
          columns={ONE_TICKET_COLUMNS}
          idKey="row"
          density="compact"
          emptyState={false}
        />
        <Heading level={3}>Per 1,000 tickets</Heading>
        <Table data={perThousand} columns={PER_THOUSAND_COLUMNS} idKey="key" density="compact" />
        {c.per_1000.middle.without_downtime ? (
          <Muted>The value is without downtime: the figures for it are not set.</Muted>
        ) : null}
        <Heading level={3}>Assumptions</Heading>
        <List density="compact" hasDividers>
          {Object.entries(c.assumptions).map(([key, item]) => (
            <ListItem
              key={key}
              label={`${item.label}:`}
              description={
                <Text type="supporting" color="secondary">
                  {CASES.map((name) => `${name} ${item.cases[name] ?? "not set"}`).join(", ")}
                </Text>
              }
              endContent={
                item.status === "placeholder" ? <PlaceholderTag /> : <Tag tone="success" label="Confirmed" />
              }
            />
          ))}
        </List>
      </VStack>
    </Panel>
  );
}
