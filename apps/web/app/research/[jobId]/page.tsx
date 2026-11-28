import ResearchView from "@/components/ResearchView";

export default async function ResearchPage({
  params,
}: {
  params: Promise<{ jobId: string }>;
}) {
  const { jobId } = await params;
  return <ResearchView jobId={jobId} />;
}
