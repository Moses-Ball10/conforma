"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { QueueSettingsView } from "@/components/config/QueueSettingsView";

export default function QueueSettingsPage() {
  const { queueId } = useParams<{ queueId: string }>();
  return (
    <AppShell queueId={queueId} tab="settings">
      <QueueSettingsView queueId={queueId} />
    </AppShell>
  );
}
