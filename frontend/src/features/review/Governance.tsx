import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "@/shared/api/client";
import { words } from "@/shared/lib/format";
import { Loading, Muted, Panel, SimulatedTag, Tag } from "@/shared/ui/ui";

interface GovernanceView {
  permissions: Record<string, string[]>;
  policies: {
    policy_id: string;
    automation: string;
    device_types: string[];
    risk_level: string;
    conditions: string[];
    status: string;
    sample: boolean;
  }[];
  autonomy: Record<string, string[]>;
  limits: Record<string, unknown>;
  versions: Record<string, unknown>;
  counts: Record<string, unknown>;
  policy_changes: { at: string; by: string; detail: Record<string, unknown> }[];
}

const AUTONOMY_NAMES: Record<string, string> = {
  alone: "The agent does alone",
  store_managers_yes: "Needs the store manager's yes",
  only_an_l1_person: "Only an L1 person",
  never_automated: "Never automated",
};

/** A JSON dump of a settings block, read only. */
function JsonBlock({ value }: { value: unknown }) {
  return (
    <CodeBlock
      code={JSON.stringify(value, null, 2) ?? ""}
      language="json"
      hasLanguageLabel={false}
      width="100%"
      size="sm"
    />
  );
}

/** A plain bullet list of short lines. */
function Bullets({ items }: { items: string[] }) {
  return (
    <List listStyle="disc" density="compact">
      {items.map((item) => (
        <ListItem key={item} label={item} />
      ))}
    </List>
  );
}

export function Governance() {
  const api = useApi();
  const client = useQueryClient();
  const view = useQuery({
    queryKey: ["governance"],
    queryFn: () => api<GovernanceView>("/api/v1/governance"),
  });
  const setStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api(`/api/v1/governance/policies/${id}/status`, { method: "POST", body: JSON.stringify({ status }) }),
    onSettled: () => void client.invalidateQueries({ queryKey: ["governance"] }),
  });
  const g = view.data;
  if (!g) return <Loading label="Loading…" />;
  const { steps, ...limits } = g.limits as { steps?: Record<string, unknown> } & Record<string, unknown>;
  return (
    <VStack gap={4}>
      <Panel title="Automation policies">
        <VStack gap={4}>
          {g.policies.map((p) => (
            <VStack key={p.policy_id} gap={2}>
              <HStack gap={2} align="center" wrap="wrap">
                <Text weight="semibold">{p.policy_id}</Text>
                <Text>{words(p.automation)}</Text>
                <Tag tone={p.status === "active" ? "success" : "warning"} label={p.status} />
                {p.sample ? <SimulatedTag /> : null}
                <Button
                  label={p.status === "active" ? "Suspend" : "Activate"}
                  variant="secondary"
                  size="sm"
                  isDisabled={setStatus.isPending}
                  onClick={() =>
                    setStatus.mutate({
                      id: p.policy_id,
                      status: p.status === "active" ? "suspended" : "active",
                    })
                  }
                />
              </HStack>
              <Bullets items={p.conditions} />
            </VStack>
          ))}
        </VStack>
        {g.policy_changes.length ? (
          <Muted>
            Last change: {g.policy_changes[0]?.at.slice(0, 16).replace("T", " ")} by {g.policy_changes[0]?.by}
          </Muted>
        ) : null}
      </Panel>
      <Panel title="The autonomy line">
        <VStack gap={3}>
          {Object.entries(g.autonomy).map(([key, items]) => (
            <VStack key={key} gap={1}>
              <Heading level={3}>{AUTONOMY_NAMES[key] ?? key}</Heading>
              <Bullets items={items} />
            </VStack>
          ))}
        </VStack>
      </Panel>
      <Panel title="Who may call what">
        <MetadataList>
          {Object.entries(g.permissions).map(([caller, tools]) => (
            <MetadataListItem key={caller} label={caller}>
              {tools.length ? tools.join(", ") : "no tools"}
            </MetadataListItem>
          ))}
        </MetadataList>
      </Panel>
      <Panel title="Limits in force">
        <JsonBlock value={limits} />
        <Collapsible trigger="Per step" defaultIsOpen={false}>
          <JsonBlock value={steps} />
        </Collapsible>
      </Panel>
      <Panel title="Versions in use">
        <JsonBlock value={g.versions} />
      </Panel>
      <Panel title="Counts">
        <JsonBlock value={g.counts} />
      </Panel>
    </VStack>
  );
}
