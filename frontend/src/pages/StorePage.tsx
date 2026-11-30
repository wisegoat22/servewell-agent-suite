import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";

import { ApprovalCard } from "@/features/approval/ApprovalCard";
import { StepScreen } from "@/features/guided-session/StepScreen";
import { QuestionScreen } from "@/features/question-screen/QuestionScreen";
import { RaiseTicket } from "@/features/raise-ticket/RaiseTicket";
import { ApiError, errorText, useApi } from "@/shared/api/client";
import { useRunEvents } from "@/shared/api/sse";
import { useRole } from "@/shared/lib/role-context";
import { rememberRun, storedRun } from "@/shared/lib/store-run";
import type { Answer, RunView, Screen, ScreenView, StoreMessage } from "@/shared/api/types";
import { Loading, Muted, Notice, Panel, RichText, Tag } from "@/shared/ui/ui";

const ASSISTANT_LINE =
  "This comes from the AI assistant of L1 support. You can ask for an L1 person at any time.";

const FROM = {
  assistant: "From the assistant",
  l1: "From L1 support",
  l2: "From L2 support",
} as const;

export function StorePage() {
  const { storeId } = useRole();
  return <StoreRuns key={storeId} storeId={storeId} />;
}

// The run a store manager follows is remembered per store, so switching stores never shows another store's run.
function StoreRuns({ storeId }: { storeId: string }) {
  const [runId, setRunId] = useState<string | null>(() => storedRun(storeId));
  const remember = (id: string | null) => {
    setRunId(id);
    rememberRun(storeId, id);
  };
  return runId ? (
    <FollowRun runId={runId} onNew={() => remember(null)} />
  ) : (
    <RaiseTicket onStarted={remember} />
  );
}

function FollowRun({ runId, onNew }: { runId: string; onNew: () => void }) {
  const api = useApi();
  const client = useQueryClient();
  const run = useQuery({
    queryKey: ["store-run", runId],
    queryFn: () => api<RunView>(`/api/v1/runs/${runId}`),
    refetchInterval: (query) => (query.state.data?.status === "running" ? 2000 : 6000),
  });
  const screen = useQuery({
    queryKey: ["store-screen", runId],
    queryFn: () => api<ScreenView>(`/api/v1/runs/${runId}/screen`),
    refetchInterval: (query) => (query.state.data?.run_status === "running" ? 2000 : 6000),
  });
  const refresh = useCallback(() => {
    void client.invalidateQueries({ queryKey: ["store-run", runId] });
    void client.invalidateQueries({ queryKey: ["store-screen", runId] });
  }, [client, runId]);
  useRunEvents(runId, refresh);

  const answer = useMutation({
    mutationFn: (body: Answer) =>
      api(`/api/v1/runs/${runId}/answer`, { method: "POST", body: JSON.stringify(body) }),
    onSettled: refresh,
  });
  const post = useMutation({
    mutationFn: (path: "retry" | "send-to-l1") => api(`/api/v1/runs/${runId}/${path}`, { method: "POST" }),
    onSettled: refresh,
  });

  if (
    run.isError &&
    run.error instanceof ApiError &&
    (run.error.status === 404 || run.error.status === 403)
  ) {
    return (
      <Panel title="We could not find that ticket">
        <HStack>
          <Button label="Raise a new ticket" variant="primary" onClick={onNew} />
        </HStack>
      </Panel>
    );
  }
  const view = run.data;
  const current = screen.data?.screen ?? null;
  const busy = answer.isPending || post.isPending;
  const retry = view?.retry_state ?? {};
  const waitingRetry = view?.status === "running" && Boolean(retry.next_attempt_at);

  return (
    <VStack gap={4} maxWidth={760} width="100%" style={centred}>
      <HStack gap={2} align="center" justify="between" wrap="wrap">
        <HStack gap={2} align="center" wrap="wrap">
          <Heading level={1}>Your ticket</Heading>
          {view ? <Tag label={view.ticket_id} /> : null}
          {view?.llm_mode === "replay" ? <Tag tone="warning" label="Replay of a recorded run" /> : null}
        </HStack>
        <Button label="Raise another ticket" variant="ghost" onClick={onNew} />
      </HStack>
      {answer.isError ? <Notice tone="warning" title={errorText(answer.error)} /> : null}
      {post.isError ? <Notice tone="warning" title={errorText(post.error)} /> : null}
      <LatestMessage messages={view?.store_messages ?? []} />
      {waitingRetry ? (
        <Notice
          tone="warning"
          title="The assistant is taking longer than usual"
          description={`It tries again at ${new Date(retry.next_attempt_at ?? "").toLocaleTimeString()} (attempt ${retry.next_attempt} of ${retry.of_attempts}).`}
        >
          <HStack>
            <Button label="Send to L1 now" isDisabled={busy} onClick={() => post.mutate("send-to-l1")} />
          </HStack>
        </Notice>
      ) : null}
      {current ? (
        <ScreenFor
          screen={current}
          busy={busy}
          onAnswer={(body) => answer.mutate(body)}
          onPost={(path) => post.mutate(path)}
        />
      ) : (
        <Progress view={view} />
      )}
    </VStack>
  );
}

/** Only the newest message, titled by who sent it. Each message already says where things stand, and the
    closing one sums up the whole ticket, so older messages would repeat it. L1 sees the full history. */
export function LatestMessage({ messages }: { messages: StoreMessage[] }) {
  const latest = messages[messages.length - 1];
  if (!latest) return null;
  return (
    <Panel title={FROM[latest.author]} headingLevel={2}>
      <VStack gap={2}>
        <RichText>{latest.text}</RichText>
        {latest.author === "assistant" ? <Muted>{ASSISTANT_LINE}</Muted> : null}
      </VStack>
    </Panel>
  );
}

function ScreenFor({
  screen,
  busy,
  onAnswer,
  onPost,
}: {
  screen: Screen;
  busy: boolean;
  onAnswer: (a: Answer) => void;
  onPost: (p: "retry" | "send-to-l1") => void;
}) {
  if (screen.kind === "question") return <QuestionScreen screen={screen} onAnswer={onAnswer} busy={busy} />;
  if (screen.kind === "steps") return <StepScreen screen={screen} onAnswer={onAnswer} busy={busy} />;
  if (screen.kind === "approval") return <ApprovalCard screen={screen} onAnswer={onAnswer} busy={busy} />;
  if (screen.kind === "no_runbook" || screen.kind === "unavailable") {
    return (
      <Panel title={screen.title}>
        <VStack gap={2}>
          {screen.lines.map((line, i) => (
            <Text key={i} as="p" display="block">
              {line.text}
            </Text>
          ))}
        </VStack>
        <HStack gap={2} wrap="wrap">
          <Button
            label="Send to L1 support"
            variant="primary"
            isDisabled={busy}
            onClick={() => onAnswer({ screen_id: screen.screen_id, action: "send_to_l1", entries: [] })}
          />
          {screen.kind === "unavailable" ? (
            <Button label="Try again" isDisabled={busy} onClick={() => onPost("retry")} />
          ) : null}
        </HStack>
        {screen.kind === "no_runbook" ? <Muted>{screen.assistant_line}</Muted> : null}
      </Panel>
    );
  }
  return null;
}

function Progress({ view }: { view: RunView | undefined }) {
  if (!view) return <Loading label="Loading your ticket" />;
  if (view.status === "running") {
    return (
      <Panel title="Working on your ticket">
        <List density="compact">
          {view.progress.map((step) => (
            <ListItem key={step} label={step} startContent={<StatusDot variant="success" label="Done" />} />
          ))}
        </List>
        <Loading label="One moment" />
      </Panel>
    );
  }
  if (view.status === "completed") {
    return <Notice tone="success" title="This ticket is closed. Thank you." />;
  }
  if (view.status === "waiting_l1" || view.status === "waiting_l2" || view.l1_acted) {
    return <Notice tone="info" title="Your ticket is with L1 support. They will get back to you." />;
  }
  if (view.status === "assistant_unavailable" || view.status === "failed") {
    return (
      <Notice
        tone="warning"
        title="The assistant is not working right now. Your ticket is saved and L1 support has it."
      />
    );
  }
  return <Loading label="Loading" />;
}

const centred = { marginInline: "auto" } as const;
