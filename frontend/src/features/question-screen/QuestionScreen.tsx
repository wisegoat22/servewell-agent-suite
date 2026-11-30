import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { RadioList, RadioListItem } from "@astryxdesign/core/RadioList";
import { TextArea } from "@astryxdesign/core/TextArea";
import { VStack } from "@astryxdesign/core/VStack";
import { useState } from "react";

import type { Answer, AnswerEntry, Screen, ScreenQuestion } from "@/shared/api/types";
import { Muted, Panel } from "@/shared/ui/ui";

import { NOT_SURE, OTHER, toEntry } from "./answers";

// One to three questions. Code writes each one from the data: grounded choices, or an open answer in the store's
// own words. Each has a free-text answer (labelled per question, "Something else" by default) and "I am not sure".

const MAX_TEXT = 1000;

export function QuestionScreen({
  screen,
  onAnswer,
  busy,
}: {
  screen: Screen;
  onAnswer: (answer: Answer) => void;
  busy: boolean;
}) {
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [texts, setTexts] = useState<Record<string, string>>({});
  const entries = screen.questions.map((q) => toEntry(q.id, choices[q.id] ?? "", texts[q.id] ?? ""));
  const complete = entries.every((entry) => entry !== null);

  return (
    <Panel title={screen.title}>
      <VStack gap={5}>
        {screen.questions.map((question) => (
          <ChoiceQuestion
            key={question.id}
            question={question}
            choice={choices[question.id] ?? ""}
            text={texts[question.id] ?? ""}
            onChoice={(value) => setChoices({ ...choices, [question.id]: value })}
            onText={(value) => setTexts({ ...texts, [question.id]: value })}
          />
        ))}
      </VStack>
      <HStack gap={2} wrap="wrap">
        <Button
          label="Send my answers"
          variant="primary"
          isDisabled={!complete || busy}
          onClick={() =>
            onAnswer({
              screen_id: screen.screen_id,
              action: "submit",
              entries: entries.filter((e): e is AnswerEntry => e !== null),
            })
          }
        />
        <Button
          label="It works now"
          isDisabled={busy}
          onClick={() => onAnswer({ screen_id: screen.screen_id, action: "works_now", entries: [] })}
        />
        <Button
          label="I need a person"
          variant="ghost"
          isDisabled={busy}
          onClick={() => onAnswer({ screen_id: screen.screen_id, action: "need_person", entries: [] })}
        />
      </HStack>
      <Muted>{screen.assistant_line}</Muted>
    </Panel>
  );
}

/** One question with its choices, "Something else" with a short text, and "I am not sure". */
export function ChoiceQuestion({
  question,
  choice,
  text,
  onChoice,
  onText,
}: {
  question: ScreenQuestion;
  choice: string;
  text: string;
  onChoice: (value: string) => void;
  onText: (value: string) => void;
}) {
  return (
    <VStack gap={3}>
      <Heading level={3} textWrap="pretty">
        {question.text}
      </Heading>
      <RadioList
        label={question.text}
        isLabelHidden
        value={choice}
        onChange={onChoice}
        htmlName={question.id}
      >
        {question.choices.map((c) => (
          <RadioListItem key={c.id} value={c.id} label={c.label} />
        ))}
        <RadioListItem value={OTHER} label={question.other_label || "Something else"} />
        <RadioListItem value={NOT_SURE} label="I am not sure" />
      </RadioList>
      {choice === OTHER ? (
        <TextArea
          label={`Your answer to: ${question.text}`}
          isLabelHidden
          placeholder={question.other_hint || "Describe what you see"}
          maxLength={MAX_TEXT}
          rows={3}
          value={text}
          onChange={onText}
        />
      ) : null}
    </VStack>
  );
}
