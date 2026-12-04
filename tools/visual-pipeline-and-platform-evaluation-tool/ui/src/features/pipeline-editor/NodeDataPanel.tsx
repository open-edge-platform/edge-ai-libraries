import { useEffect, useMemo, useState } from "react";
import type { Node } from "@xyflow/react";
import { gvaMetaConvertConfig } from "./nodes/GVAMetaConvertNode.config.ts";
import {
  DEEP_SORT_TRACKING_TYPE,
  GVA_TRACKING_TYPES,
  gvaTrackConfig,
} from "@/features/pipeline-editor/nodes/GVATrackNode.config.ts";
import GVATrackNodeDeepSortParams from "@/features/pipeline-editor/nodes/GVATrackNodeDeepSortParams.tsx";
import { gvaClassifyConfig } from "@/features/pipeline-editor/nodes/GVAClassifyNode.config.ts";
import { gvaDetectConfig } from "@/features/pipeline-editor/nodes/GVADetectNode.config.ts";
import { gvaInferenceConfig } from "@/features/pipeline-editor/nodes/GVAInferenceNode.config.ts";
import { gvaGenAIConfig } from "@/features/pipeline-editor/nodes/GVAGenAINode.config.ts";
import { gvaMotionDetectConfig } from "@/features/pipeline-editor/nodes/GVAMotionDetectNode.config.ts";
import { dataSrcConfig } from "@/features/pipeline-editor/nodes/DataSrcNode.config.ts";
import { fakeSinkConfig } from "@/features/pipeline-editor/nodes/FakeSinkNode.config.ts";
import { fileSinkConfig } from "@/features/pipeline-editor/nodes/FileSinkNode.config.ts";
import { fileSrcConfig } from "@/features/pipeline-editor/nodes/FileSrcNode.config.ts";
import { gvaFpsCounterConfig } from "@/features/pipeline-editor/nodes/GVAFpsCounterNode.config.ts";
import { gvaMetaPublishConfig } from "@/features/pipeline-editor/nodes/GVAMetaPublishNode.config.ts";
import { mp4MuxConfig } from "@/features/pipeline-editor/nodes/Mp4MuxNode.config.ts";
import { multiFileSinkConfig } from "@/features/pipeline-editor/nodes/MultiFileSinkNode.config.ts";
import { queueConfig } from "@/features/pipeline-editor/nodes/QueueNode.config.ts";
import { splitMuxSinkConfig } from "@/features/pipeline-editor/nodes/SplitMuxSinkNode.config.ts";
import { teeConfig } from "@/features/pipeline-editor/nodes/TeeNode.config.ts";
import { tsamIngestionConfig } from "@/features/pipeline-editor/nodes/TsamIngestionNode.config.ts";
import { tsamOutputConfig } from "@/features/pipeline-editor/nodes/TsamOutputNode.config.ts";
import { tsamUdfConfig } from "@/features/pipeline-editor/nodes/TsamUdfNode.config.ts";
import { sourceNodeConfig } from "./nodes/custom/SourceNode.config.ts";
import { proximityTriggerConfig } from "./nodes/custom/ProximityTriggerNode.config.ts";
import { sscapeTimestampCaptureConfig } from "./nodes/custom/SscapeTimestampCaptureNode.config.ts";
import { sscapePostInferenceDataPublishConfig } from "./nodes/custom/SscapePostInferenceDataPublishNode.config.ts";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useAppSelector } from "@/store/hooks";
import { selectModels } from "@/store/reducers/models";
import DeviceSelect from "@/components/shared/DeviceSelect";
import {
  useGetCamerasQuery,
  useGetImageSetsQuery,
  useGetVideosQuery,
} from "@/api/api.generated";
import { filterOutTransportStreams } from "@/lib/videoUtils.ts";
import { isTruthyPropertyValue } from "@/lib/pipelineUtils.ts";
import { isRtspUrl, validateRtspUrl } from "@/lib/rtspUtils.ts";
import { getNodePropertyError } from "@/features/pipeline-editor/nodePropertyValidation.ts";

const CUSTOM_RTSP_OPTION_ID = "__custom_rtsp__";

type SelectOptionConfig = string | readonly [string, string];

type NodePropertyConfig = {
  key: string;
  label: string;
  type: "text" | "number" | "boolean" | "select" | "textarea";
  defaultValue?: unknown;
  options?: SelectOptionConfig[] | readonly SelectOptionConfig[];
  description?: string;
  required?: boolean;
  params?: { [key: string]: string };
  visibleWhen?: { key: string; equals: readonly string[] };
};

const getOptionValue = (option: SelectOptionConfig): string =>
  Array.isArray(option) ? option[0] : (option as string);

const getOptionLabel = (option: SelectOptionConfig): string =>
  Array.isArray(option) ? option[1] : (option as string);

type NodeConfig = {
  editableProperties: NodePropertyConfig[];
};

const getNodeConfig = (nodeType: string): NodeConfig | null => {
  // TODO: change switch to associative array
  switch (nodeType) {
    case "gvametaconvert":
      return gvaMetaConvertConfig;
    case "gvametapublish":
      return gvaMetaPublishConfig;
    case "gvatrack":
      return gvaTrackConfig;
    case "gvaclassify":
      return gvaClassifyConfig;
    case "gvainference":
      return gvaInferenceConfig;
    case "gvadetect":
      return gvaDetectConfig;
    case "gvagenai":
      return gvaGenAIConfig;
    case "gvamotiondetect":
      return gvaMotionDetectConfig;
    case "source":
      return sourceNodeConfig;
    case "gvaproximitytrigger_py":
      return proximityTriggerConfig;
    case "sscape_timestamp_capture":
      return sscapeTimestampCaptureConfig;
    case "sscape_post_inference_data_publish":
      return sscapePostInferenceDataPublishConfig;
    case "multifilesink":
      return multiFileSinkConfig;
    case "filesink":
      return fileSinkConfig;
    case "fakesink":
      return fakeSinkConfig;
    case "filesrc":
      return fileSrcConfig;
    case "tee":
      return teeConfig;
    case "queue":
    case "queue2":
      return queueConfig;
    case "mp4mux":
      return mp4MuxConfig;
    case "gvafpscounter":
      return gvaFpsCounterConfig;
    case "splitmuxsink":
      return splitMuxSinkConfig;
    case "datasrc":
      return dataSrcConfig;
    case "tsam-ingestion":
      return tsamIngestionConfig;
    case "tsam-udf":
      return tsamUdfConfig;
    case "tsam-output":
      return tsamOutputConfig;
    default:
      return null;
  }
};

const isPropertyVisible = (
  prop: NodePropertyConfig,
  properties: NodePropertyConfig[],
  data: Record<string, unknown>,
): boolean => {
  if (!prop.visibleWhen) {
    return true;
  }
  const controllingProp = properties.find(
    (candidate) => candidate.key === prop.visibleWhen?.key,
  );
  const current = data[prop.visibleWhen.key] ?? controllingProp?.defaultValue;
  return prop.visibleWhen.equals.includes(String(current ?? ""));
};

const isControllingProperty = (
  key: string,
  properties: NodePropertyConfig[],
): boolean => properties.some((prop) => prop.visibleWhen?.key === key);

const syncConditionalProperties = (
  properties: NodePropertyConfig[],
  data: Record<string, unknown>,
): Record<string, unknown> => {
  const synced = { ...data };
  for (const prop of properties) {
    if (!prop.visibleWhen) {
      continue;
    }
    const seeded = synced[prop.key] ?? prop.defaultValue;
    if (
      isPropertyVisible(prop, properties, data) &&
      String(seeded ?? "") !== ""
    ) {
      synced[prop.key] = seeded;
    } else {
      delete synced[prop.key];
    }
  }
  return synced;
};

type SelectOption = {
  label: string;
  value: string;
  id: string;
  disabled?: boolean;
};

const FIELD_CONTROL_CLASS = "w-full bg-background text-xs md:text-xs";
const FIELD_INPUT_CLASS = `h-8 ${FIELD_CONTROL_CLASS}`;

type NodeDataPanelProps = {
  selectedNode: Node | null;
  pipelineId?: string;
  onNodeDataUpdate: (
    nodeId: string,
    updatedData: Record<string, unknown>,
  ) => void;
};

const NodeDataPanel = ({
  selectedNode,
  pipelineId,
  onNodeDataUpdate,
}: NodeDataPanelProps) => {
  const [editableData, setEditableData] = useState<Record<string, unknown>>({});
  // Id of the source node for which "Custom RTSP URL" was picked explicitly.
  const [customRtspNodeId, setCustomRtspNodeId] = useState<string | null>(null);
  const models = useAppSelector(selectModels);
  const { data: cameras = [] } = useGetCamerasQuery();
  const { data: videos = [] } = useGetVideosQuery();
  const { data: imageSets = [] } = useGetImageSetsQuery();

  const cameraOptions = useMemo<SelectOption[]>(
    () =>
      cameras.map((camera) => {
        const details = camera.details as Record<string, unknown> | undefined;
        let value: string;
        let disabled = false;

        if (camera.device_type === "USB") {
          const devicePath =
            details && typeof details === "object" && "device_path" in details
              ? details["device_path"]
              : undefined;
          value = typeof devicePath === "string" ? devicePath : "";
        } else if (camera.device_type === "GIGE") {
          const ip =
            details && typeof details === "object" && "ip" in details
              ? details["ip"]
              : undefined;
          value = typeof ip === "string" && ip ? `gige://${ip}` : "";
        } else {
          // NETWORK camera
          const profiles =
            details && typeof details === "object" && "profiles" in details
              ? details["profiles"]
              : undefined;
          const hasProfiles = Array.isArray(profiles) && profiles.length > 0;

          // Disable if network camera is not authorized (no profiles loaded)
          disabled = !hasProfiles;

          const bestProfile =
            details && typeof details === "object" && "best_profile" in details
              ? details["best_profile"]
              : undefined;
          const rtspUrl =
            bestProfile &&
            typeof bestProfile === "object" &&
            "rtsp_url" in (bestProfile as Record<string, unknown>)
              ? (bestProfile as Record<string, unknown>)["rtsp_url"]
              : undefined;
          value = typeof rtspUrl === "string" ? rtspUrl : "";
        }

        disabled ||= !value;

        return {
          label: camera.device_name,
          value,
          id: camera.device_id,
          disabled,
        };
      }),
    [cameras],
  );

  const videoOptions = useMemo<SelectOption[]>(
    () =>
      filterOutTransportStreams(videos).map((video) => ({
        label: video.filename,
        value: video.filename,
        id: video.filename,
      })),
    [videos],
  );

  const imageSetOptions = useMemo<SelectOption[]>(
    () =>
      imageSets.map((set) => ({
        label: set.name,
        value: set.name,
        id: set.name,
      })),
    [imageSets],
  );

  const trackingOptions = useMemo(
    () =>
      (pipelineId ?? "").trim().toLowerCase() ===
      "people-detection-and-tracking"
        ? [DEEP_SORT_TRACKING_TYPE]
        : GVA_TRACKING_TYPES.filter(
            (trackingType) => trackingType !== DEEP_SORT_TRACKING_TYPE,
          ),
    [pipelineId],
  );

  useEffect(() => {
    if (!selectedNode) {
      return;
    }

    const nextData = { ...selectedNode.data } as Record<string, unknown>;
    let shouldSyncNodeData = false;

    if (selectedNode.type === "source") {
      const normalizedKind = normalizeKindValue(nextData.kind);
      if (nextData.kind !== normalizedKind) {
        nextData.kind = normalizedKind;
        shouldSyncNodeData = true;
      }

      const currentSource = String(nextData.source ?? nextData.location ?? "");
      if (!String(nextData.source ?? "") && currentSource) {
        nextData.source = currentSource;
        shouldSyncNodeData = true;
      }

      if (normalizedKind === "video") {
        const defaultSource = currentSource
          ? ""
          : getDefaultSourceValue(videoOptions);

        if (defaultSource && defaultSource !== currentSource) {
          nextData.source = defaultSource;
          nextData.location = defaultSource;
          shouldSyncNodeData = true;
        }
      }
    }

    if (selectedNode.type === "gvatrack") {
      const currentTrackingType = String(nextData["tracking-type"] ?? "");
      const normalizedCurrentTrackingType = currentTrackingType
        .trim()
        .toLowerCase();

      if (
        trackingOptions.length > 0 &&
        !trackingOptions.includes(normalizedCurrentTrackingType)
      ) {
        nextData["tracking-type"] = trackingOptions[0];
        shouldSyncNodeData = true;
      }
    }

    setEditableData(nextData);

    if (shouldSyncNodeData) {
      onNodeDataUpdate(selectedNode.id, nextData);
    }
  }, [
    onNodeDataUpdate,
    pipelineId,
    selectedNode,
    trackingOptions,
    videoOptions,
  ]);

  const getDefaultSourceValue = (options: SelectOption[]): string => {
    const firstAvailableOption = options.find(
      (option) => !option.disabled && option.value,
    );

    return firstAvailableOption?.value ?? "";
  };

  const ensureCurrentSourceOption = (
    options: SelectOption[],
    currentSource: string,
  ): SelectOption[] => {
    if (!currentSource) {
      return options;
    }

    const hasCurrentSource = options.some(
      (option) => option.value === currentSource,
    );

    if (hasCurrentSource) {
      return options;
    }

    return [
      { label: currentSource, value: currentSource, id: currentSource },
      ...options,
    ];
  };

  const normalizeKindValue = (kind: unknown): string =>
    String(kind ?? "").toLowerCase();

  const isCameraKind = (kind: unknown): boolean =>
    normalizeKindValue(kind) === "camera";

  const isImageSetKind = (kind: unknown): boolean =>
    normalizeKindValue(kind) === "image_set";

  const getSourceOptionsForKind = (kind: unknown): SelectOption[] => {
    if (isCameraKind(kind)) {
      return cameraOptions;
    }

    if (isImageSetKind(kind)) {
      return imageSetOptions;
    }

    return videoOptions;
  };

  const handleInputChange = (key: string, value: string | unknown) => {
    if (!selectedNode) {
      return;
    }

    const nextValue = key === "kind" ? normalizeKindValue(value) : value;
    let updatedData = { ...editableData, [key]: nextValue };

    const config = getNodeConfig(selectedNode.type ?? "");
    if (config) {
      const properties = config.editableProperties;
      if (
        String(nextValue ?? "") === "" &&
        !isControllingProperty(key, properties)
      ) {
        delete updatedData[key];
      }
      updatedData = syncConditionalProperties(properties, updatedData);
    }

    if (selectedNode.type === "source" && key === "kind") {
      setCustomRtspNodeId(null);
      const sourceOptions = getSourceOptionsForKind(nextValue);
      const defaultSource = getDefaultSourceValue(sourceOptions);
      updatedData.source = defaultSource;
      updatedData.location = defaultSource;
    }

    if (selectedNode.type === "source" && key === "source") {
      updatedData.location = String(nextValue ?? "");
    }

    setEditableData(updatedData);
    onNodeDataUpdate(selectedNode.id, updatedData);
  };

  const applyDataUpdate = (updated: Record<string, unknown>) => {
    if (!selectedNode) {
      return;
    }
    setEditableData(updated);
    onNodeDataUpdate(selectedNode.id, updated);
  };

  if (!selectedNode) {
    return (
      <div className="w-full h-full bg-background border-l border-border p-4">
        <h3 className="text-sm font-semibold text-foreground mb-2">
          Node Data
        </h3>
        <p className="text-xs text-muted-foreground">
          Select a node to view its data
        </p>
      </div>
    );
  }

  const nodeConfig = getNodeConfig(selectedNode.type ?? "");

  const editableProperties = nodeConfig?.editableProperties ?? [];

  const dataEntries = nodeConfig
    ? editableProperties
        .filter((prop) => !prop.key.startsWith("__"))
        .filter((prop) =>
          isPropertyVisible(prop, editableProperties, editableData),
        )
        .map((prop) => [prop.key, editableData[prop.key] ?? prop.defaultValue])
    : Object.entries(editableData ?? {}).filter(
        // Keys starting with '__' are internal/private properties and should not be displayed to users.
        ([key]) => !["label"].includes(key) && !key.startsWith("__"),
      );

  const hasAdditionalParams = dataEntries.length > 0;

  return (
    <div className="w-full h-full bg-background border-l border-border p-4 overflow-y-auto">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-foreground">Node Data</h3>
        <span className="text-xs text-muted-foreground bg-muted px-2 py-1">
          {selectedNode.type}
        </span>
      </div>

      {hasAdditionalParams ? (
        <div className="space-y-3">
          <h4 className="text-xs font-medium text-muted-foreground border-b border-border pb-1">
            Additional Parameters:
          </h4>
          {dataEntries.map(([key, value]) => {
            const keyStr = String(key);
            const sourceSelectValue =
              selectedNode.type === "source" && keyStr === "source"
                ? String(editableData.source ?? editableData.location ?? "")
                : String(value ?? "");

            const propConfig = editableProperties.find(
              (prop) => prop.key === keyStr,
            );
            const inputType =
              propConfig?.type ||
              (typeof value === "object" ? "textarea" : "text");
            const propertyError = getNodePropertyError(
              selectedNode.type,
              keyStr,
              value,
            );

            const selectOptions =
              inputType === "select" && propConfig?.options
                ? keyStr === "tracking-type"
                  ? propConfig.options.filter((option) =>
                      trackingOptions.includes(
                        getOptionValue(option).toLowerCase(),
                      ),
                    )
                  : propConfig.options
                : undefined;

            return (
              <div
                key={`${selectedNode.id}:${keyStr}`}
                className="border-l-2 border-brand-accent/20 pl-3"
              >
                <label className="text-xs font-medium text-muted-foreground block mb-1">
                  {propConfig?.label ?? keyStr}:
                  {propConfig?.required && (
                    <span className="text-destructive ml-1">*</span>
                  )}
                </label>

                {propConfig?.description && (
                  <div className="text-xs text-muted-foreground mb-1 italic">
                    {propConfig.description}
                  </div>
                )}

                {keyStr === "model" ? (
                  <Select
                    value={String(value ?? "")}
                    onValueChange={(val) => handleInputChange(keyStr, val)}
                  >
                    <SelectTrigger size="sm" className={FIELD_CONTROL_CLASS}>
                      <SelectValue
                        placeholder={`Select ${propConfig?.label ?? keyStr}`}
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {models
                        .filter(
                          (model) =>
                            !propConfig?.params?.filter ||
                            propConfig.params.filter
                              .split(",")
                              .includes(model.category ?? ""),
                        )
                        .flatMap((model) =>
                          (model.variants ?? [])
                            .filter(
                              (variant) =>
                                variant.installed && variant.display_name,
                            )
                            .map((variant) => (
                              <SelectItem
                                key={`${model.name}:${variant.name}`}
                                value={variant.display_name}
                                className="text-xs"
                                description={model.description ?? undefined}
                              >
                                {variant.display_name}
                              </SelectItem>
                            )),
                        )}
                    </SelectContent>
                  </Select>
                ) : keyStr === "device" ? (
                  <DeviceSelect
                    value={String(value ?? "")}
                    onChange={(val) => handleInputChange(keyStr, val)}
                    className={FIELD_CONTROL_CLASS}
                  />
                ) : (selectedNode.type === "source" && keyStr === "source") ||
                  (selectedNode.type === "filesrc" && keyStr === "location") ? (
                  (() => {
                    const isCameraSource =
                      selectedNode.type === "source" &&
                      isCameraKind(editableData.kind);
                    const isVideoSource =
                      selectedNode.type === "filesrc" ||
                      normalizeKindValue(editableData.kind) === "video";
                    const matchesDiscoveredCamera = cameraOptions.some(
                      (option) => option.value === sourceSelectValue,
                    );
                    const showCustomRtsp =
                      isCameraSource &&
                      (customRtspNodeId === selectedNode.id ||
                        (isRtspUrl(sourceSelectValue) &&
                          !matchesDiscoveredCamera));
                    const baseOptions =
                      selectedNode.type === "filesrc"
                        ? videoOptions
                        : getSourceOptionsForKind(editableData.kind);
                    const sourceOptions = isCameraSource
                      ? [
                          ...(showCustomRtsp
                            ? baseOptions
                            : ensureCurrentSourceOption(
                                baseOptions,
                                sourceSelectValue,
                              )),
                          {
                            id: CUSTOM_RTSP_OPTION_ID,
                            label: "Custom RTSP URL…",
                            value: CUSTOM_RTSP_OPTION_ID,
                          },
                        ]
                      : // A video that is not downloaded stays unselected.
                        isVideoSource && !sourceSelectValue.startsWith("/")
                        ? baseOptions
                        : ensureCurrentSourceOption(
                            baseOptions,
                            sourceSelectValue,
                          );
                    const selectedId = showCustomRtsp
                      ? CUSTOM_RTSP_OPTION_ID
                      : (sourceOptions.find(
                          (option) => option.value === sourceSelectValue,
                        )?.id ?? "");
                    const rtspError = showCustomRtsp
                      ? validateRtspUrl(sourceSelectValue)
                      : null;

                    return (
                      <>
                        <Select
                          value={selectedId}
                          onValueChange={(id) => {
                            if (id === CUSTOM_RTSP_OPTION_ID) {
                              setCustomRtspNodeId(selectedNode.id);
                              if (
                                matchesDiscoveredCamera ||
                                !isRtspUrl(sourceSelectValue)
                              ) {
                                handleInputChange(keyStr, "");
                              }
                              return;
                            }
                            const option = sourceOptions.find(
                              (candidate) => candidate.id === id,
                            );
                            if (option) {
                              setCustomRtspNodeId(null);
                              handleInputChange(keyStr, option.value);
                            }
                          }}
                        >
                          <SelectTrigger
                            size="sm"
                            className={FIELD_CONTROL_CLASS}
                          >
                            <SelectValue
                              placeholder={`Select ${propConfig?.label ?? keyStr}`}
                            />
                          </SelectTrigger>
                          <SelectContent>
                            {sourceOptions.map((option) => (
                              <SelectItem
                                key={option.id}
                                value={option.id}
                                disabled={option.disabled}
                                className="text-xs"
                              >
                                {option.label}
                                {option.disabled ? " (Not authorized)" : ""}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                        {showCustomRtsp && (
                          <div className="mt-2">
                            <Input
                              type="text"
                              value={sourceSelectValue}
                              onChange={(e) =>
                                handleInputChange(keyStr, e.target.value)
                              }
                              placeholder="rtsp://host:8554/stream"
                              aria-label="Custom RTSP URL"
                              aria-invalid={rtspError !== null}
                              className={FIELD_INPUT_CLASS}
                            />
                            {rtspError ? (
                              <p className="text-xs text-destructive mt-1">
                                {rtspError}
                              </p>
                            ) : (
                              <p className="text-xs text-muted-foreground mt-1">
                                Stream must be reachable from the ViPPET
                                containers. Credentials are not supported.
                              </p>
                            )}
                          </div>
                        )}
                      </>
                    );
                  })()
                ) : inputType === "select" && selectOptions ? (
                  <Select
                    value={
                      keyStr === "kind"
                        ? normalizeKindValue(value)
                        : String(value ?? "")
                    }
                    onValueChange={(val) => handleInputChange(keyStr, val)}
                  >
                    <SelectTrigger size="sm" className={FIELD_CONTROL_CLASS}>
                      <SelectValue
                        placeholder={`Select ${propConfig?.label ?? keyStr}`}
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {selectOptions
                        .filter((option) => getOptionValue(option) !== "")
                        .map((option) => {
                          const optionValue = getOptionValue(option);
                          const optionLabel = getOptionLabel(option);
                          return (
                            <SelectItem
                              key={optionValue}
                              value={optionValue}
                              className="text-xs"
                            >
                              {keyStr === "kind"
                                ? optionLabel.charAt(0).toUpperCase() +
                                  optionLabel.slice(1)
                                : optionLabel}
                            </SelectItem>
                          );
                        })}
                    </SelectContent>
                  </Select>
                ) : inputType === "boolean" ? (
                  <div className="flex items-center gap-2">
                    <Checkbox
                      checked={isTruthyPropertyValue(value)}
                      onCheckedChange={(checked) =>
                        // Node data is serialised as element properties, always strings.
                        handleInputChange(keyStr, checked ? "true" : "false")
                      }
                    />
                    <span className="text-xs">
                      {isTruthyPropertyValue(value) ? "True" : "False"}
                    </span>
                  </div>
                ) : inputType === "number" ? (
                  <Input
                    type="number"
                    value={String(value ?? "")}
                    onChange={(e) =>
                      // Node data is serialised as element properties, always strings.
                      handleInputChange(keyStr, e.target.value)
                    }
                    className={FIELD_INPUT_CLASS}
                    placeholder={`Enter ${propConfig?.label ?? keyStr}`}
                  />
                ) : inputType === "textarea" ? (
                  <Textarea
                    value={
                      typeof value === "object"
                        ? JSON.stringify(value, null, 2)
                        : String(value ?? "")
                    }
                    onChange={(e) => {
                      if (typeof value === "object") {
                        try {
                          const parsedValue = JSON.parse(e.target.value);
                          handleInputChange(keyStr, parsedValue);
                        } catch {
                          handleInputChange(keyStr, e.target.value);
                        }
                      } else {
                        handleInputChange(keyStr, e.target.value);
                      }
                    }}
                    className={`${FIELD_CONTROL_CLASS} font-mono resize-none`}
                    rows={3}
                  />
                ) : (
                  <Input
                    type="text"
                    value={String(value ?? "")}
                    onChange={(e) => handleInputChange(keyStr, e.target.value)}
                    className={FIELD_INPUT_CLASS}
                    placeholder={`Enter ${propConfig?.label ?? keyStr}`}
                    aria-invalid={propertyError !== null}
                  />
                )}
                {propertyError && (
                  <p className="text-xs text-destructive mt-1">
                    {propertyError}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="text-center py-4">
          <p className="text-xs text-muted-foreground">Nothing to display</p>
        </div>
      )}

      {selectedNode.type === "gvatrack" && (
        <GVATrackNodeDeepSortParams
          nodeId={selectedNode.id}
          data={editableData}
          onDataChange={applyDataUpdate}
        />
      )}
    </div>
  );
};

export default NodeDataPanel;
