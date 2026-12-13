"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { StatsView } from "@/components/stats/StatsView";

export default function StatsPage() {
  const { queueId } = useParams<{ queueId: string }>();
  return (
    <AppShell queueId={queueId} tab="stats">
      <StatsView queueId={queueId} />
    </AppShell>
  );
}
