import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Layout, LayoutContent, LayoutHeader } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { TopNav, TopNavHeading } from "@astryxdesign/core/TopNav";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowRight, LifeBuoy, Sparkles } from "lucide-react";
import { motion, useReducedMotion, type Variants } from "motion/react";
import { useEffect, useState, type CSSProperties } from "react";
import { useNavigate } from "react-router";

import { useRole } from "@/shared/lib/role-context";
import { DEFAULT_STORE } from "@/shared/lib/roles";
import { rememberRun } from "@/shared/lib/store-run";

// The front door: one hero, one action. It opens the store manager's page for the demo store.

const MotionStack = motion.create(VStack);
const MotionText = motion.create(Text);

// The demo ticket's real path, from the recorded run of INC-00316.
const JOURNEY = [
  { label: "Ticket received", detail: "Receipt printer PRN-0048-P1 not responding" },
  { label: "Store and device checked", detail: "Peak hours, so P3 becomes P2" },
  { label: "Runbook found", detail: "runbooks/printer-offline.md" },
  { label: "Steps checked against the runbook", detail: "13 of 13 sources found" },
  { label: "Fix approved by the store manager", detail: "Print service restarted (simulated)" },
  { label: "Handed to L1 with a checked note", detail: "L1 confirms the closure" },
];
const STEP_MS = 1100;
const PAUSE_STEPS = 3;

const rise: Variants = {
  hidden: { opacity: 0, y: 18, filter: "blur(6px)" },
  shown: { opacity: 1, y: 0, filter: "blur(0px)", transition: { duration: 0.7, ease: [0.22, 1, 0.36, 1] } },
};
const stagger: Variants = {
  hidden: {},
  shown: { transition: { staggerChildren: 0.12, delayChildren: 0.1 } },
};

export function LandingPage() {
  const navigate = useNavigate();
  const { setIdentity } = useRole();
  const reduce = useReducedMotion() ?? false;

  const start = () => {
    setIdentity({ role: "store_manager", storeId: DEFAULT_STORE });
    rememberRun(DEFAULT_STORE, null);
    void navigate("/store");
  };

  return (
    <Layout
      header={
        <LayoutHeader padding={0}>
          <TopNav
            heading={
              <TopNavHeading
                heading="ServeWell Support Assistant"
                logo={<Icon icon={LifeBuoy} color="accent" size="md" />}
              />
            }
            endContent={<Token size="sm" color="purple" label="Proof of concept" />}
          />
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main" label="Welcome" padding={0}>
          <VStack style={frame} hAlign="center" vAlign="center" padding={6}>
            <Aurora reduce={reduce} />
            <MotionStack
              gap={8}
              hAlign="center"
              maxWidth={760}
              style={above}
              variants={stagger}
              initial={reduce ? false : "hidden"}
              animate="shown"
            >
              <VStack gap={5} hAlign="center">
                <MotionStack variants={rise}>
                  <Token
                    color="blue"
                    icon={<Icon icon={Sparkles} size="sm" />}
                    label="An AI assistant for L1 support"
                  />
                </MotionStack>
                <MotionStack variants={rise}>
                  <Heading level={1} type="display-2" justify="center" textWrap="balance">
                    Store IT help that starts in{" "}
                    <MotionText
                      type="inherit"
                      style={shimmer}
                      animate={reduce ? undefined : { backgroundPosition: ["0% 50%", "100% 50%", "0% 50%"] }}
                      transition={{ duration: 9, ease: "easeInOut", repeat: Infinity }}
                    >
                      about a minute
                    </MotionText>
                  </Heading>
                </MotionStack>
                <MotionStack variants={rise}>
                  <Text type="large" color="secondary" justify="center" textWrap="balance" display="block">
                    Raise a ticket and the assistant asks what it needs, finds the right runbook, guides your
                    team step by step and hands L1 support a checked note. L1 stays in charge of every ticket.
                  </Text>
                </MotionStack>
                <MotionStack variants={rise} gap={3} hAlign="center">
                  <Button
                    label="Raise a ticket"
                    variant="primary"
                    size="lg"
                    elevation="low"
                    onClick={start}
                    endContent={<Icon icon={ArrowRight} size="sm" color="inherit" />}
                  />
                  <Text type="supporting" color="secondary" justify="center" display="block">
                    Opens as store manager for {DEFAULT_STORE}, ServeWell - SG Highway. You can change the
                    role or the store from the top bar.
                  </Text>
                </MotionStack>
              </VStack>
              <MotionStack variants={rise} width="100%" maxWidth={460}>
                <Journey reduce={reduce} />
              </MotionStack>
            </MotionStack>
          </VStack>
        </LayoutContent>
      }
    />
  );
}

/** A small card that ticks through the demo ticket's path, then starts again. */
function Journey({ reduce }: { reduce: boolean }) {
  const total = JOURNEY.length;
  const [tick, setTick] = useState(reduce ? total : 0);
  useEffect(() => {
    if (reduce) return;
    const timer = window.setInterval(() => setTick((t) => (t + 1) % (total + PAUSE_STEPS)), STEP_MS);
    return () => window.clearInterval(timer);
  }, [reduce, total]);
  const done = Math.min(tick, total);

  return (
    <MotionStack
      animate={reduce ? undefined : { y: [0, -6, 0] }}
      transition={{ duration: 6, ease: "easeInOut", repeat: Infinity }}
    >
      <Card elevation="med" padding={4}>
        <VStack gap={3}>
          <HStack justify="between" align="center" gap={2}>
            <Text weight="semibold">A ticket on its way</Text>
            <StatusDot
              variant={done === total ? "success" : "accent"}
              isPulsing={!reduce && done < total}
              label={done === total ? "Done" : "Running"}
            />
          </HStack>
          <ProgressBar label="Progress of the sample ticket" isLabelHidden value={done} max={total} />
          <List density="compact">
            {JOURNEY.map((step, index) => {
              const state = index < done ? "done" : index === done ? "active" : "waiting";
              return (
                <ListItem
                  key={step.label}
                  startContent={
                    <StatusDot
                      variant={state === "done" ? "success" : state === "active" ? "accent" : "neutral"}
                      isPulsing={!reduce && state === "active"}
                      label={state === "done" ? "Done" : state === "active" ? "In progress" : "Waiting"}
                    />
                  }
                  label={
                    <Text weight="medium" color={state === "waiting" ? "secondary" : "primary"}>
                      {step.label}
                    </Text>
                  }
                  description={step.detail}
                />
              );
            })}
          </List>
        </VStack>
      </Card>
    </MotionStack>
  );
}

/** Three soft colour glows drifting slowly behind the hero, with a faint dot grid. */
function Aurora({ reduce }: { reduce: boolean }) {
  const glows = [
    { color: "var(--color-data-categorical-blue)", at: { top: "-10%", left: "8%" }, path: [0, 60, -30, 0] },
    { color: "var(--color-data-categorical-purple)", at: { top: "20%", right: "4%" }, path: [0, -50, 40, 0] },
    {
      color: "var(--color-data-categorical-teal)",
      at: { bottom: "-14%", left: "30%" },
      path: [0, 40, -60, 0],
    },
  ];
  return (
    <VStack style={backdrop} aria-hidden="true">
      <VStack style={dots} />
      {glows.map((glow, index) => (
        <MotionStack
          key={glow.color}
          style={{
            ...blob,
            ...glow.at,
            background: `radial-gradient(circle, ${glow.color}, transparent 65%)`,
          }}
          animate={
            reduce ? undefined : { x: glow.path, y: glow.path.map((v) => -v / 2), scale: [1, 1.12, 0.94, 1] }
          }
          transition={{ duration: 22 + index * 5, ease: "easeInOut", repeat: Infinity }}
        />
      ))}
    </VStack>
  );
}

const frame: CSSProperties = {
  position: "relative",
  minHeight: "100%",
  overflow: "hidden",
  isolation: "isolate",
};
const above: CSSProperties = { position: "relative", zIndex: 1 };
const backdrop: CSSProperties = { position: "absolute", inset: 0, zIndex: 0, pointerEvents: "none" };
const blob: CSSProperties = {
  position: "absolute",
  width: "46vmax",
  height: "46vmax",
  opacity: 0.22,
  filter: "blur(60px)",
  borderRadius: "var(--radius-full)",
};
const dots: CSSProperties = {
  position: "absolute",
  inset: 0,
  backgroundImage: "radial-gradient(var(--color-border-emphasized) 1px, transparent 1px)",
  backgroundSize: "var(--spacing-6) var(--spacing-6)",
  maskImage: "radial-gradient(ellipse at center, black 20%, transparent 70%)",
  WebkitMaskImage: "radial-gradient(ellipse at center, black 20%, transparent 70%)",
  opacity: 0.6,
};
const shimmer: CSSProperties = {
  backgroundImage:
    "linear-gradient(90deg, var(--color-data-categorical-blue), var(--color-data-categorical-purple), var(--color-data-categorical-teal), var(--color-data-categorical-blue))",
  backgroundSize: "300% 100%",
  backgroundClip: "text",
  WebkitBackgroundClip: "text",
  color: "transparent",
};
