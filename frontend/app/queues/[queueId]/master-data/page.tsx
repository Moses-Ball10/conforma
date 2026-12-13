"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { MasterDataView } from "@/components/master-data/MasterDataView";

export default function MasterDataPage() {
  const { queueId } = useParams<{ queueId: string }>();
  return (
    <AppShell queueId={queueId} tab="master-data">
      <MasterDataView queueId={queueId} />
    </AppShell>
  );
}
