import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";

import type { Answer, Screen } from "@/shared/api/types";
import { Muted, Panel, SimulatedTag, Tag } from "@/shared/ui/ui";

// The fix runs only after the store manager's yes, for this one action on this one device.

export function ApprovalCard({
  screen,
  onAnswer,
  busy,
}: {
  screen: Screen;
  onAnswer: (answer: Answer) => void;
  busy: boolean;
}) {
  const card = screen.approval;
  const send = (action: string) => onAnswer({ screen_id: screen.screen_id, action, entries: [] });
  if (!card) return null;
  const expires = card.expires_at ? new Date(card.expires_at).toLocaleTimeString() : "";
  return (
    <Panel title={screen.title} actions={<SimulatedTag />}>
      <MetadataList label={{ position: "start", width: 180 }}>
        <MetadataListItem label="What will happen">
          <Text>{card.what_happens}</Text>
        </MetadataListItem>
        <MetadataListItem label="On which device">
          <Text>
            {card.target_asset_id}, for printer {card.printer_asset_id}
          </Text>
        </MetadataListItem>
        <MetadataListItem label="Why">
          <Text>{card.why}</Text>
        </MetadataListItem>
        <MetadataListItem label="What it interrupts">
          <Text>{card.interrupts}</Text>
        </MetadataListItem>
        <MetadataListItem label="Policy">
          <HStack gap={2} align="center" wrap="wrap">
            <Text>{card.policy_ref}</Text>
            {card.policy_sample ? <Tag tone="simulated" label="Sample record" /> : null}
          </HStack>
        </MetadataListItem>
        <MetadataListItem label="Approval valid until">
          <Text>{expires}</Text>
        </MetadataListItem>
      </MetadataList>
      <HStack gap={2} wrap="wrap">
        <Button label="Approve the fix" variant="primary" isDisabled={busy} onClick={() => send("approve")} />
        <Button label="No, do not run it" isDisabled={busy} onClick={() => send("decline")} />
        <Button label="It works now" isDisabled={busy} onClick={() => send("works_now")} />
        <Button
          label="I need a person"
          variant="ghost"
          isDisabled={busy}
          onClick={() => send("need_person")}
        />
      </HStack>
      <Muted>{screen.assistant_line}</Muted>
    </Panel>
  );
}
