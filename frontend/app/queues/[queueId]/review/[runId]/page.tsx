"use client";

import { useParams } from "next/navigation";
import { ReviewView } from "@/components/review/ReviewView";

export default function ReviewPage() {
  const { queueId, runId } = useParams<{ queueId: string; runId: string }>();
  return <ReviewView key={runId} queueId={queueId} runId={runId} />;
}
