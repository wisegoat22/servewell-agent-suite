import { Button } from "@astryxdesign/core/Button";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { useState } from "react";

import { ChoiceQuestion } from "@/features/question-screen/QuestionScreen";
import { toEntry } from "@/features/question-screen/answers";
import type { Answer, AnswerEntry, Screen } from "@/shared/api/types";
import { Muted, Panel, Tag } from "@/shared/ui/ui";

// One guided step at a time, with the step number, the lines from the runbook and a link to their sources.

const MotionStack = motion.create(VStack);

export function StepScreen({
  screen,
  onAnswer,
  busy,
}: {
  screen: Screen;
  onAnswer: (answer: Answer) => void;
  busy: boolean;
}) {
  const [choice, setChoice] = useState("");
  const [text, setText] = useState("");
  const reduce = useReducedMotion();
  const question = screen.questions[0];
  const entry = question ? toEntry(question.id, choice, text) : null;
  const send = (action: string, entries: AnswerEntry[] = []) =>
    onAnswer({ screen_id: screen.screen_id, action, entries });
  const sources = screen.lines.flatMap((line) => line.sources);

  return (
    <AnimatePresence mode="wait">
      <MotionStack
        key={screen.screen_id}
        initial={reduce ? false : { opacity: 0, x: 24 }}
        animate={{ opacity: 1, x: 0 }}
        exit={reduce ? { opacity: 0 } : { opacity: 0, x: -24 }}
        transition={{ duration: 0.22 }}
      >
        <Panel
          title={screen.title}
          actions={
            <Tag tone="info" label={`Step ${screen.step_number} of about ${screen.steps_total_estimate}`} />
          }
        >
          <List listStyle="decimal" density="compact">
            {screen.lines.map((line, index) => (
              <ListItem
                key={index}
                label={<Text>{line.text}</Text>}
                endContent={line.already_tried ? <Tag label="Already tried" /> : undefined}
              />
            ))}
          </List>
          {question ? (
            <ChoiceQuestion
              question={question}
              choice={choice}
              text={text}
              onChoice={setChoice}
              onText={setText}
            />
          ) : null}
          <HStack gap={2} wrap="wrap">
            {question ? (
              <Button
                label="Next"
                variant="primary"
                isDisabled={!entry || busy}
                onClick={() => entry && send("submit", [entry])}
              />
            ) : (
              <Button label="Done, next" variant="primary" isDisabled={busy} onClick={() => send("done")} />
            )}
            <Button label="It works now" isDisabled={busy} onClick={() => send("works_now")} />
            <Button label="I cannot do this" isDisabled={busy} onClick={() => send("cannot_do")} />
            <Button
              label="I need a person"
              variant="ghost"
              isDisabled={busy}
              onClick={() => send("need_person")}
            />
          </HStack>
          {sources.length ? (
            <Collapsible
              defaultIsOpen={false}
              chevronPosition="start"
              trigger={<Text weight="medium">Where do these steps come from?</Text>}
            >
              <List density="compact" hasDividers>
                {sources.map((source, index) => (
                  <ListItem
                    key={index}
                    label={source.doc_id}
                    description={`${source.heading_path}: “${source.quote}”`}
                  />
                ))}
              </List>
            </Collapsible>
          ) : null}
          <Muted>{screen.assistant_line}</Muted>
        </Panel>
      </MotionStack>
    </AnimatePresence>
  );
}
