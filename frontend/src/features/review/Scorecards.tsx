import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Divider } from "@astryxdesign/core/Divider";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useQuery } from "@tanstack/react-query";
import { Fragment } from "react";

import { useApi } from "@/shared/api/client";
import { words } from "@/shared/lib/format";
import { Empty, Panel, Tag } from "@/shared/ui/ui";

interface ScorecardItem {
  id: number;
  kind: string;
  name: string;
  status: string;
  started_at: string;
  metrics: Record<string, unknown>;
}

/** A JSON dump of a scorecard's numbers, read only. */
function JsonBlock({ value }: { value: unknown }) {
  return (
    <CodeBlock
      code={JSON.stringify(value, null, 2) ?? ""}
      language="json"
      hasLanguageLabel={false}
      width="100%"
      size="sm"
      isCollapsible
    />
  );
}

export function Scorecards() {
  const api = useApi();
  const latest = useQuery({
    queryKey: ["scorecard-latest"],
    queryFn: () => api<ScorecardItem | null>("/api/v1/scorecards/latest"),
  });
  const all = useQuery({
    queryKey: ["scorecards"],
    queryFn: () => api<ScorecardItem[]>("/api/v1/scorecards"),
  });
  const items = all.data ?? [];
  return (
    <VStack gap={4}>
      <Panel title="Latest scorecard">
        {latest.data ? <JsonBlock value={latest.data.metrics} /> : <Empty>No scorecard has run yet.</Empty>}
      </Panel>
      <Panel title="Every scorecard, folder run, judge test and repeat test">
        {items.length === 0 ? <Empty>Nothing yet.</Empty> : null}
        <VStack gap={3}>
          {items.map((item, index) => (
            <Fragment key={item.id}>
              {index > 0 ? <Divider /> : null}
              <VStack gap={2}>
                <HStack gap={2} align="center" wrap="wrap">
                  <Tag label={words(item.kind)} />
                  <Text weight="semibold">{item.name}</Text>
                  <Text color="secondary">{item.started_at.slice(0, 16).replace("T", " ")}</Text>
                </HStack>
                {item.metrics.summary ? <JsonBlock value={item.metrics.summary} /> : null}
              </VStack>
            </Fragment>
          ))}
        </VStack>
      </Panel>
    </VStack>
  );
}
