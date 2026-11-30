import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { errorText, useApi } from "@/shared/api/client";
import type { RunView } from "@/shared/api/types";
import { words } from "@/shared/lib/format";
import { Loading, Muted, Notice, Panel, RichText, Tag } from "@/shared/ui/ui";

// Paste a ticket JSON in the pack's format, or type a title and description, and read the one-pass result.

export function TestTicket() {
  const api = useApi();
  const [json, setJson] = useState("");
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [hideHistory, setHideHistory] = useState(true);
  const [runId, setRunId] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: async () => {
      const body = json.trim()
        ? { ticket_json: JSON.parse(json) as Record<string, unknown> }
        : { subject, description };
      const created = await api<{ ticket_id: string }>("/api/v1/tickets", {
        method: "POST",
        body: JSON.stringify(body),
      });
      const run = await api<{ run_id: string }>(`/api/v1/tickets/${created.ticket_id}/runs`, {
        method: "POST",
        body: JSON.stringify({ mode: "one_pass", hide_history: hideHistory }),
      });
      setRunId(run.run_id);
    },
  });
  const run = useQuery({
    queryKey: ["test-run", runId],
    enabled: Boolean(runId),
    queryFn: () => api<RunView>(`/api/v1/runs/${runId}`),
    refetchInterval: (query) => (query.state.data?.status === "running" ? 2000 : false),
  });
  const view = run.data;
  const decision = view?.case?.decision;
  const wouldAsk = (view?.case?.record?.rounds ?? []).filter((r) => r.mode === "would_ask");

  return (
    <VStack gap={4}>
      <Panel title="Test a ticket">
        <VStack gap={3}>
          <TextArea
            label="Ticket JSON in the pack's format"
            rows={6}
            value={json}
            onChange={setJson}
            placeholder='{"store_id": "SW-0048", "subject": "...", "description": "..."}'
          />
          <Muted>Or type a title and a description.</Muted>
          <TextInput label="Title" value={subject} onChange={setSubject} />
          <TextArea label="Description" rows={3} value={description} onChange={setDescription} />
          <CheckboxInput
            label="Hide the ticket history from the model"
            value={hideHistory}
            onChange={setHideHistory}
          />
          {start.isError ? <Notice tone="danger" title={errorText(start.error)} /> : null}
          <HStack>
            <Button
              label="Run in one pass"
              variant="primary"
              isDisabled={start.isPending || (!json.trim() && !subject.trim() && !description.trim())}
              onClick={() => start.mutate()}
            />
          </HStack>
        </VStack>
      </Panel>
      {runId && !view ? <Loading label="Starting the run" /> : null}
      {view ? (
        <Panel title={`Result for ${view.ticket_id}`} actions={<Tag label={words(view.status)} />}>
          {view.status === "running" ? (
            <Loading label="The assistant is working on it" />
          ) : (
            <VStack gap={3}>
              {decision ? (
                <MetadataList>
                  <MetadataListItem label="Move">
                    {words(decision.final_move)} (Diagnose proposed {words(decision.proposed_move)})
                  </MetadataListItem>
                  <MetadataListItem label="Routing">{words(decision.routing_label)}</MetadataListItem>
                  <MetadataListItem label="Escalation">
                    {decision.should_escalate ? "Will need L2" : "Stays at L1"}
                  </MetadataListItem>
                  <MetadataListItem label="Runbook">
                    {view.case?.diagnosis?.primary_runbook || "none"}
                  </MetadataListItem>
                  <MetadataListItem label="Reasons">{decision.reasons.join(" ")}</MetadataListItem>
                </MetadataList>
              ) : (
                <Text as="p" display="block">
                  {view.outcome.reason ?? "No decision was made."}
                </Text>
              )}
              <Heading level={3}>Questions the agent would have asked</Heading>
              {wouldAsk.length ? (
                <List listStyle="disc" density="compact">
                  {wouldAsk
                    .flatMap((r) => r.questions)
                    .map((q, i) => (
                      <ListItem key={i} label={q.text} />
                    ))}
                </List>
              ) : (
                <Muted>None. The record was complete from the ticket, or nothing was asked.</Muted>
              )}
              {view.case?.drafts?.store_message ? (
                <>
                  <Heading level={3}>Reply for the store</Heading>
                  <RichText>{view.case.drafts.store_message}</RichText>
                </>
              ) : null}
              <Heading level={3}>Checks</Heading>
              <List listStyle="disc" density="compact">
                {view.checks.map((line) => (
                  <ListItem key={line.name} label={`${line.name}: ${line.result}`} />
                ))}
              </List>
            </VStack>
          )}
        </Panel>
      ) : null}
    </VStack>
  );
}
