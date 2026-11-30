import { Button } from "@astryxdesign/core/Button";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { errorText, useApi } from "@/shared/api/client";
import type { Asset, SampleTicket } from "@/shared/api/types";
import { useRole } from "@/shared/lib/role-context";
import { Notice, Panel } from "@/shared/ui/ui";

// Raise a ticket with the form. A sample ticket of this store only fills the form; nothing runs until Send.
// A sample sent unchanged runs that sample ticket, so it keeps its pack details (priority, category, time
// opened) and the recorded demo can replay it. A sample with any field changed goes in as a new ticket.

const KIND_NAMES: Record<string, string> = {
  plain: "In plain words (written by us, no answer key)",
  demo: "Demo",
  printers: "Printers",
  trick: "Trick tickets",
  pos_offline: "POS offline",
  other: "Other",
};
const NO_DEVICE = "__not_sure__";
// The order of the groups in the dropdown: our plain-language tickets first, then the data pack's.
const KIND_ORDER = ["plain", "demo", "printers", "trick", "pos_offline", "other"];

interface Form {
  subject: string;
  description: string;
  asset_id: string;
  submitted_by: string;
  contact_phone: string;
}

const EMPTY: Form = { subject: "", description: "", asset_id: "", submitted_by: "", contact_phone: "" };

function formOf(sample: SampleTicket): Form {
  return {
    subject: sample.subject,
    description: sample.description,
    asset_id: sample.asset_id,
    submitted_by: sample.submitted_by,
    contact_phone: sample.contact_phone,
  };
}

function sameForm(a: Form, b: Form): boolean {
  return (Object.keys(a) as (keyof Form)[]).every((key) => a[key].trim() === b[key].trim());
}

export function RaiseTicket({ onStarted }: { onStarted: (runId: string) => void }) {
  const api = useApi();
  const { storeId } = useRole();
  const [form, setForm] = useState<Form>(EMPTY);
  const [sampleId, setSampleId] = useState<string | null>(null);
  const assets = useQuery({
    queryKey: ["assets", storeId],
    queryFn: () => api<Asset[]>(`/api/v1/stores/${storeId}/assets`),
  });
  const samples = useQuery({
    queryKey: ["samples", storeId],
    queryFn: () => api<Record<string, SampleTicket[]>>("/api/v1/samples"),
  });
  const allSamples = Object.values(samples.data ?? {}).flat();
  const sample = allSamples.find((s) => s.ticket_id === sampleId) ?? null;
  const unchangedSample = sample !== null && sameForm(form, formOf(sample));

  const start = async (ticketId: string) => {
    const run = await api<{ run_id: string }>(`/api/v1/tickets/${ticketId}/runs`, {
      method: "POST",
      body: JSON.stringify({ mode: "interactive" }),
    });
    onStarted(run.run_id);
  };
  const submit = useMutation({
    mutationFn: async () => {
      if (sample && unchangedSample) {
        await start(sample.ticket_id);
        return;
      }
      const created = await api<{ ticket_id: string }>("/api/v1/tickets", {
        method: "POST",
        body: JSON.stringify({ ...form, store_id: storeId }),
      });
      await start(created.ticket_id);
    },
  });
  const ready = form.subject.trim() !== "" && form.description.trim() !== "";
  const send = (event?: FormEvent) => {
    event?.preventDefault();
    if (ready && !submit.isPending) submit.mutate();
  };
  const pickSample = (id: string | null) => {
    const picked = allSamples.find((s) => s.ticket_id === id) ?? null;
    setSampleId(picked ? picked.ticket_id : null);
    setForm(picked ? formOf(picked) : EMPTY);
    submit.reset();
  };
  const clear = () => {
    setSampleId(null);
    setForm(EMPTY);
    submit.reset();
  };

  const deviceOptions = [
    { value: NO_DEVICE, label: "I am not sure" },
    ...(assets.data ?? []).map((a) => ({
      value: a.asset_id,
      label: `${a.asset_type} · ${a.make} ${a.model}`,
      description: a.asset_id,
    })),
  ];
  if (form.asset_id && !deviceOptions.some((option) => option.value === form.asset_id)) {
    deviceOptions.push({
      value: form.asset_id,
      label: form.asset_id,
      description: "Not in this store's list",
    });
  }
  const rank = (kind: string) => (KIND_ORDER.includes(kind) ? KIND_ORDER.indexOf(kind) : KIND_ORDER.length);
  const sampleOptions = Object.entries(samples.data ?? {})
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([kind, items]) => ({
      type: "section" as const,
      title: KIND_NAMES[kind] ?? kind,
      options: items.map((item) => ({
        value: item.ticket_id,
        label: item.subject,
        description: item.ticket_id,
      })),
    }));
  const touched = sampleId !== null || !sameForm(form, EMPTY);

  return (
    <VStack gap={5}>
      <HStack gap={4} justify="between" align="end" wrap="wrap">
        <VStack gap={1}>
          <Heading level={1}>How can we help?</Heading>
          <Text color="secondary">
            Tell us what is wrong at store {storeId}. The assistant reads your ticket first and asks only what
            it needs.
          </Text>
        </VStack>
        <Selector
          label="Start from a sample ticket"
          description="Fills the form. Nothing runs until you send it."
          placeholder={allSamples.length ? "Pick a sample ticket" : "No sample tickets for this store"}
          hasSearch={allSamples.length > 8}
          hasClear
          isDisabled={allSamples.length === 0}
          isLoading={samples.isLoading}
          width={380}
          options={sampleOptions}
          value={sampleId}
          onChange={pickSample}
        />
      </HStack>
      {samples.isError ? <Notice tone="danger" title={errorText(samples.error)} /> : null}
      <Panel title="Raise a ticket">
        {sample ? (
          <Notice
            tone="info"
            title={`Sample ticket ${sample.ticket_id} is in the form`}
            description={
              unchangedSample
                ? "Send it as it is to run this sample ticket. Change any field and it goes in as a new ticket."
                : "You changed it, so it goes in as a new ticket."
            }
          />
        ) : null}
        <VStack as="form" gap={4} onSubmit={send}>
          <TextInput
            label="What is the problem?"
            isRequired
            placeholder="For example: receipt printer not printing at counter 1"
            value={form.subject}
            onChange={(subject) => setForm({ ...form, subject })}
          />
          <TextArea
            label="Tell us more: what you see, any message, what you tried"
            isRequired
            rows={8}
            value={form.description}
            onChange={(description) => setForm({ ...form, description })}
          />
          <Grid columns={{ minWidth: 220, max: 3 }} gap={3}>
            <Selector
              label="Device"
              isOptional
              options={deviceOptions}
              value={form.asset_id || NO_DEVICE}
              onChange={(value) => setForm({ ...form, asset_id: !value || value === NO_DEVICE ? "" : value })}
            />
            <TextInput
              label="Your name"
              isOptional
              value={form.submitted_by}
              onChange={(submitted_by) => setForm({ ...form, submitted_by })}
            />
            <TextInput
              label="Phone"
              type="tel"
              isOptional
              value={form.contact_phone}
              onChange={(contact_phone) => setForm({ ...form, contact_phone })}
            />
          </Grid>
          {submit.isError ? (
            <Notice
              tone="danger"
              title="We could not send your ticket."
              description={`${errorText(submit.error)} What you typed is still here. You can also call your store's support line.`}
            />
          ) : null}
          <HStack gap={2} wrap="wrap">
            <Button
              type="submit"
              variant="primary"
              label={submit.isPending ? "Sending…" : "Send to support"}
              isLoading={submit.isPending}
              isDisabled={!ready}
            />
            {touched ? (
              <Button label="Clear the form" variant="ghost" isDisabled={submit.isPending} onClick={clear} />
            ) : null}
          </HStack>
        </VStack>
      </Panel>
    </VStack>
  );
}
