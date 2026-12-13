import { redirect } from "next/navigation";

export default async function QueueIndex({ params }: { params: Promise<{ queueId: string }> }) {
  const { queueId } = await params;
  redirect(`/?queue=${queueId}`);
}
