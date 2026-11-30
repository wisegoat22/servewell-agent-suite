import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { HStack } from "@astryxdesign/core/HStack";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { errorText, useApi } from "@/shared/api/client";
import type { HandoffView } from "@/shared/api/types";
import { Muted, Notice } from "@/shared/ui/ui";

// Escalating to L2 opens the handoff the assistant recommends, every field editable, and sends it only when L1
// presses Send to L2. The edited handoff is saved first (the change is recorded), then the ticket is escalated.

interface Form {
  asset_id: string;
  error_text: string;
  steps_tried: string;
  store_impact: string;
  summary: string;
  recommendation: string;
  note: string;
}

// The four fields the escalation procedure requires before a ticket goes to L2.
const REQUIRED: [keyof Form, string][] = [
  ["asset_id", "Asset id"],
  ["error_text", "Exact error code or message"],
  ["steps_tried", "Steps tried, with outcomes"],
  ["store_impact", "Store impact"],
];

function formFrom(handoff: HandoffView | null): Form {
  return {
    asset_id: handoff?.asset_id ?? "",
    error_text: handoff?.error_text ?? "",
    steps_tried: (handoff?.steps_tried ?? []).join("\n"),
    store_impact: handoff?.store_impact ?? "",
    summary: handoff?.summary ?? "",
    recommendation: handoff?.recommendation ?? "",
    note: "",
  };
}

export function EscalateDialog({
  ticketId,
  waitId,
  handoff,
  isOpen,
  onOpenChange,
  onSent,
}: {
  ticketId: string;
  waitId: string;
  handoff: HandoffView | null;
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  onSent: () => void;
}) {
  const api = useApi();
  const [form, setForm] = useState<Form>(() => formFrom(handoff));
  const missing = REQUIRED.filter(([key]) => !form[key].trim()).map(([, label]) => label);
  const send = useMutation({
    mutationFn: async () => {
      await api(`/api/v1/l1/tickets/${ticketId}/handoff`, {
        method: "POST",
        body: JSON.stringify({
          asset_id: form.asset_id.trim(),
          error_text: form.error_text.trim(),
          steps_tried: form.steps_tried
            .split("\n")
            .map((s) => s.trim())
            .filter(Boolean),
          store_impact: form.store_impact.trim(),
          summary: form.summary.trim(),
          recommendation: form.recommendation.trim(),
        }),
      });
      await api(`/api/v1/l1/tickets/${ticketId}/escalate`, {
        method: "POST",
        body: JSON.stringify({ wait_id: waitId, note: form.note.trim() }),
      });
    },
    onSuccess: () => {
      onOpenChange(false);
      onSent();
    },
  });
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (!missing.length && !send.isPending) send.mutate();
  };
  const set = (key: keyof Form) => (value: string) => setForm({ ...form, [key]: value });

  return (
    <Dialog isOpen={isOpen} onOpenChange={onOpenChange} purpose="form" width={680} maxHeight="90dvh">
      <DialogHeader
        title="Escalate to L2"
        subtitle="The assistant's recommended handoff. Change anything before you send it."
        onOpenChange={onOpenChange}
      />
      <VStack as="form" gap={4} padding={4} onSubmit={submit}>
        {handoff?.check_state && handoff.check_state !== "passed" && handoff.summary ? (
          <Notice
            tone="warning"
            title="Read the summary before you send it"
            description="The check did not pass it. The four fields are built from the ticket record."
          />
        ) : null}
        <TextInput label="Asset id" isRequired value={form.asset_id} onChange={set("asset_id")} />
        <TextArea
          label="Exact error code or message"
          isRequired
          rows={2}
          value={form.error_text}
          onChange={set("error_text")}
        />
        <TextArea
          label="Steps tried, with outcomes"
          description="One step per line."
          isRequired
          rows={3}
          value={form.steps_tried}
          onChange={set("steps_tried")}
        />
        <TextArea
          label="Store impact"
          isRequired
          rows={2}
          value={form.store_impact}
          onChange={set("store_impact")}
        />
        <TextArea label="Summary for L2" rows={7} value={form.summary} onChange={set("summary")} />
        <TextArea
          label="Recommendation"
          rows={3}
          value={form.recommendation}
          onChange={set("recommendation")}
        />
        <TextInput label="Note to L2" isOptional value={form.note} onChange={set("note")} />
        {missing.length ? (
          <Muted>
            Fill in {missing.join(", ")}. The escalation procedure needs all four before a ticket goes to L2;
            write "none shown" or "not known" when that is the answer.
          </Muted>
        ) : null}
        {send.isError ? <Notice tone="danger" title={errorText(send.error)} /> : null}
        <HStack gap={2} justify="end" wrap="wrap">
          <Button label="Cancel" variant="ghost" onClick={() => onOpenChange(false)} />
          <Button
            type="submit"
            variant="primary"
            label="Send to L2"
            isLoading={send.isPending}
            isDisabled={missing.length > 0}
          />
        </HStack>
      </VStack>
    </Dialog>
  );
}
