import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Markdown } from "@astryxdesign/core/Markdown";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { Component, type ErrorInfo, type ReactNode } from "react";

// Small pieces the pages share, all built from Astryx components.

export type Tone = "neutral" | "success" | "warning" | "danger" | "info" | "simulated";

const TOKEN_COLOR = {
  neutral: "default",
  success: "green",
  warning: "orange",
  danger: "red",
  info: "blue",
  simulated: "purple",
} as const;

const BANNER_STATUS = {
  info: "info",
  success: "success",
  warning: "warning",
  danger: "error",
} as const;

/** A short status label, such as a ticket id, a priority or "Checked". */
export function Tag({ tone = "neutral", label }: { tone?: Tone; label: string }) {
  return <Token size="sm" color={TOKEN_COLOR[tone]} label={label} />;
}

export function SimulatedTag() {
  return <Tag tone="simulated" label="Simulated" />;
}

export function PlaceholderTag() {
  return <Tag tone="warning" label="Placeholder" />;
}

/** A message across the top of a page or a panel. */
export function Notice({
  tone = "info",
  title,
  description,
  children,
}: {
  tone?: keyof typeof BANNER_STATUS;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <Banner status={BANNER_STATUS[tone]} title={title} description={description} collapsible={false}>
      {children}
    </Banner>
  );
}

export function Loading({ label }: { label: string }) {
  return (
    <HStack gap={2} align="center" role="status" aria-live="polite">
      <Spinner size="sm" aria-label={label} />
      <Text color="secondary">{label}</Text>
    </HStack>
  );
}

export function Empty({ children, description }: { children: string; description?: string }) {
  return <EmptyState title={children} description={description} isCompact />;
}

/** A card with a title row: the title on the start side, actions or tags on the end side. */
export function Panel({
  title,
  actions,
  children,
  headingLevel = 2,
}: {
  title?: string;
  actions?: ReactNode;
  children: ReactNode;
  headingLevel?: 2 | 3;
}) {
  return (
    <Card>
      <VStack gap={3}>
        {title || actions ? (
          <HStack gap={2} justify="between" align="center" wrap="wrap">
            {title ? (
              <Heading level={headingLevel} textWrap="balance">
                {title}
              </Heading>
            ) : null}
            {actions ? (
              <HStack gap={2} align="center" wrap="wrap">
                {actions}
              </HStack>
            ) : null}
          </HStack>
        ) : null}
        {children}
      </VStack>
    </Card>
  );
}

/** A text the assistant wrote, in Markdown: short paragraphs, bullet lists and bold labels. Plain text reads as
    before, so older texts look the same. The default spacing keeps a clear gap between paragraphs; the compact
    one left 4px, so two paragraphs read as one. */
export function RichText({ children, inline = false }: { children: string; inline?: boolean }) {
  return (
    <Markdown density="default" display={inline ? "inline" : "block"} contentWidth="100%">
      {children}
    </Markdown>
  );
}

/** Plain body text in the secondary colour, for the assistant line and short notes. */
export function Muted({ children }: { children: ReactNode }) {
  return (
    <Text as="p" display="block" color="secondary">
      {children}
    </Text>
  );
}

interface BoundaryState {
  failed: boolean;
}

export class ErrorBoundary extends Component<{ children: ReactNode }, BoundaryState> {
  state: BoundaryState = { failed: false };

  static getDerivedStateFromError(): BoundaryState {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Screen error", error, info.componentStack);
  }

  render() {
    if (this.state.failed) {
      return (
        <Panel title="Something went wrong on this screen">
          <Muted>Your ticket is saved. Go back and open it again.</Muted>
          <HStack>
            <Button label="Back to the start" href="/" variant="secondary" />
          </HStack>
        </Panel>
      );
    }
    return this.props.children;
  }
}
