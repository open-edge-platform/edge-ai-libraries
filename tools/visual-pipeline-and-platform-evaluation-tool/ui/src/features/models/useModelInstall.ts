import { useCallback, useRef, useState } from "react";
import {
  api,
  type ModelDownloadJobResponse,
  useLazyGetModelDownloadJobStatusQuery,
  useStartModelDownloadMutation,
} from "@/api/api.generated.ts";
import { useAsyncJob } from "@/hooks/useAsyncJob";
import { useAppDispatch } from "@/store/hooks";
import { toast } from "sonner";
import {
  handleApiError,
  handleAsyncJobError,
  isAsyncJobError,
} from "@/lib/apiUtils.ts";
import { formatErrorMessage } from "@/lib/utils.ts";

// Per-model messages from a rejected (e.g. 409) download request.
const getRejectionMessages = (error: unknown): string[] => {
  const jobs = (error as { data?: Partial<ModelDownloadJobResponse> } | null)
    ?.data?.jobs;
  if (!jobs || typeof jobs !== "object") return [];
  return Object.entries(jobs)
    .filter(([, job]) => Boolean(job?.message))
    .map(([name, job]) => `${name}: ${job.message}`);
};

export const useModelInstall = () => {
  const dispatch = useAppDispatch();
  const { execute: runInstallation } = useAsyncJob({
    asyncJobHook: useStartModelDownloadMutation,
    multiple: true,
    pollingInterval: 2000,
    statusCheckHook: useLazyGetModelDownloadJobStatusQuery,
    onJobComplete: useCallback(() => {
      dispatch(api.util.invalidateTags(["models"]));
    }, [dispatch]),
  });

  const [pendingDownloads, setPendingDownloads] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  // Updated synchronously, so a second click in the same tick is ignored.
  const inFlightRef = useRef<Set<string>>(new Set());

  const installModels = useCallback(
    async (requestedNames: readonly string[]) => {
      const names = requestedNames.filter(
        (name) => !inFlightRef.current.has(name),
      );
      if (names.length === 0) return;
      for (const n of names) inFlightRef.current.add(n);

      setPendingDownloads((prev) => {
        const next = new Set(prev);
        for (const n of names) next.add(n);
        return next;
      });

      try {
        const result = await runInstallation({
          modelDownloadRequest: { names: [...names] },
        });

        if (result.completed.length > 0) {
          toast.success(
            result.completed.length === 1
              ? "Model installed successfully."
              : `${result.completed.length} models installed successfully.`,
          );
        }

        if (result.failed.length > 0 || result.rejected.length > 0) {
          const messages = [
            ...result.rejected.map((r) => `${r.name}: ${r.message}`),
            ...result.failed.map(
              (f) => `${f.model_name}: ${formatErrorMessage(f.details)}`,
            ),
          ];
          toast.error(
            messages.length === 1 ? messages[0] : messages.join("\n"),
          );
        }
      } catch (error) {
        const rejections = getRejectionMessages(error);
        if (isAsyncJobError(error)) {
          handleAsyncJobError(error, "Model installation");
        } else if (rejections.length > 0) {
          toast.error("Failed to install model", {
            description: rejections.join("\n"),
          });
        } else {
          handleApiError(error, "Failed to install model");
        }
        console.error("Failed to install model:", error);
      } finally {
        for (const n of names) inFlightRef.current.delete(n);
        setPendingDownloads((prev) => {
          const next = new Set(prev);
          for (const n of names) next.delete(n);
          return next;
        });
      }
    },
    [runInstallation],
  );

  const installModel = useCallback(
    async (name: string) => {
      await installModels([name]);
    },
    [installModels],
  );

  const isPending = useCallback(
    (name: string | null | undefined) =>
      typeof name === "string" && pendingDownloads.has(name),
    [pendingDownloads],
  );

  return {
    pendingDownloads,
    installModels,
    installModel,
    isPending,
  };
};
