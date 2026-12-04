import { useNavigate, useParams, useSearchParams } from "react-router";
import {
  useConvertSimpleToAdvancedMutation,
  useGetPerformanceJobStatusQuery,
  useGetPipelineQuery,
  useGetVideosQuery,
  useLazyGetPerformanceJobStatusQuery,
  useRunPerformanceTestMutation,
  useStopPerformanceTestJobMutation,
  useUpdateVariantMutation,
} from "@/api/api.generated";
import { PipelineVariantSelect } from "@/features/pipelines/PipelineVariantSelect";
import {
  type Edge as ReactFlowEdge,
  type Node as ReactFlowNode,
  type Viewport,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import PipelineEditorCanvas, {
  type PipelineEditorHandle,
} from "@/features/pipeline-editor/PipelineEditor.tsx";
import { useUndoRedo } from "@/hooks/useUndoRedo";
import { useDismissOnOutsidePointerDown } from "@/hooks/useDismissOnOutsidePointerDown";
import { useAsyncJob } from "@/hooks/useAsyncJob";
import { useActiveJobSync } from "@/hooks/useActiveJobSync";
import NodeDataPanel from "@/features/pipeline-editor/NodeDataPanel.tsx";
import RunPipelineButton from "@/features/pipeline-editor/RunPerformanceTestButton.tsx";
import StopPipelineButton from "@/features/pipeline-editor/StopPipelineButton.tsx";
import PerformanceTestPanel from "@/features/pipeline-editor/PerformanceTestPanel.tsx";
import TimeseriesOutputPanel from "@/features/pipeline-editor/TimeseriesOutputPanel.tsx";
import {
  clearEditorRunJob,
  loadEditorRunJob,
  saveEditorRunJob,
  type EditorRunJob,
} from "@/features/pipeline-editor/editorRunJob.ts";
import { aggregateLatencyTracerMetrics } from "@/hooks/useFrozenMetrics";
import { toast } from "@/lib/toast";
import ViewModeSwitcher from "@/features/pipeline-editor/ViewModeSwitcher.tsx";
import { PipelineActionsMenu } from "@/features/pipeline-editor/PipelineActionsMenu";
import {
  handleApiError,
  handleAsyncJobError,
  isApiError,
  isAsyncJobError,
} from "@/lib/apiUtils";
import {
  hasFileMetadataPublisher,
  hasMetadataPublisher,
} from "@/lib/pipelineUtils";
import type {
  Node as GraphNode,
  OutputMode,
  PerformanceJobStatus,
  PipelineGraph,
} from "@/api/api.generated";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { BackButton } from "@/components/shared/BackButton";
import {
  Braces,
  Eye,
  Film,
  Infinity as InfinityIcon,
  Pin,
  Redo2,
  Save,
  SlidersHorizontal,
  Timer,
  Undo2,
} from "lucide-react";
import { CpuCorePinningDialog } from "@/features/pipeline-editor/CpuCorePinningDialog.tsx";
import { PipelineName } from "@/features/pipelines/PipelineName.tsx";
import { NavigationGuard } from "@/components/shared/NavigationGuard";
import { PipelineModelsRequiredDialog } from "@/features/models/PipelineModelsRequiredDialog.tsx";
import { extractModelNamesFromNodes } from "@/features/models/modelNames.ts";
import { useRequiredModelsStatus } from "@/features/models/useRequiredModelsStatus.ts";
import { useRequiredVideosStatus } from "@/features/videos/useRequiredVideosStatus.ts";
type UrlParams = {
  id: string;
  variant: string;
};

// Helper function to detect if nodes contain camera input
const containsCameraInput = (nodes: ReactFlowNode[]): boolean => {
  return nodes.some((node) => {
    if (node.type === "source") {
      const sourceType = (node.data as { source?: string })?.source || "";
      // Check if it's a camera: /dev/video*, rtsp:// or gige://
      return (
        sourceType.startsWith("/dev/") ||
        sourceType.startsWith("rtsp://") ||
        sourceType.startsWith("gige://")
      );
    }
    return false;
  });
};

// Returns null for nodes that do not read an input video.
const getInputVideoName = (node: {
  type?: string;
  data?: unknown;
}): string | null => {
  const data = (node.data ?? {}) as Record<string, unknown>;
  if (node.type === "source") {
    if (String(data.kind ?? "").toLowerCase() !== "video") return null;
    return String(data.source ?? data.location ?? "").trim();
  }
  if (node.type === "filesrc") {
    return String(data.location ?? "").trim();
  }
  return null;
};

// An empty name means no input video is selected.
const findMissingInputVideos = (
  nodes: ReactFlowNode[],
  availableVideos: Set<string>,
): string[] =>
  nodes.flatMap((node) => {
    const name = getInputVideoName(node);
    if (name === null) return [];
    return name.startsWith("/") || availableVideos.has(name) ? [] : [name];
  });

const normalizeSourceNodeData = (
  node: ReactFlowNode,
): { [key: string]: string } => {
  const rawData = (node.data ?? {}) as Record<string, unknown>;
  const normalizedData: Record<string, unknown> = { ...rawData };

  if (node.type === "source") {
    const normalizedKind = String(rawData.kind ?? "").toLowerCase();
    if (
      normalizedKind === "camera" ||
      normalizedKind === "video" ||
      normalizedKind === "image_set"
    ) {
      normalizedData.kind = normalizedKind;
    }

    const sourceValue = String(rawData.source ?? rawData.location ?? "").trim();

    if (sourceValue.length > 0) {
      normalizedData.source = sourceValue;
      normalizedData.location = sourceValue;
    }
  }

  return normalizedData as { [key: string]: string };
};

const toGraphNodes = (nodes: ReactFlowNode[]): GraphNode[] =>
  nodes.map((node) => ({
    id: node.id,
    type: node.type ?? "",
    data: normalizeSourceNodeData(node),
  }));

const buildGraphData = (
  nodes: ReactFlowNode[],
  edges: ReactFlowEdge[],
  cpuPinning: number[] = [],
): PipelineGraph => ({
  cpu_pinning: cpuPinning,
  nodes: toGraphNodes(nodes),
  edges: edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
  })),
});

export const Pipelines = () => {
  const DEFAULT_LOOPING_RUNTIME_SECONDS = 60;
  const { id, variant } = useParams<UrlParams>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const source = searchParams.get("source");
  const [currentViewport, setCurrentViewport] = useState<Viewport | undefined>(
    undefined,
  );
  const [editorKey, setEditorKey] = useState(0);
  const [shouldFitView, setShouldFitView] = useState(false);
  const [videoOutputEnabled, setVideoOutputEnabled] = useState(true);
  const [livePreviewEnabled, setLivePreviewEnabled] = useState(false);
  const [latencyMetricsEnabled, setLatencyMetricsEnabled] = useState(false);
  const [metadataEnabled, setMetadataEnabled] = useState(false);
  const [loopingEnabled, setLoopingEnabled] = useState(false);
  const [loopingRuntimeSeconds, setLoopingRuntimeSeconds] = useState(
    DEFAULT_LOOPING_RUNTIME_SECONDS,
  );
  const [loopingRuntimeInput, setLoopingRuntimeInput] = useState(
    String(DEFAULT_LOOPING_RUNTIME_SECONDS),
  );
  const [streams, setStreams] = useState(1);
  const [streamsInput, setStreamsInput] = useState("1");
  const [isSimpleMode, setIsSimpleMode] = useState(true);
  const [pinnedCpuCores, setPinnedCpuCores] = useState<number[]>([]);
  const [cpuPinningDialogOpen, setCpuPinningDialogOpen] = useState(false);
  const [isTransitioning, setIsTransitioning] = useState(false);
  const [completedVideoPath, setCompletedVideoPath] = useState<string | null>(
    null,
  );
  const [showDetailsPanel, setShowDetailsPanel] = useState(false);
  const [selectedNode, setSelectedNode] = useState<ReactFlowNode | null>(null);
  const [timeseriesStarted, setTimeseriesStarted] = useState(false);
  const nodeDetailsPanelSizeRef = useRef(24);
  const runPanelSizeRef = useRef(35);
  const detailsPanelRef = useRef<HTMLDivElement>(null);
  const isResizingRef = useRef(false);
  const pipelineEditorRef = useRef<PipelineEditorHandle>(null);
  const startedToastJobIdRef = useRef<string | null>(null);
  const pendingRunRef = useRef<Omit<EditorRunJob, "jobId"> | null>(null);

  const {
    currentNodes,
    currentEdges,
    canUndo,
    canRedo,
    handleNodesChange,
    handleEdgesChange,
    setCurrentNodes,
    setCurrentEdges,
    undo: undoHistory,
    redo: redoHistory,
    resetHistory,
  } = useUndoRedo();

  const { data, isSuccess, isError, error, refetch } = useGetPipelineQuery(
    {
      pipelineId: id ?? "",
    },
    {
      skip: !id,
    },
  );

  const { data: videos } = useGetVideosQuery();
  const missingInputVideos = useMemo(
    () =>
      videos
        ? findMissingInputVideos(
            currentNodes,
            new Set(videos.map((video) => video.filename)),
          )
        : [],
    [currentNodes, videos],
  );

  const [stopPerformanceTest, { isLoading: isStopping }] =
    useStopPerformanceTestJobMutation();
  const [getPerformanceJobStatus] = useLazyGetPerformanceJobStatusQuery();
  const [convertSimpleToAdvanced] = useConvertSimpleToAdvancedMutation();
  const [updateVariant] = useUpdateVariantMutation();

  const currentVariant = data?.variants.find((v) => v.id === variant);

  const requiredModels = useMemo(
    () => extractModelNamesFromNodes(currentVariant?.pipeline_graph.nodes),
    [currentVariant],
  );

  const {
    modelStatuses: pipelineModelStatuses,
    isDialogOpen: modelStatusDialogOpen,
    setIsDialogOpen: setModelStatusDialogOpen,
    refresh: refreshRequiredModels,
  } = useRequiredModelsStatus(requiredModels, {
    skip: !data || !variant,
    errorMessage: "Failed to check models used in pipeline",
  });

  const isTimeSeries = data?.tags?.includes("Time Series") ?? false;
  const requiredVideos = useMemo(() => {
    if (isTimeSeries) return [];
    const names = (currentVariant?.pipeline_graph.nodes ?? [])
      .map(getInputVideoName)
      .filter((name): name is string => !!name && !name.startsWith("/"));
    return [...new Set(names)];
  }, [currentVariant, isTimeSeries]);

  const {
    videoStatuses: pipelineVideoStatuses,
    hasMissingVideos: hasMissingRequiredVideos,
    downloadVideo,
  } = useRequiredVideosStatus(requiredVideos, {
    skip: !data || !variant,
  });
  const [videoStatusDialogOpen, setVideoStatusDialogOpen] = useState(false);
  const videoDialogPromptedForRef = useRef<string | null>(null);

  useEffect(() => {
    const variantKey = `${id}/${variant}`;
    if (
      hasMissingRequiredVideos &&
      videoDialogPromptedForRef.current !== variantKey
    ) {
      videoDialogPromptedForRef.current = variantKey;
      setVideoStatusDialogOpen(true);
    }
  }, [hasMissingRequiredVideos, id, variant]);

  const {
    execute: runPipeline,
    attach: attachRun,
    isLoading: isPipelineRunning,
    isPolling: isPipelinePolling,
    isJobCancelled,
    jobId,
    jobStatus,
  } = useAsyncJob({
    asyncJobHook: useRunPerformanceTestMutation,
    statusCheckHook: useGetPerformanceJobStatusQuery,
  });

  useActiveJobSync(jobId);

  useEffect(() => {
    if (!jobId || !pendingRunRef.current) return;
    saveEditorRunJob({ jobId, ...pendingRunRef.current });
    pendingRunRef.current = null;
  }, [jobId]);

  useEffect(() => {
    if (!jobId || startedToastJobIdRef.current === jobId) {
      return;
    }

    startedToastJobIdRef.current = jobId;
    toast.success("Pipeline run started", {
      description: new Date().toISOString(),
    });
  }, [jobId]);

  // Reset editor state when variant changes
  useEffect(() => {
    setCurrentNodes([]);
    setCurrentEdges([]);
    setCurrentViewport(undefined);
    setShouldFitView(true);
    setEditorKey((prev) => prev + 1);
    setSelectedNode(null);
    setShowDetailsPanel(false);
    setCompletedVideoPath(null);
    resetHistory();
  }, [variant, resetHistory, setCurrentNodes, setCurrentEdges]);

  const savedCpuPinning = currentVariant?.pipeline_graph.cpu_pinning;
  const pinningChanged =
    JSON.stringify(pinnedCpuCores) !== JSON.stringify(savedCpuPinning ?? []);
  useEffect(() => {
    setPinnedCpuCores(savedCpuPinning ?? []);
  }, [savedCpuPinning, variant]);

  // Saving the output would make media-only runs encode-bound, so default it OFF.
  const isMediaOnlyPipeline = currentVariant?.media_only ?? false;

  useEffect(() => {
    setVideoOutputEnabled(!isMediaOnlyPipeline);
  }, [isMediaOnlyPipeline]);

  // Default Metadata JSON ON for the VLM pipeline (its only output is metadata
  // JSON lines); OFF for other pipelines.
  const isVlmPipeline =
    currentVariant?.pipeline_graph.nodes.some((n) => n.type === "gvagenai") ??
    false;
  const isAlertingVlmPipeline = data?.name === "Alerting VLM";

  useEffect(() => {
    setMetadataEnabled(isVlmPipeline);
  }, [isVlmPipeline]);

  const finishPipelineRun = useCallback(
    async (run: Promise<PerformanceJobStatus>, saveVideoOutput: boolean) => {
      try {
        const status = await run;
        clearEditorRunJob(status.id);

        if (isJobCancelled(status)) {
          toast.info("Pipeline run cancelled", {
            description: new Date().toISOString(),
          });
          return;
        }

        toast.success("Pipeline run completed", {
          description: new Date().toISOString(),
        });

        if (saveVideoOutput && status.video_output_paths) {
          const paths = Object.values(status.video_output_paths)[0];
          const videoPath = paths?.at(-1);
          if (videoPath) {
            setCompletedVideoPath(videoPath);
          }
        }
      } catch (error) {
        if (!isAsyncJobError(error)) throw error;
        clearEditorRunJob(error.id);
        handleAsyncJobError(error, "Pipeline run");
        console.error("Pipeline run failed:", error);
      }
    },
    [isJobCancelled],
  );

  // Reattach to a run this editor started before a reload or navigation.
  useEffect(() => {
    if (!id || !variant || !isSuccess) return;

    const saved = loadEditorRunJob();
    if (!saved || saved.pipelineId !== id || saved.variantId !== variant) {
      return;
    }

    let cancelled = false;
    getPerformanceJobStatus({ jobId: saved.jobId })
      .unwrap()
      .then((status) => {
        if (cancelled) return;
        if (status.state !== "RUNNING") {
          clearEditorRunJob(saved.jobId);
          return;
        }

        setLivePreviewEnabled(saved.outputMode === "live_stream");
        if (saved.outputMode !== "live_stream") {
          setVideoOutputEnabled(saved.outputMode === "file");
        }
        setMetadataEnabled(saved.metadataEnabled);
        setLatencyMetricsEnabled(saved.latencyMetricsEnabled);
        setCompletedVideoPath(null);
        setSelectedNode(null);
        setShowDetailsPanel(true);
        startedToastJobIdRef.current = saved.jobId;
        void finishPipelineRun(
          attachRun(saved.jobId),
          saved.outputMode === "file",
        ).catch((error) => {
          handleApiError(error, "Failed to resume pipeline run");
        });
      })
      .catch(() => {
        if (!cancelled) clearEditorRunJob(saved.jobId);
      });

    return () => {
      cancelled = true;
    };
  }, [
    id,
    variant,
    isSuccess,
    getPerformanceJobStatus,
    attachRun,
    finishPipelineRun,
  ]);

  const handleViewportChange = (viewport: Viewport) => {
    setCurrentViewport(viewport);
  };

  const isUndoRedoRef = useRef(false);

  const undo = () => {
    isUndoRedoRef.current = true;
    undoHistory();
  };

  const redo = () => {
    isUndoRedoRef.current = true;
    redoHistory();
  };

  useEffect(() => {
    if (isUndoRedoRef.current && pipelineEditorRef.current) {
      pipelineEditorRef.current.setNodes(currentNodes);
      pipelineEditorRef.current.setEdges(currentEdges);
      isUndoRedoRef.current = false;
    }
  }, [currentNodes, currentEdges]);

  const handleSave = async () => {
    if (!id || !variant) return;

    try {
      const graphData = buildGraphData(
        currentNodes,
        currentEdges,
        pinnedCpuCores,
      );

      await updateVariant({
        pipelineId: id,
        variantId: variant,
        variantUpdate: isSimpleMode
          ? { pipeline_graph_simple: graphData }
          : { pipeline_graph: graphData },
      }).unwrap();

      resetHistory();
    } catch (error) {
      handleApiError(error, "Failed to save variant");
      console.error("Failed to save variant:", error);
    }
  };

  const handleNodeSelect = (node: ReactFlowNode | null) => {
    if (
      jobStatus?.state === "RUNNING" &&
      !data?.tags?.includes("Time Series")
    ) {
      return;
    }

    setSelectedNode(node);
    setShowDetailsPanel(!!node || timeseriesStarted);

    if (node) {
      setCompletedVideoPath(null);
    }
  };

  const handleNodeDataUpdate = (
    nodeId: string,
    updatedData: Record<string, unknown>,
  ) => {
    pipelineEditorRef.current?.updateNodeData(nodeId, updatedData);

    setCurrentNodes((prevNodes) =>
      prevNodes.map((node) =>
        node.id === nodeId ? { ...node, data: updatedData } : node,
      ),
    );

    if (selectedNode && selectedNode.id === nodeId) {
      setSelectedNode({ ...selectedNode, data: updatedData });
    }
  };

  const handleRunPipeline = async () => {
    if (!id || !variant) return;

    // Time Series pipelines don't use GStreamer — just show the output panel
    if (data?.tags?.includes("Time Series")) {
      setTimeseriesStarted(true);
      setShowDetailsPanel(true);
      setSelectedNode(null);
      return;
    }

    setCompletedVideoPath(null);
    setShowDetailsPanel(true);
    setSelectedNode(null);

    try {
      const hasCameraInput = containsCameraInput(currentNodes);
      const adjustedLivePreviewMaxRuntime = hasCameraInput ? 0 : 30 * 60;
      const maxRuntimeSeconds = livePreviewEnabled
        ? adjustedLivePreviewMaxRuntime
        : loopingEnabled
          ? Number.isNaN(loopingRuntimeSeconds)
            ? DEFAULT_LOOPING_RUNTIME_SECONDS
            : Math.max(1, loopingRuntimeSeconds)
          : 0;

      const outputMode: OutputMode = livePreviewEnabled
        ? "live_stream"
        : videoOutputEnabled
          ? "file"
          : "disabled";

      const graphData = buildGraphData(
        currentNodes,
        currentEdges,
        isSimpleMode ? [] : pinnedCpuCores,
      );

      let payloadGraphData = graphData;
      if (isSimpleMode) {
        payloadGraphData = await convertSimpleToAdvanced({
          pipelineId: id,
          variantId: variant,
          pipelineGraph: graphData,
        }).unwrap();
      }

      const hasMetadata = hasFileMetadataPublisher(payloadGraphData.nodes);

      pendingRunRef.current = {
        pipelineId: id,
        variantId: variant,
        outputMode,
        metadataEnabled,
        latencyMetricsEnabled,
      };

      const run = runPipeline({
        performanceTestSpec: {
          pipeline_performance_specs: [
            {
              pipeline: {
                source: "graph",
                pipeline_graph: payloadGraphData,
              },
              streams,
            },
          ],
          execution_config: {
            output_mode: outputMode,
            max_runtime: maxRuntimeSeconds,
            metadata_mode: hasMetadata && metadataEnabled ? "file" : "disabled",
            enable_latency_metrics: latencyMetricsEnabled,
            pinned_cpu_cores: isSimpleMode ? [] : pinnedCpuCores,
          },
        },
      });

      await finishPipelineRun(run, videoOutputEnabled);
    } catch (error) {
      // The run never started, so there is nothing to show in the panel.
      pendingRunRef.current = null;
      setShowDetailsPanel(false);

      if (isApiError(error) && error.status === 409) {
        toast.error("Another job is already running", {
          description: `${error.data.message} Stop it on the Jobs page to start a new run.`,
          action: {
            label: "Open Jobs",
            onClick: () => navigate("/jobs/performance"),
          },
        });
      } else {
        handleApiError(error, "Failed to start pipeline");
      }
      console.error("Failed to start pipeline:", error);
    }
  };

  const handleStopPipeline = async () => {
    if (!jobStatus?.id) return;

    try {
      await stopPerformanceTest({
        jobId: jobStatus.id,
      }).unwrap();
      setCompletedVideoPath(null);
    } catch (error) {
      handleApiError(error, "Failed to stop pipeline");
      console.error("Failed to stop pipeline:", error);
    }
  };

  const updateGraph = (
    nodes: ReactFlowNode[],
    edges: ReactFlowEdge[],
    viewport: Viewport,
    shouldFitView: boolean,
  ) => {
    setCurrentNodes(nodes);
    setCurrentEdges(edges);
    setCurrentViewport(viewport);
    setShouldFitView(shouldFitView);
    setEditorKey((prev) => prev + 1); // Force PipelineEditor to re-initialize
  };

  useDismissOnOutsidePointerDown({
    ref: detailsPanelRef,
    enabled: showDetailsPanel,
    ignoreSelectors: [
      "header",
      "[data-resize-handle]",
      "[data-resize-handle-active]",
      '[role="separator"]',
      ".react-flow__node",
    ],
    shouldIgnore: () => isResizingRef.current,
    onDismiss: () => {
      if (jobStatus?.state !== "RUNNING" && !completedVideoPath) {
        setShowDetailsPanel(false);
        setSelectedNode(null);
      }
    },
  });

  const notFoundMessage = isError
    ? error && "status" in error && error.status === 404
      ? `Pipeline "${id}" not found.`
      : `Failed to load pipeline "${id}".`
    : isSuccess && data && !currentVariant
      ? `Variant "${variant}" not found in pipeline "${data.name}".`
      : null;

  if (notFoundMessage) {
    return (
      <div className="flex flex-col h-full w-full">
        <header className="flex h-[3.75rem] shrink-0 items-center gap-2 border-b px-2">
          <BackButton to={source === "dashboard" ? "/" : "/pipelines"} />
        </header>
        <p role="alert" className="p-6 text-sm text-destructive">
          {notFoundMessage}
        </p>
      </div>
    );
  }

  if (isSuccess && data) {
    const isTimeSeriesPipeline = data.tags?.includes("Time Series") ?? false;
    const detailsPanelType: "node" | "run" | "timeseries" | null =
      showDetailsPanel
        ? selectedNode
          ? "node"
          : isTimeSeriesPipeline && timeseriesStarted
            ? "timeseries"
            : isTimeSeriesPipeline
              ? null
              : "run"
        : null;
    const activePanelSize =
      detailsPanelType === "node"
        ? nodeDetailsPanelSizeRef.current
        : detailsPanelType === "run" || detailsPanelType === "timeseries"
          ? runPanelSizeRef.current
          : 0;
    const isReadOnly = currentVariant?.read_only ?? false;
    const editedGraphNodes = toGraphNodes(currentNodes);
    const metadataPublisherNodes =
      !isSimpleMode && hasMetadataPublisher(editedGraphNodes)
        ? editedGraphNodes
        : (currentVariant?.pipeline_graph.nodes ?? []);
    const pipelineHasMetadata = hasFileMetadataPublisher(
      metadataPublisherNodes,
    );
    const hasMissingRequiredModels = pipelineModelStatuses.some(
      (item) => item.installStatus !== "installed",
    );
    const missingRequiredModels = pipelineModelStatuses
      .filter((item) => item.installStatus !== "installed")
      .map((item) => item.model);
    const hasMissingInputVideo =
      !isTimeSeriesPipeline && missingInputVideos.length > 0;
    const requiredDialogText = !hasMissingRequiredVideos
      ? {}
      : hasMissingRequiredModels
        ? {
            title: "Required models and videos are missing",
            description:
              "This pipeline uses models that are not installed and input videos that are not downloaded.",
          }
        : {
            title: "Required videos are missing",
            description:
              "This pipeline uses input videos that are not downloaded.",
          };

    const editorContent = (
      <div className="w-full h-full relative">
        <div
          className="w-full h-full transition-opacity duration-100"
          style={{ opacity: isTransitioning ? 0 : 1 }}
        >
          <PipelineEditorCanvas
            ref={pipelineEditorRef}
            key={editorKey}
            pipelineData={data}
            variant={variant}
            onNodesChange={handleNodesChange}
            onEdgesChange={handleEdgesChange}
            onViewportChange={handleViewportChange}
            onNodeSelect={handleNodeSelect}
            initialNodes={currentNodes.length > 0 ? currentNodes : undefined}
            initialEdges={currentEdges.length > 0 ? currentEdges : undefined}
            initialViewport={currentViewport}
            shouldFitView={shouldFitView}
            isSimpleGraph={isSimpleMode}
            showDetailsPanel={showDetailsPanel}
            detailsPanelType={
              detailsPanelType === "timeseries" ? "run" : detailsPanelType
            }
          />
        </div>
      </div>
    );

    return (
      <div className="flex flex-col h-full w-full">
        <NavigationGuard
          when={isPipelinePolling}
          title="Pipeline run in progress"
          description="This page is still polling the active pipeline run. Stop the run or wait for it to finish before leaving this page."
        />
        <header className="flex h-[3.75rem] shrink-0 items-center gap-2 justify-between transition-[width,height] ease-linear border-b">
          <div className="flex flex-wrap items-center gap-2 px-2">
            <BackButton to={source === "dashboard" ? "/" : "/pipelines"} />
            {id && <PipelineName pipelineId={id} />}
            {id && variant && (
              <PipelineVariantSelect
                pipelineId={id}
                currentVariant={variant}
                variants={data.variants}
                source={source}
                hasUnsavedChanges={canUndo || pinningChanged}
                disabled={jobStatus?.state === "RUNNING"}
              />
            )}
          </div>
          <div className="flex items-center gap-2 px-4">
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  onClick={undo}
                  disabled={!canUndo}
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Undo"
                >
                  <Undo2 className="h-5 w-5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent side="bottom">
                <p>Undo (Ctrl+Z)</p>
              </TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  onClick={redo}
                  disabled={!canRedo}
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Redo"
                >
                  <Redo2 className="h-5 w-5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent side="bottom">
                <p>Redo (Ctrl+Y)</p>
              </TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  onClick={handleSave}
                  disabled={isReadOnly || (!canUndo && !pinningChanged)}
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Save"
                >
                  <Save className="h-5 w-5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent side="bottom">
                <p>
                  {isReadOnly
                    ? "Read-only variant cannot be saved."
                    : !canUndo
                      ? "No changes to save"
                      : "Save (Ctrl+S)"}
                </p>
              </TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  onClick={() => !isSimpleMode && setCpuPinningDialogOpen(true)}
                  aria-disabled={isSimpleMode}
                  variant="ghost"
                  size="icon-sm"
                  aria-label="CPU core pinning"
                  className={
                    isSimpleMode
                      ? "cursor-not-allowed opacity-50 hover:bg-transparent"
                      : undefined
                  }
                >
                  <Pin
                    className={
                      !isSimpleMode && pinnedCpuCores.length > 0
                        ? "h-5 w-5 text-brand-accent"
                        : "h-5 w-5"
                    }
                  />
                </Button>
              </TooltipTrigger>
              <TooltipContent side="bottom">
                <p>
                  {isSimpleMode
                    ? "CPU core pinning (available in advanced mode only)"
                    : pinnedCpuCores.length > 0
                      ? `CPU core pinning (${pinnedCpuCores.length} selected)`
                      : "CPU core pinning (all cores)"}
                </p>
              </TooltipContent>
            </Tooltip>

            {id && variant && (
              <Popover>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <PopoverTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        aria-label="Pipeline options"
                      >
                        <SlidersHorizontal className="h-5 w-5" />
                      </Button>
                    </PopoverTrigger>
                  </TooltipTrigger>
                  <TooltipContent side="bottom">
                    <p>Pipeline options</p>
                  </TooltipContent>
                </Tooltip>

                <PopoverContent align="start" className="w-72 p-3 rounded-none">
                  <div className="space-y-3">
                    <div className="space-y-2">
                      <p className="text-xs uppercase tracking-wide text-muted-foreground">
                        View mode
                      </p>
                      <ViewModeSwitcher
                        cpuPinning={pinnedCpuCores}
                        pipelineId={id}
                        variant={variant}
                        isPredefined={data.source === "PREDEFINED"}
                        isSimpleMode={isSimpleMode}
                        currentNodes={currentNodes}
                        currentEdges={currentEdges}
                        hasUnsavedChanges={canUndo || pinningChanged}
                        onModeChange={setIsSimpleMode}
                        onTransitionStart={() => setIsTransitioning(true)}
                        onTransitionEnd={() => setIsTransitioning(false)}
                        onClearGraph={() => {
                          setCurrentNodes([]);
                          setCurrentEdges([]);
                          setPinnedCpuCores(savedCpuPinning ?? []);
                        }}
                        onRefetch={refetch}
                        onEditorKeyChange={() =>
                          setEditorKey((prev) => prev + 1)
                        }
                        onResetHistory={resetHistory}
                      />
                    </div>

                    <Separator />
                    <p className="text-xs uppercase tracking-wide text-muted-foreground">
                      Pipeline run options
                    </p>

                    <div className="flex items-center justify-between gap-2">
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <div className="flex items-center gap-2 text-sm cursor-default">
                            <span>Streams</span>
                          </div>
                        </TooltipTrigger>
                        <TooltipContent side="bottom">
                          <p>Number of parallel streams to run (1–12)</p>
                        </TooltipContent>
                      </Tooltip>
                      <Input
                        type="text"
                        inputMode="numeric"
                        pattern="[0-9]*"
                        maxLength={2}
                        value={streamsInput}
                        onChange={(event) => {
                          const value = event.target.value;

                          if (value !== "" && !/^\d+$/.test(value)) {
                            return;
                          }

                          setStreamsInput(value);

                          if (value === "") {
                            return;
                          }

                          const parsedValue = Number.parseInt(value, 10);

                          const normalizedValue = Math.min(
                            12,
                            Math.max(1, parsedValue),
                          );
                          setStreams(normalizedValue);
                        }}
                        onBlur={() => {
                          const parsedValue =
                            streamsInput.trim().length === 0
                              ? Number.NaN
                              : Number.parseInt(streamsInput, 10);

                          const normalizedValue = Number.isFinite(parsedValue)
                            ? Math.min(12, Math.max(1, parsedValue))
                            : 1;

                          setStreams(normalizedValue);
                          setStreamsInput(String(normalizedValue));
                        }}
                        className="h-7 w-12 px-2 text-sm text-center bg-background dark:bg-input/60"
                      />
                    </div>

                    {!containsCameraInput(currentNodes) && (
                      <>
                        <div className="flex items-center justify-between gap-2">
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <div className="flex items-center gap-2 text-sm cursor-default">
                                <InfinityIcon className="h-4 w-4 text-muted-foreground" />
                                <span>Run pipeline in loop</span>
                              </div>
                            </TooltipTrigger>
                            <TooltipContent side="bottom">
                              <p>
                                Continuously restart the pipeline for a set
                                duration
                              </p>
                            </TooltipContent>
                          </Tooltip>
                          <Switch
                            checked={loopingEnabled}
                            onCheckedChange={(checked) => {
                              setLoopingEnabled(checked);
                              if (checked) {
                                setVideoOutputEnabled(false);
                                setLivePreviewEnabled(false);
                              }
                            }}
                          />
                        </div>

                        {loopingEnabled && (
                          <div className="ml-6 flex items-center gap-2">
                            <Timer className="h-4 w-4 text-muted-foreground" />
                            <span className="text-xs text-muted-foreground">
                              Duration
                            </span>
                            <Input
                              type="text"
                              inputMode="numeric"
                              pattern="[0-9]*"
                              value={loopingRuntimeInput}
                              onChange={(event) => {
                                const value = event.target.value;

                                if (value !== "" && !/^\d+$/.test(value)) {
                                  return;
                                }

                                setLoopingRuntimeInput(value);

                                if (value === "") {
                                  return;
                                }

                                const parsedValue = Number.parseInt(value, 10);
                                setLoopingRuntimeSeconds(parsedValue);
                              }}
                              onBlur={() => {
                                const parsedValue =
                                  loopingRuntimeInput.trim().length === 0
                                    ? Number.NaN
                                    : Number.parseInt(loopingRuntimeInput, 10);
                                const normalizedValue =
                                  Number.isFinite(parsedValue) &&
                                  parsedValue >= 1
                                    ? parsedValue
                                    : DEFAULT_LOOPING_RUNTIME_SECONDS;

                                setLoopingRuntimeSeconds(normalizedValue);
                                setLoopingRuntimeInput(String(normalizedValue));
                              }}
                              className="h-7 w-20 px-2 text-xs bg-background dark:bg-input/60"
                            />
                            <span className="text-xs text-muted-foreground">
                              s
                            </span>
                          </div>
                        )}
                      </>
                    )}

                    <div className="space-y-3">
                      <div className="flex items-center justify-between gap-2">
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <div className="flex items-center gap-2 text-sm cursor-default">
                              <Film className="h-4 w-4 text-muted-foreground" />
                              <span>Keep pipeline output</span>
                            </div>
                          </TooltipTrigger>
                          <TooltipContent side="bottom">
                            <p>Save the pipeline output video to disk</p>
                          </TooltipContent>
                        </Tooltip>
                        <Switch
                          checked={videoOutputEnabled}
                          onCheckedChange={(checked) => {
                            setVideoOutputEnabled(checked);
                            if (checked) {
                              setLivePreviewEnabled(false);
                              setLoopingEnabled(false);
                            }
                          }}
                        />
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <div className="flex items-center gap-2 text-sm cursor-default">
                              <Eye className="h-4 w-4 text-muted-foreground" />
                              <span>Enable live preview</span>
                            </div>
                          </TooltipTrigger>
                          <TooltipContent side="bottom">
                            <p>Stream live video preview via RTSP</p>
                          </TooltipContent>
                        </Tooltip>
                        <Switch
                          checked={livePreviewEnabled}
                          onCheckedChange={(checked) => {
                            setLivePreviewEnabled(checked);
                            if (checked) {
                              setVideoOutputEnabled(false);
                              setLoopingEnabled(false);
                            }
                          }}
                        />
                      </div>

                      <div className="flex items-center justify-between gap-3">
                        <div className="flex items-center gap-2 text-sm">
                          <Timer className="h-4 w-4 text-muted-foreground" />
                          <span>Latency metrics</span>
                        </div>
                        <Switch
                          checked={latencyMetricsEnabled}
                          onCheckedChange={setLatencyMetricsEnabled}
                        />
                      </div>

                      {pipelineHasMetadata && (
                        <div className="flex items-center justify-between gap-3">
                          <div className="flex items-center gap-2 text-sm">
                            <Braces className="h-4 w-4 text-muted-foreground" />
                            <span>Metadata JSON</span>
                          </div>
                          <Switch
                            checked={metadataEnabled}
                            onCheckedChange={setMetadataEnabled}
                          />
                        </div>
                      )}
                    </div>
                  </div>
                </PopoverContent>
              </Popover>
            )}

            <Separator orientation="vertical" className="h-6" />

            {jobStatus?.state === "RUNNING" ? (
              <StopPipelineButton
                isStopping={isStopping}
                onStop={handleStopPipeline}
              />
            ) : hasMissingRequiredModels || hasMissingInputVideo ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="inline-flex">
                    <RunPipelineButton
                      onRun={handleRunPipeline}
                      isRunning={isPipelineRunning}
                      disabled
                    />
                  </span>
                </TooltipTrigger>
                <TooltipContent side="bottom" className="max-w-80">
                  {hasMissingRequiredModels && (
                    <>
                      <p>Install all required models first.</p>
                      {missingRequiredModels.length > 0 && (
                        <p className="mt-1 text-xs text-muted-foreground break-words">
                          Missing: {missingRequiredModels.join(", ")}
                        </p>
                      )}
                    </>
                  )}
                  {hasMissingInputVideo && (
                    <p className={hasMissingRequiredModels ? "mt-2" : ""}>
                      Select an available input video first.
                    </p>
                  )}
                </TooltipContent>
              </Tooltip>
            ) : (
              <RunPipelineButton
                onRun={handleRunPipeline}
                isRunning={isPipelineRunning}
              />
            )}
            <PipelineActionsMenu
              cpuPinning={pinnedCpuCores}
              pipeline={data}
              variantId={variant!}
              currentNodes={currentNodes}
              currentEdges={currentEdges}
              currentViewport={currentViewport}
              isSimpleMode={isSimpleMode}
              isReadOnly={isReadOnly}
              hasUnsavedChanges={canUndo}
              performanceTestJobId={jobStatus?.id ?? null}
              onGraphUpdate={updateGraph}
              onVariantRenamed={() => {
                refetch();
              }}
              onVariantDeleted={() => {
                const remainingVariants = data.variants.filter(
                  (v) => v.id !== variant,
                );
                const firstVariant = remainingVariants[0];
                if (firstVariant) {
                  navigate(`/pipelines/vision/${id}/${firstVariant.id}`);
                } else {
                  navigate("/pipelines");
                }
              }}
            />
          </div>
        </header>
        <div className="flex-1 overflow-hidden">
          <ResizablePanelGroup
            orientation="horizontal"
            className="w-full h-full"
          >
            <ResizablePanel
              defaultSize={showDetailsPanel ? 100 - activePanelSize : 100}
              minSize={30}
            >
              {editorContent}
            </ResizablePanel>

            {detailsPanelType === "run" && (
              <>
                <ResizableHandle withHandle />

                <ResizablePanel
                  defaultSize={runPanelSizeRef.current}
                  minSize={640}
                  onResize={(size) => {
                    runPanelSizeRef.current = size.asPercentage;
                  }}
                >
                  <div
                    ref={detailsPanelRef}
                    className="w-full h-full bg-background overflow-y-auto overflow-x-hidden relative [scrollbar-gutter:stable]"
                  >
                    <PerformanceTestPanel
                      isRunning={jobStatus?.state === "RUNNING"}
                      completedVideoPath={completedVideoPath}
                      metadataStreamUrls={jobStatus?.metadata_stream_urls}
                      livePreviewEnabled={livePreviewEnabled}
                      videoOutputEnabled={videoOutputEnabled}
                      enableLatencyMetrics={latencyMetricsEnabled}
                      enableMetadata={metadataEnabled && pipelineHasMetadata}
                      isVlmPipeline={isVlmPipeline}
                      isAlertingVlmPipeline={isAlertingVlmPipeline}
                      liveStreamUrl={
                        Object.values(jobStatus?.live_stream_urls ?? {})[0] ??
                        null
                      }
                      events={jobStatus?.events}
                      resultOverrides={
                        jobStatus
                          ? {
                              fps: jobStatus.per_stream_fps,
                              ...aggregateLatencyTracerMetrics(
                                jobStatus.latency_tracer_metrics,
                              ),
                            }
                          : null
                      }
                    />
                  </div>
                </ResizablePanel>
              </>
            )}

            {detailsPanelType === "timeseries" && (
              <>
                <ResizableHandle withHandle />

                <ResizablePanel
                  defaultSize={runPanelSizeRef.current}
                  minSize={640}
                  onResize={(size) => {
                    runPanelSizeRef.current = size.asPercentage;
                  }}
                >
                  <div className="w-full h-full bg-background overflow-y-auto overflow-x-hidden relative [scrollbar-gutter:stable]">
                    <TimeseriesOutputPanel />
                  </div>
                </ResizablePanel>
              </>
            )}

            {detailsPanelType === "node" && (
              <>
                <ResizableHandle withHandle />

                <ResizablePanel
                  defaultSize={nodeDetailsPanelSizeRef.current}
                  minSize={400}
                  onResize={(size) => {
                    nodeDetailsPanelSizeRef.current = size.asPercentage;
                  }}
                >
                  <div
                    ref={detailsPanelRef}
                    className="w-full h-full bg-background overflow-auto relative"
                  >
                    <NodeDataPanel
                      selectedNode={selectedNode}
                      pipelineId={data?.id}
                      onNodeDataUpdate={handleNodeDataUpdate}
                    />
                  </div>
                </ResizablePanel>
              </>
            )}
          </ResizablePanelGroup>
        </div>
        <PipelineModelsRequiredDialog
          open={modelStatusDialogOpen || videoStatusDialogOpen}
          onOpenChange={(open) => {
            setModelStatusDialogOpen(open);
            setVideoStatusDialogOpen(open);
          }}
          models={pipelineModelStatuses}
          onModelsChanged={refreshRequiredModels}
          videos={pipelineVideoStatuses}
          onDownloadVideo={downloadVideo}
          {...requiredDialogText}
        />
        {!isSimpleMode && (
          <CpuCorePinningDialog
            open={cpuPinningDialogOpen}
            onOpenChange={setCpuPinningDialogOpen}
            pinnedCores={pinnedCpuCores}
            onApply={setPinnedCpuCores}
            allowLpeOnly={isMediaOnlyPipeline}
          />
        )}
      </div>
    );
  }

  return <div>Loading pipeline: {id}</div>;
};
