import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Circle } from "lucide-react";
import { useState, type ReactNode } from "react";

import { EscalateDialog } from "@/features/l1-ticket/EscalateDialog";
import { Timeline } from "@/features/timeline/Timeline";
import { errorText, useApi } from "@/shared/api/client";
import type { DraftsView, HandoffView, L1TicketView } from "@/shared/api/types";
import { words } from "@/shared/lib/format";
import { Empty, Loading, Muted, Notice, Panel, RichText, SimulatedTag, Tag } from "@/shared/ui/ui";

const ACTION_LABELS: Record<string, string> = {
  confirm_closure: "Confirm the closure",
  reopen: "Reopen",
  resolve: "Mark resolved",
  escalate: "Escalate to L2",
  route_out: "Route out",
};
const CHECK_MARKS: Record<string, string> = {
  passed: "Checked",
  rejected: "Rejected by the check",
  store_passed: "Rejected by the check (the store's reply and steps passed)",
  not_checked: "Not checked",
  pending: "Not checked yet",
};

// Below 600px the labels of a key-value list sit above their values, so the values keep the full width.
const NARROW = "(max-width: 600px)";

function Facts({ children }: { children: ReactNode }) {
  const isNarrow = useMediaQuery(NARROW);
  return <MetadataList label={{ position: isNarrow ? "top" : "start" }}>{children}</MetadataList>;
}

/** A bulleted list of full-length lines. */
function Lines({ items }: { items: string[] }) {
  return (
    <List density="compact" listStyle="disc">
      {items.map((item, i) => (
        <ListItem key={i} label={<RichText inline>{item}</RichText>} />
      ))}
    </List>
  );
}

function Note({ title, drafts }: { title: string; drafts: DraftsView | null | undefined }) {
  if (!drafts?.l1_note) return null;
  const note = drafts.l1_note;
  return (
    <Panel
      title={title}
      actions={
        <Tag
          tone={drafts.check_state === "passed" ? "success" : "danger"}
          label={CHECK_MARKS[drafts.check_state] ?? drafts.check_state}
        />
      }
    >
      <Facts>
        <MetadataListItem label="The store reported">
          <RichText>{note.what_the_store_reported}</RichText>
        </MetadataListItem>
        <MetadataListItem label="Collected by the assistant">
          <RichText>{note.what_the_assistant_found}</RichText>
        </MetadataListItem>
        <MetadataListItem label="What was done">
          <Lines items={note.what_was_done} />
        </MetadataListItem>
        <MetadataListItem label="Still open">
          {note.still_open.length ? <Lines items={note.still_open} /> : "Nothing"}
        </MetadataListItem>
        <MetadataListItem label="Recommendation">
          <RichText>{note.recommendation}</RichText>
        </MetadataListItem>
      </Facts>
    </Panel>
  );
}

function HandoffEditor({
  ticketId,
  handoff,
  onSaved,
}: {
  ticketId: string;
  handoff: HandoffView | null;
  onSaved: () => void;
}) {
  const api = useApi();
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({
    asset_id: handoff?.asset_id ?? "",
    error_text: handoff?.error_text ?? "",
    steps_tried: (handoff?.steps_tried ?? []).join("\n"),
    store_impact: handoff?.store_impact ?? "",
    summary: handoff?.summary ?? "",
    recommendation: handoff?.recommendation ?? "",
  });
  const save = useMutation({
    mutationFn: () =>
      api(`/api/v1/l1/tickets/${ticketId}/handoff`, {
        method: "POST",
        body: JSON.stringify({
          ...form,
          steps_tried: form.steps_tried
            .split("\n")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      }),
    onSuccess: () => {
      setEditing(false);
      onSaved();
    },
  });
  const fields: [keyof typeof form, string][] = [
    ["asset_id", "Asset id"],
    ["error_text", "Exact error code or message"],
    ["steps_tried", "Steps tried, with outcomes"],
    ["store_impact", "Store impact"],
  ];
  return (
    <Panel
      title="Handoff for L2"
      actions={
        <Button
          variant="ghost"
          label={editing ? "Cancel" : "Change the handoff"}
          onClick={() => setEditing(!editing)}
        />
      }
    >
      {editing ? (
        <VStack
          as="form"
          gap={3}
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate();
          }}
        >
          {[
            ...fields,
            ["summary", "Summary for L2"] as [keyof typeof form, string],
            ["recommendation", "Recommendation"] as [keyof typeof form, string],
          ].map(([key, label]) => (
            <TextArea
              key={key}
              label={label}
              rows={key === "summary" ? 3 : 2}
              value={form[key]}
              onChange={(value) => setForm({ ...form, [key]: value })}
            />
          ))}
          {save.isError ? <Notice tone="danger" title={errorText(save.error)} /> : null}
          <HStack>
            <Button type="submit" variant="primary" label="Save the handoff" isDisabled={save.isPending} />
          </HStack>
        </VStack>
      ) : handoff ? (
        <>
          <Facts>
            {fields.map(([key, label]) => {
              const value =
                key === "steps_tried"
                  ? handoff.steps_tried.join("; ")
                  : String(handoff[key as keyof HandoffView] ?? "");
              return (
                <MetadataListItem
                  key={key}
                  label={label}
                  icon={
                    value ? (
                      <Icon icon={CheckCircle2} color="success" label="filled" />
                    ) : (
                      <Icon icon={Circle} color="error" label="missing" />
                    )
                  }
                >
                  {value || "missing"}
                </MetadataListItem>
              );
            })}
          </Facts>
          {handoff.summary ? <RichText>{handoff.summary}</RichText> : null}
          {handoff.recommendation ? <RichText>{handoff.recommendation}</RichText> : null}
          <HStack gap={2} align="center" wrap="wrap">
            {handoff.complete ? (
              <Tag tone="success" label="All four fields" />
            ) : (
              <Tag tone="warning" label={`Missing: ${handoff.missing_fields.join(", ")}`} />
            )}
            {handoff.changed_by_l1 ? <Tag tone="info" label="Changed by L1" /> : null}
          </HStack>
        </>
      ) : (
        <Empty>No handoff yet. Fill it in by hand if you escalate.</Empty>
      )}
    </Panel>
  );
}

export function L1Ticket({ ticketId }: { ticketId: string }) {
  const api = useApi();
  const client = useQueryClient();
  const [note, setNote] = useState("");
  const [escalating, setEscalating] = useState(false);
  const ticket = useQuery({
    queryKey: ["l1-ticket", ticketId],
    queryFn: () => api<L1TicketView>(`/api/v1/l1/tickets/${ticketId}`),
    refetchInterval: 5000,
  });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["l1-ticket", ticketId] });
    void client.invalidateQueries({ queryKey: ["l1-queue"] });
  };
  const act = useMutation({
    mutationFn: ({ action, waitId }: { action: string; waitId: string }) =>
      api(`/api/v1/l1/tickets/${ticketId}/${action.replaceAll("_", "-")}`, {
        method: "POST",
        body: JSON.stringify({ wait_id: waitId, note }),
      }),
    onSettled: refresh,
  });
  const tick = useMutation({
    mutationFn: (item: string) =>
      api(`/api/v1/l1/tickets/${ticketId}/checklist`, {
        method: "POST",
        body: JSON.stringify({ item, done: true }),
      }),
    onSettled: refresh,
  });

  if (ticket.isLoading) return <Loading label="Loading the ticket" />;
  if (ticket.isError || !ticket.data) return <Notice tone="danger" title={errorText(ticket.error)} />;
  const view = ticket.data;
  const record = view.case?.record;
  const decision = view.case?.decision;
  const status = view.case?.lookups?.device_status;
  const l1Steps = (view.case?.plan?.screens ?? []).filter(
    (s) => s.actor === "l1_person" || s.actor === "automation",
  );
  const ticked = new Set(view.events.filter((e) => e.note.startsWith("Checklist: ")).map((e) => e.note));

  return (
    <VStack gap={4}>
      {view.assistant !== "ok" ? (
        <Notice
          tone="warning"
          title="The assistant is not responding at the moment. You can carry on with the ticket yourself."
        />
      ) : null}
      <Panel
        title={`${view.ticket.ticket_id} · ${view.ticket.subject}`}
        actions={<Tag label={words(view.ticket.status)} />}
      >
        <Text as="p" display="block">
          {view.ticket.description}
        </Text>
        <Facts>
          <MetadataListItem label="Store">{view.ticket.store_id}</MetadataListItem>
          <MetadataListItem label="Priority">
            {view.case?.lookups?.priority ?? String(view.ticket.priority ?? "")}{" "}
            {view.case?.lookups?.priority_overrides.length
              ? `(${view.case.lookups.priority_overrides.join("; ")})`
              : ""}
          </MetadataListItem>
          {view.case?.lookups?.sla ? (
            <MetadataListItem label="SLA">
              First response {view.case.lookups.sla.first_response_minutes} min, resolution{" "}
              {view.case.lookups.sla.resolution_target_minutes} min, escalation to L2 at{" "}
              {view.case.lookups.sla.escalation_to_l2_minutes} min
            </MetadataListItem>
          ) : null}
          {decision ? (
            <MetadataListItem label="Recommendation">
              <HStack gap={2} align="center" wrap="wrap">
                <Text weight="semibold">{words(decision.l1_recommendation)}</Text>
                {decision.urgent ? <Tag tone="danger" label="Urgent" /> : null}
                {decision.draft_only ? <Tag tone="warning" label="Draft: untested type" /> : null}
                <Tag label={words(decision.routing_label)} />
              </HStack>
            </MetadataListItem>
          ) : null}
          {decision ? <MetadataListItem label="Why">{decision.reasons.join(" ")}</MetadataListItem> : null}
        </Facts>
      </Panel>
      {view.wait ? (
        <Panel title="Actions">
          <TextInput label="Note (optional)" value={note} onChange={(value) => setNote(value)} />
          <HStack gap={2} align="center" wrap="wrap">
            {view.wait.buttons.map((action) => (
              <Button
                key={action}
                label={ACTION_LABELS[action] ?? words(action)}
                variant={action === "confirm_closure" || action === "resolve" ? "primary" : "secondary"}
                isDisabled={act.isPending}
                onClick={() =>
                  action === "escalate"
                    ? setEscalating(true)
                    : act.mutate({ action, waitId: view.wait?.wait_id ?? "" })
                }
              />
            ))}
          </HStack>
          {act.isError ? <Notice tone="warning" title={errorText(act.error)} /> : null}
          {escalating ? (
            <EscalateDialog
              ticketId={ticketId}
              waitId={view.wait.wait_id}
              handoff={view.handoff}
              isOpen={escalating}
              onOpenChange={setEscalating}
              onSent={refresh}
            />
          ) : null}
        </Panel>
      ) : null}
      {view.handover.top_runbooks?.length ? (
        <Panel title="Runbooks found without the assistant">
          <List density="compact">
            {view.handover.top_runbooks.map((doc) => (
              <ListItem
                key={doc.doc_id}
                label={
                  <Link href={`/platform/knowledge/documents/${doc.doc_id}`} isExternalLink>
                    {doc.title}
                  </Link>
                }
                description={`(${doc.doc_id})`}
              />
            ))}
          </List>
        </Panel>
      ) : null}
      <Panel title="Checks summary">
        {view.checks.length ? (
          <List density="compact">
            {view.checks.map((line) => (
              <ListItem
                key={line.name}
                align="first-line"
                startContent={<Tag tone={line.ok ? "success" : "warning"} label={line.ok ? "ok" : "look"} />}
                label={<Text weight="semibold">{line.name}:</Text>}
                description={<Text color="secondary">{line.result}</Text>}
              />
            ))}
          </List>
        ) : (
          <Empty>No checks recorded for this ticket.</Empty>
        )}
      </Panel>
      <Note
        title="L1 note"
        drafts={view.case?.closing_drafts?.l1_note ? view.case.closing_drafts : view.case?.drafts}
      />
      {record?.rounds.length ? (
        <Panel title="Questions and answers">
          {record.rounds.map((round) => (
            <VStack key={round.round_no} gap={1}>
              <HStack>
                <Tag label={round.mode === "would_ask" ? "Would have asked" : `Round ${round.round_no}`} />
              </HStack>
              <List density="compact" listStyle="disc">
                {round.questions.map((q, i) => (
                  <ListItem
                    key={i}
                    label={
                      <Text>
                        {q.text} <Text weight="semibold">{round.answers[i]?.answer ?? ""}</Text>
                      </Text>
                    }
                  />
                ))}
              </List>
            </VStack>
          ))}
        </Panel>
      ) : null}
      {view.case?.session?.answers.length ? (
        <Panel title="Steps and answers">
          <List density="compact" listStyle="decimal">
            {view.case.session.answers.map((a, i) => (
              <ListItem
                key={i}
                label={
                  <Text>
                    {a.screen_id}: {words(a.action)} {a.option_id} {a.text}
                  </Text>
                }
              />
            ))}
          </List>
          <Muted>{view.case.session.stop_reason}</Muted>
        </Panel>
      ) : null}
      {status ? (
        <Panel title="Device status at the start of the run" actions={<SimulatedTag />}>
          <CodeBlock code={JSON.stringify(status, null, 2)} language="json" width="100%" />
        </Panel>
      ) : null}
      <HandoffEditor
        key={JSON.stringify(view.handoff)}
        ticketId={ticketId}
        handoff={view.handoff}
        onSaved={refresh}
      />
      {l1Steps.length ? (
        <Panel title="L1 checklist">
          <List density="compact">
            {l1Steps
              .flatMap((screen) => screen.lines.map((line) => line.text))
              .map((item) => {
                const done = ticked.has(`Checklist: ${item} (done)`);
                return (
                  <ListItem
                    key={item}
                    startContent={
                      <IconButton
                        variant="ghost"
                        size="sm"
                        label={`Mark done: ${item}`}
                        icon={
                          <Icon icon={done ? CheckCircle2 : Circle} color={done ? "success" : "secondary"} />
                        }
                        isDisabled={done || tick.isPending}
                        onClick={() => tick.mutate(item)}
                      />
                    }
                    label={<Text>{item}</Text>}
                  />
                );
              })}
          </List>
        </Panel>
      ) : null}
      <Panel title="Timeline">
        <Timeline steps={view.timeline} showCosts={false} />
      </Panel>
    </VStack>
  );
}
