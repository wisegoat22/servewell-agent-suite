import { Badge } from "@astryxdesign/core/Badge";
import { HStack } from "@astryxdesign/core/HStack";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { List, ListItem } from "@astryxdesign/core/List";
import { StackItem } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { L1Ticket } from "@/features/l1-ticket/L1Ticket";
import { errorText, useApi } from "@/shared/api/client";
import type { QueueView } from "@/shared/api/types";
import { Empty, Muted, Notice, Panel, Tag } from "@/shared/ui/ui";

const GROUP_NAMES: Record<string, string> = {
  waiting_closure: "Waiting for closure confirmation",
  handed_over: "Handed over with a recommendation",
  drafts_untested: "Drafts for untested types",
  escalated: "Escalated and waiting on L2",
  assistant_unavailable: "Assistant unavailable",
};

// Responsive contract: above 900px the queue holds a fixed column beside the ticket, which fills the rest;
// at 900px and below the queue sits above the ticket at full width.
const NARROW = "(max-width: 900px)";

export function L1Page() {
  const api = useApi();
  const isNarrow = useMediaQuery(NARROW);
  const [selected, setSelected] = useState<string | null>(null);
  const queue = useQuery({
    queryKey: ["l1-queue"],
    queryFn: () => api<QueueView>("/api/v1/l1/queue"),
    refetchInterval: 5000,
  });

  const queueColumn = (
    <VStack as="aside" gap={3} width={isNarrow ? "100%" : "22rem"}>
      {queue.data && queue.data.assistant !== "ok" ? (
        <Notice
          tone="warning"
          title="The assistant is not responding at the moment. You can carry on with the tickets yourself."
        />
      ) : null}
      {queue.isError ? <Notice tone="danger" title={errorText(queue.error)} /> : null}
      {Object.entries(GROUP_NAMES).map(([group, name]) => {
        const items = queue.data?.groups[group] ?? [];
        return (
          <Panel key={group} headingLevel={3} title={name} actions={<Badge label={items.length} />}>
            {items.length === 0 ? (
              <Muted>None</Muted>
            ) : (
              <List density="compact">
                {items.map((item) => (
                  <ListItem
                    key={item.ticket_id}
                    isSelected={selected === item.ticket_id}
                    onClick={() => setSelected(item.ticket_id)}
                    label={
                      <HStack gap={2} align="center" wrap="wrap">
                        <Text weight="semibold">{item.ticket_id}</Text>
                        {item.urgent ? <Tag tone="danger" label="Urgent" /> : null}
                        <Tag label={item.priority || "P?"} />
                      </HStack>
                    }
                    description={<Text color="secondary">{item.subject}</Text>}
                  />
                ))}
              </List>
            )}
          </Panel>
        );
      })}
    </VStack>
  );

  const detail = (
    <StackItem as="section" size="fill">
      {selected ? <L1Ticket ticketId={selected} /> : <Empty>Pick a ticket from the queue.</Empty>}
    </StackItem>
  );

  return isNarrow ? (
    <VStack gap={4}>
      {queueColumn}
      {detail}
    </VStack>
  ) : (
    <HStack gap={4} align="start">
      <StackItem size="static">{queueColumn}</StackItem>
      {detail}
    </HStack>
  );
}
