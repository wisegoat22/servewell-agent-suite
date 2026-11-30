import { Tab, TabList } from "@astryxdesign/core/TabList";
import { VStack } from "@astryxdesign/core/VStack";
import { useState } from "react";

import { Governance } from "@/features/review/Governance";
import { RunTimeline } from "@/features/review/RunTimeline";
import { Scorecards } from "@/features/review/Scorecards";
import { Stats } from "@/features/review/Stats";
import { TestTicket } from "@/features/review/TestTicket";

type TabId = "test" | "timeline" | "scorecard" | "stats" | "governance";

const TABS: { id: TabId; label: string }[] = [
  { id: "test", label: "Test a ticket" },
  { id: "timeline", label: "Timeline" },
  { id: "scorecard", label: "Scorecard" },
  { id: "stats", label: "Stats" },
  { id: "governance", label: "Governance" },
];

export function ReviewPage() {
  const [tab, setTab] = useState<TabId>("test");
  return (
    <VStack gap={4}>
      <TabList value={tab} onChange={(value) => setTab(value as TabId)} hasDivider>
        {TABS.map((item) => (
          <Tab key={item.id} value={item.id} label={item.label} />
        ))}
      </TabList>
      {tab === "test" ? <TestTicket /> : null}
      {tab === "timeline" ? <RunTimeline /> : null}
      {tab === "scorecard" ? <Scorecards /> : null}
      {tab === "stats" ? <Stats /> : null}
      {tab === "governance" ? <Governance /> : null}
    </VStack>
  );
}
