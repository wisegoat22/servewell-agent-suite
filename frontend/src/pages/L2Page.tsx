import { Button } from "@astryxdesign/core/Button";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { HStack } from "@astryxdesign/core/HStack";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Selector } from "@astryxdesign/core/Selector";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { errorText, useApi } from "@/shared/api/client";
import type { L2Item } from "@/shared/api/types";
import { Empty, Notice, Panel, RichText, Tag } from "@/shared/ui/ui";

type Outcome = "fixed" | "visit_arranged";

const OUTCOMES: { value: Outcome; label: string }[] = [
  { value: "fixed", label: "Fixed" },
  { value: "visit_arranged", label: "Visit arranged" },
];

// Below 600px the labels of a key-value list sit above their values, so the values keep the full width.
const NARROW = "(max-width: 600px)";

function Facts({ children }: { children: ReactNode }) {
  const isNarrow = useMediaQuery(NARROW);
  return <MetadataList label={{ position: isNarrow ? "top" : "start" }}>{children}</MetadataList>;
}

function Report({ item, onDone }: { item: L2Item; onDone: () => void }) {
  const api = useApi();
  const [outcome, setOutcome] = useState<Outcome>("fixed");
  const [note, setNote] = useState("");
  const send = useMutation({
    mutationFn: () =>
      api(`/api/v1/l2/tickets/${item.ticket_id}/report`, {
        method: "POST",
        body: JSON.stringify({ wait_id: item.wait_id, outcome, note }),
      }),
    onSettled: onDone,
  });
  const handoff = item.handoff;
  return (
    <Panel
      headingLevel={3}
      title={`${item.ticket_id} · ${item.subject}`}
      actions={<Tag label={item.store_id} />}
    >
      {handoff ? (
        <Facts>
          <MetadataListItem label="Asset">{handoff.asset_id || "missing"}</MetadataListItem>
          <MetadataListItem label="Error">{handoff.error_text || "missing"}</MetadataListItem>
          <MetadataListItem label="Steps tried">
            {handoff.steps_tried.join("; ") || "missing"}
          </MetadataListItem>
          <MetadataListItem label="Store impact">{handoff.store_impact || "missing"}</MetadataListItem>
          <MetadataListItem label="Summary">
            <RichText>{handoff.summary}</RichText>
          </MetadataListItem>
          <MetadataListItem label="Recommendation">
            <RichText>{handoff.recommendation}</RichText>
          </MetadataListItem>
        </Facts>
      ) : (
        <Empty>No handoff was saved.</Empty>
      )}
      <Grid columns={{ minWidth: 240, max: 2 }} gap={3} align="start">
        <Selector
          label="Outcome"
          options={OUTCOMES}
          value={outcome}
          onChange={(value) => {
            const picked = OUTCOMES.find((o) => o.value === value);
            if (picked) setOutcome(picked.value);
          }}
        />
        <TextInput label="Note" value={note} onChange={(value) => setNote(value)} />
      </Grid>
      {send.isError ? <Notice tone="warning" title={errorText(send.error)} /> : null}
      <HStack>
        <Button
          variant="primary"
          label="Report back to L1"
          isDisabled={!item.wait_id || send.isPending}
          onClick={() => send.mutate()}
        />
      </HStack>
    </Panel>
  );
}

export function L2Page() {
  const api = useApi();
  const client = useQueryClient();
  const queue = useQuery({
    queryKey: ["l2-queue"],
    queryFn: () => api<L2Item[]>("/api/v1/l2/queue"),
    refetchInterval: 5000,
  });
  return (
    <VStack gap={4}>
      <Heading level={2}>Escalated tickets</Heading>
      {queue.isError ? <Notice tone="danger" title={errorText(queue.error)} /> : null}
      {queue.data?.length === 0 ? <Empty>Nothing is escalated right now.</Empty> : null}
      {(queue.data ?? []).map((item) => (
        <Report
          key={item.ticket_id}
          item={item}
          onDone={() => void client.invalidateQueries({ queryKey: ["l2-queue"] })}
        />
      ))}
    </VStack>
  );
}
