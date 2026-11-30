import type { Pipeline, Variant } from "@/api/api.generated";

// Camera sources (/dev/video*, rtsp://, gige://) are live: they cannot be
// looped, so time-limited (max_runtime > 0) runs are rejected for them.
export const variantHasCameraInput = (
  variant: Variant | null | undefined,
): boolean => {
  if (!variant) return false;

  const nodes =
    variant.pipeline_graph?.nodes || variant.pipeline_graph_simple?.nodes || [];
  return nodes.some((node) => {
    if (node.type === "source") {
      const sourceType = node.data?.source || "";
      return (
        sourceType.startsWith("/dev/") ||
        sourceType.startsWith("rtsp://") ||
        sourceType.startsWith("gige://")
      );
    }
    return false;
  });
};

export const containsCameraInputInPipeline = (
  pipeline: Pipeline,
  variantId: string,
): boolean =>
  variantHasCameraInput(pipeline.variants.find((v) => v.id === variantId));
