import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Divider } from "@astryxdesign/core/Divider";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";

import type { StepEvent } from "@/shared/api/types";
import { statusTone, words } from "@/shared/lib/format";
import { Empty, Tag } from "@/shared/ui/ui";

// Every step of a run, grouped by loop: complete the ticket, work out what to do, do it with the store, the end.

const GROUPS = ["Complete the ticket", "Work out what to do", "Do it with the store", "The end"];
const MotionStack = motion.create(VStack);

export function Timeline({ steps, showCosts }: { steps: StepEvent[]; showCosts: boolean }) {
  const reduce = useReducedMotion();
  if (steps.length === 0) return <Empty>No steps yet.</Empty>;
  const known = new Set(GROUPS);
  const groups = [...GROUPS, ...new Set(steps.map((s) => s.group).filter((g) => !known.has(g)))];
  return (
    <VStack gap={4}>
      {groups.map((group) => {
        const items = steps.filter((s) => s.group === group);
        if (items.length === 0) return null;
        return (
          <VStack key={group} gap={1}>
            <Heading level={3}>{group}</Heading>
            <AnimatePresence initial={false}>
              {items.map((step) => (
                <MotionStack
                  key={step.seq}
                  initial={reduce ? false : { opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                >
                  <StepRow step={step} showCosts={showCosts} />
                </MotionStack>
              ))}
            </AnimatePresence>
            <Divider />
          </VStack>
        );
      })}
    </VStack>
  );
}

function StepRow({ step, showCosts }: { step: StepEvent; showCosts: boolean }) {
  const timing = [
    step.duration_ms != null ? `${(step.duration_ms / 1000).toFixed(1)} s` : "",
    showCosts && step.cost_usd ? `$${step.cost_usd.toFixed(4)}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const head = (
    <HStack gap={2} align="center" wrap="wrap" paddingBlock={1}>
      <Tag tone={statusTone(step.status)} label={words(step.status)} />
      <Text weight="semibold">{words(step.step)}</Text>
      <Text color="secondary">{step.summary}</Text>
      {timing ? (
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {timing}
        </Text>
      ) : null}
    </HStack>
  );
  if (!step.detail || Object.keys(step.detail).length === 0) return head;
  return (
    <Collapsible defaultIsOpen={false} trigger={head}>
      <CodeBlock
        code={JSON.stringify(step.detail, null, 2)}
        language="json"
        width="100%"
        isWrapped
        maxHeight={360}
      />
    </Collapsible>
  );
}
