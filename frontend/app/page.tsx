"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AppShell, LAST_QUEUE_KEY } from "@/components/AppShell";
import { InboxView } from "@/components/inbox/InboxView";
import { api } from "@/lib/api";

function InboxPage() {
  const params = useSearchParams();
  const router = useRouter();
  const queueId = params.get("queue");

  useEffect(() => {
    if (queueId) return;
    api
      .queues()
      .then((qs) => {
        if (!qs.length) return;
        const last = localStorage.getItem(LAST_QUEUE_KEY);
        const target = qs.find((q) => q.id === last) ?? qs[0];
        router.replace(`/?queue=${target.id}`);
      })
      .catch(() => undefined);
  }, [queueId, router]);

  return (
    <AppShell queueId={queueId} tab="documents">
      <InboxView queueId={queueId} />
    </AppShell>
  );
}

export default function Page() {
  return (
    <Suspense fallback={null}>
      <InboxPage />
    </Suspense>
  );
}
