"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { ConfigView } from "@/components/config/ConfigView";

export default function ConfigPage() {
  const { queueId } = useParams<{ queueId: string }>();
  return (
    <AppShell queueId={queueId} tab="config">
      <ConfigView queueId={queueId} />
    </AppShell>
  );
}
