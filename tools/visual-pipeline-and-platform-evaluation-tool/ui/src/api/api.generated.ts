import { apiSlice as api } from "./apiSlice";
export const addTagTypes = [
  "health",
  "benchmarks",
  "chat",
  "rag",
  "voice-chat",
  "convert",
  "devices",
  "jobs",
  "models",
  "pipeline-templates",
  "pipelines",
  "tests",
  "timeseries",
  "videos",
  "images",
  "cameras",
  "voice",
] as const;
const injectedRtkApi = api
  .enhanceEndpoints({
    addTagTypes,
  })
  .injectEndpoints({
    endpoints: (build) => ({
      getHealth: build.query<GetHealthApiResponse, GetHealthApiArg>({
        query: () => ({ url: `/health` }),
        providesTags: ["health"],
      }),
      getStatus: build.query<GetStatusApiResponse, GetStatusApiArg>({
        query: () => ({ url: `/status` }),
        providesTags: ["health"],
      }),
      getBenchmarks: build.query<GetBenchmarksApiResponse, GetBenchmarksApiArg>(
        {
          query: () => ({ url: `/benchmarks` }),
          providesTags: ["benchmarks"],
        },
      ),
      getAllBenchmarkRuns: build.query<
        GetAllBenchmarkRunsApiResponse,
        GetAllBenchmarkRunsApiArg
      >({
        query: () => ({ url: `/benchmarks/runs` }),
        providesTags: ["benchmarks"],
      }),
      getBenchmarkSuiteBySlug: build.query<
        GetBenchmarkSuiteBySlugApiResponse,
        GetBenchmarkSuiteBySlugApiArg
      >({
        query: (queryArg) => ({ url: `/benchmarks/${queryArg.suiteSlug}` }),
        providesTags: ["benchmarks"],
      }),
      runBenchmarkSuite: build.mutation<
        RunBenchmarkSuiteApiResponse,
        RunBenchmarkSuiteApiArg
      >({
        query: (queryArg) => ({
          url: `/benchmarks/${queryArg.suiteSlug}/run`,
          method: "POST",
        }),
        invalidatesTags: ["benchmarks"],
      }),
      getBenchmarkSuiteRuns: build.query<
        GetBenchmarkSuiteRunsApiResponse,
        GetBenchmarkSuiteRunsApiArg
      >({
        query: (queryArg) => ({
          url: `/benchmarks/${queryArg.suiteSlug}/runs`,
        }),
        providesTags: ["benchmarks"],
      }),
      exportBenchmarkSuiteRunCsv: build.query<
        ExportBenchmarkSuiteRunCsvApiResponse,
        ExportBenchmarkSuiteRunCsvApiArg
      >({
        query: (queryArg) => ({
          url: `/benchmarks/${queryArg.suiteSlug}/run/${queryArg.runId}/csv`,
        }),
        providesTags: ["benchmarks"],
      }),
      getBenchmarkSuiteRunById: build.query<
        GetBenchmarkSuiteRunByIdApiResponse,
        GetBenchmarkSuiteRunByIdApiArg
      >({
        query: (queryArg) => ({
          url: `/benchmarks/${queryArg.suiteSlug}/run/${queryArg.runId}`,
        }),
        providesTags: ["benchmarks"],
      }),
      getBenchmarkTestRunById: build.query<
        GetBenchmarkTestRunByIdApiResponse,
        GetBenchmarkTestRunByIdApiArg
      >({
        query: (queryArg) => ({
          url: `/benchmarks/${queryArg.suiteSlug}/run/${queryArg.runId}/test/${queryArg.testRunId}`,
        }),
        providesTags: ["benchmarks"],
      }),
      listModelsChatModelsGet: build.query<
        ListModelsChatModelsGetApiResponse,
        ListModelsChatModelsGetApiArg
      >({
        query: () => ({ url: `/chat/models` }),
        providesTags: ["chat"],
      }),
      loadModelChatServablePost: build.mutation<
        LoadModelChatServablePostApiResponse,
        LoadModelChatServablePostApiArg
      >({
        query: (queryArg) => ({
          url: `/chat/servable`,
          method: "POST",
          body: queryArg.chatServableRequest,
        }),
        invalidatesTags: ["chat"],
      }),
      getModelStatusChatServableGet: build.query<
        GetModelStatusChatServableGetApiResponse,
        GetModelStatusChatServableGetApiArg
      >({
        query: (queryArg) => ({
          url: `/chat/servable`,
          params: {
            model_id: queryArg.modelId,
            device: queryArg.device,
          },
        }),
        providesTags: ["chat"],
      }),
      createChatCompletionChatCompletionsPost: build.mutation<
        CreateChatCompletionChatCompletionsPostApiResponse,
        CreateChatCompletionChatCompletionsPostApiArg
      >({
        query: (queryArg) => ({
          url: `/chat/completions`,
          method: "POST",
          body: queryArg.chatCompletionRequest,
        }),
        invalidatesTags: ["chat"],
      }),
      listRagModelsRagModelsGet: build.query<
        ListRagModelsRagModelsGetApiResponse,
        ListRagModelsRagModelsGetApiArg
      >({
        query: () => ({ url: `/rag/models` }),
        providesTags: ["rag"],
      }),
      loadRagModelsRagServablesPost: build.mutation<
        LoadRagModelsRagServablesPostApiResponse,
        LoadRagModelsRagServablesPostApiArg
      >({
        query: (queryArg) => ({
          url: `/rag/servables`,
          method: "POST",
          body: queryArg.ragServablesRequest,
        }),
        invalidatesTags: ["rag"],
      }),
      getRagModelsStatusRagServablesGet: build.query<
        GetRagModelsStatusRagServablesGetApiResponse,
        GetRagModelsStatusRagServablesGetApiArg
      >({
        query: (queryArg) => ({
          url: `/rag/servables`,
          params: {
            embedding_model_id: queryArg.embeddingModelId,
            device: queryArg.device,
            reranker_model_id: queryArg.rerankerModelId,
          },
        }),
        providesTags: ["rag"],
      }),
      listRagDocumentsRagDocumentsGet: build.query<
        ListRagDocumentsRagDocumentsGetApiResponse,
        ListRagDocumentsRagDocumentsGetApiArg
      >({
        query: () => ({ url: `/rag/documents` }),
        providesTags: ["rag"],
      }),
      uploadRagDocumentRagDocumentsPost: build.mutation<
        UploadRagDocumentRagDocumentsPostApiResponse,
        UploadRagDocumentRagDocumentsPostApiArg
      >({
        query: (queryArg) => ({
          url: `/rag/documents`,
          method: "POST",
          body: queryArg.bodyUploadRagDocumentRagDocumentsPost,
        }),
        invalidatesTags: ["rag"],
      }),
      getRagDocumentFileRagDocumentsDocumentIdFileGet: build.query<
        GetRagDocumentFileRagDocumentsDocumentIdFileGetApiResponse,
        GetRagDocumentFileRagDocumentsDocumentIdFileGetApiArg
      >({
        query: (queryArg) => ({
          url: `/rag/documents/${queryArg.documentId}/file`,
        }),
        providesTags: ["rag"],
      }),
      deleteRagDocumentRagDocumentsDocumentIdDelete: build.mutation<
        DeleteRagDocumentRagDocumentsDocumentIdDeleteApiResponse,
        DeleteRagDocumentRagDocumentsDocumentIdDeleteApiArg
      >({
        query: (queryArg) => ({
          url: `/rag/documents/${queryArg.documentId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["rag"],
      }),
      createRagCompletionRagCompletionsPost: build.mutation<
        CreateRagCompletionRagCompletionsPostApiResponse,
        CreateRagCompletionRagCompletionsPostApiArg
      >({
        query: (queryArg) => ({
          url: `/rag/completions`,
          method: "POST",
          body: queryArg.ragCompletionRequest,
        }),
        invalidatesTags: ["rag"],
      }),
      listVoiceChatModelsVoiceChatModelsGet: build.query<
        ListVoiceChatModelsVoiceChatModelsGetApiResponse,
        ListVoiceChatModelsVoiceChatModelsGetApiArg
      >({
        query: () => ({ url: `/voice-chat/models` }),
        providesTags: ["voice-chat"],
      }),
      loadVoiceChatModelsVoiceChatServablesPost: build.mutation<
        LoadVoiceChatModelsVoiceChatServablesPostApiResponse,
        LoadVoiceChatModelsVoiceChatServablesPostApiArg
      >({
        query: (queryArg) => ({
          url: `/voice-chat/servables`,
          method: "POST",
          body: queryArg.voiceChatServablesRequest,
        }),
        invalidatesTags: ["voice-chat"],
      }),
      getVoiceChatModelsStatusVoiceChatServablesGet: build.query<
        GetVoiceChatModelsStatusVoiceChatServablesGetApiResponse,
        GetVoiceChatModelsStatusVoiceChatServablesGetApiArg
      >({
        query: (queryArg) => ({
          url: `/voice-chat/servables`,
          params: {
            stt_model_id: queryArg.sttModelId,
            tts_model_id: queryArg.ttsModelId,
            device: queryArg.device,
          },
        }),
        providesTags: ["voice-chat"],
      }),
      createVoiceChatTranscriptionVoiceChatTranscriptionsPost: build.mutation<
        CreateVoiceChatTranscriptionVoiceChatTranscriptionsPostApiResponse,
        CreateVoiceChatTranscriptionVoiceChatTranscriptionsPostApiArg
      >({
        query: (queryArg) => ({
          url: `/voice-chat/transcriptions`,
          method: "POST",
          body: queryArg.bodyCreateVoiceChatTranscriptionVoiceChatTranscriptionsPost,
        }),
        invalidatesTags: ["voice-chat"],
      }),
      createVoiceChatSpeechVoiceChatSpeechPost: build.mutation<
        CreateVoiceChatSpeechVoiceChatSpeechPostApiResponse,
        CreateVoiceChatSpeechVoiceChatSpeechPostApiArg
      >({
        query: (queryArg) => ({
          url: `/voice-chat/speech`,
          method: "POST",
          body: queryArg.voiceChatSpeechRequest,
        }),
        invalidatesTags: ["voice-chat"],
      }),
      toGraph: build.mutation<ToGraphApiResponse, ToGraphApiArg>({
        query: (queryArg) => ({
          url: `/convert/to-graph`,
          method: "POST",
          body: queryArg.pipelineDescription,
        }),
        invalidatesTags: ["convert"],
      }),
      toDescription: build.mutation<
        ToDescriptionApiResponse,
        ToDescriptionApiArg
      >({
        query: (queryArg) => ({
          url: `/convert/to-description`,
          method: "POST",
          body: queryArg.pipelineGraph,
        }),
        invalidatesTags: ["convert"],
      }),
      getDevices: build.query<GetDevicesApiResponse, GetDevicesApiArg>({
        query: () => ({ url: `/devices` }),
        providesTags: ["devices"],
      }),
      getAudioStatuses: build.query<
        GetAudioStatusesApiResponse,
        GetAudioStatusesApiArg
      >({
        query: () => ({ url: `/jobs/audio/status` }),
        providesTags: ["jobs"],
      }),
      getAudioJobStatus: build.query<
        GetAudioJobStatusApiResponse,
        GetAudioJobStatusApiArg
      >({
        query: (queryArg) => ({ url: `/jobs/audio/${queryArg.jobId}/status` }),
        providesTags: ["jobs"],
      }),
      stopAudioJob: build.mutation<StopAudioJobApiResponse, StopAudioJobApiArg>(
        {
          query: (queryArg) => ({
            url: `/jobs/audio/${queryArg.jobId}`,
            method: "DELETE",
          }),
          invalidatesTags: ["jobs"],
        },
      ),
      getPerformanceStatuses: build.query<
        GetPerformanceStatusesApiResponse,
        GetPerformanceStatusesApiArg
      >({
        query: () => ({ url: `/jobs/tests/performance/status` }),
        providesTags: ["jobs"],
      }),
      getPerformanceJobStatus: build.query<
        GetPerformanceJobStatusApiResponse,
        GetPerformanceJobStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/performance/${queryArg.jobId}/status`,
        }),
        providesTags: ["jobs"],
      }),
      getPerformanceJobSummary: build.query<
        GetPerformanceJobSummaryApiResponse,
        GetPerformanceJobSummaryApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/performance/${queryArg.jobId}`,
        }),
        providesTags: ["jobs"],
      }),
      stopPerformanceTestJob: build.mutation<
        StopPerformanceTestJobApiResponse,
        StopPerformanceTestJobApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/performance/${queryArg.jobId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["jobs"],
      }),
      getPerformanceJobMetadataSnapshot: build.query<
        GetPerformanceJobMetadataSnapshotApiResponse,
        GetPerformanceJobMetadataSnapshotApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/performance/${queryArg.jobId}/metadata/${queryArg.pipelineId}/${queryArg.fileIndex}`,
          params: {
            limit: queryArg.limit,
          },
        }),
        providesTags: ["jobs"],
      }),
      streamPerformanceJobMetadata: build.query<
        StreamPerformanceJobMetadataApiResponse,
        StreamPerformanceJobMetadataApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/performance/${queryArg.jobId}/metadata/${queryArg.pipelineId}/${queryArg.fileIndex}/stream`,
        }),
        providesTags: ["jobs"],
      }),
      getDensityStatuses: build.query<
        GetDensityStatusesApiResponse,
        GetDensityStatusesApiArg
      >({
        query: () => ({ url: `/jobs/tests/density/status` }),
        providesTags: ["jobs"],
      }),
      getDensityJobStatus: build.query<
        GetDensityJobStatusApiResponse,
        GetDensityJobStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/density/${queryArg.jobId}/status`,
        }),
        providesTags: ["jobs"],
      }),
      getDensityJobSummary: build.query<
        GetDensityJobSummaryApiResponse,
        GetDensityJobSummaryApiArg
      >({
        query: (queryArg) => ({ url: `/jobs/tests/density/${queryArg.jobId}` }),
        providesTags: ["jobs"],
      }),
      stopDensityTestJob: build.mutation<
        StopDensityTestJobApiResponse,
        StopDensityTestJobApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/density/${queryArg.jobId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["jobs"],
      }),
      getBenchmarkStatuses: build.query<
        GetBenchmarkStatusesApiResponse,
        GetBenchmarkStatusesApiArg
      >({
        query: () => ({ url: `/jobs/tests/benchmark/status` }),
        providesTags: ["jobs"],
      }),
      getBenchmarkJobStatus: build.query<
        GetBenchmarkJobStatusApiResponse,
        GetBenchmarkJobStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/benchmark/${queryArg.jobId}/status`,
        }),
        providesTags: ["jobs"],
      }),
      getBenchmarkJobSummary: build.query<
        GetBenchmarkJobSummaryApiResponse,
        GetBenchmarkJobSummaryApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/benchmark/${queryArg.jobId}`,
        }),
        providesTags: ["jobs"],
      }),
      stopBenchmarkJob: build.mutation<
        StopBenchmarkJobApiResponse,
        StopBenchmarkJobApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/tests/benchmark/${queryArg.jobId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["jobs"],
      }),
      getOptimizationStatuses: build.query<
        GetOptimizationStatusesApiResponse,
        GetOptimizationStatusesApiArg
      >({
        query: () => ({ url: `/jobs/optimization/status` }),
        providesTags: ["jobs"],
      }),
      getOptimizationJobSummary: build.query<
        GetOptimizationJobSummaryApiResponse,
        GetOptimizationJobSummaryApiArg
      >({
        query: (queryArg) => ({ url: `/jobs/optimization/${queryArg.jobId}` }),
        providesTags: ["jobs"],
      }),
      stopOptimizationJob: build.mutation<
        StopOptimizationJobApiResponse,
        StopOptimizationJobApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/optimization/${queryArg.jobId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["jobs"],
      }),
      getOptimizationJobStatus: build.query<
        GetOptimizationJobStatusApiResponse,
        GetOptimizationJobStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/optimization/${queryArg.jobId}/status`,
        }),
        providesTags: ["jobs"],
      }),
      getValidationStatuses: build.query<
        GetValidationStatusesApiResponse,
        GetValidationStatusesApiArg
      >({
        query: () => ({ url: `/jobs/validation/status` }),
        providesTags: ["jobs"],
      }),
      getValidationJobSummary: build.query<
        GetValidationJobSummaryApiResponse,
        GetValidationJobSummaryApiArg
      >({
        query: (queryArg) => ({ url: `/jobs/validation/${queryArg.jobId}` }),
        providesTags: ["jobs"],
      }),
      getValidationJobStatus: build.query<
        GetValidationJobStatusApiResponse,
        GetValidationJobStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/jobs/validation/${queryArg.jobId}/status`,
        }),
        providesTags: ["jobs"],
      }),
      getModelDownloadStatuses: build.query<
        GetModelDownloadStatusesApiResponse,
        GetModelDownloadStatusesApiArg
      >({
        query: () => ({ url: `/jobs/models/status` }),
        providesTags: ["jobs"],
      }),
      getModelDownloadJobSummary: build.query<
        GetModelDownloadJobSummaryApiResponse,
        GetModelDownloadJobSummaryApiArg
      >({
        query: (queryArg) => ({ url: `/jobs/models/${queryArg.jobId}` }),
        providesTags: ["jobs"],
      }),
      getModelDownloadJobStatus: build.query<
        GetModelDownloadJobStatusApiResponse,
        GetModelDownloadJobStatusApiArg
      >({
        query: (queryArg) => ({ url: `/jobs/models/${queryArg.jobId}/status` }),
        providesTags: ["jobs"],
      }),
      getModels: build.query<GetModelsApiResponse, GetModelsApiArg>({
        query: () => ({ url: `/models` }),
        providesTags: ["models"],
      }),
      listHubModels: build.mutation<
        ListHubModelsApiResponse,
        ListHubModelsApiArg
      >({
        query: (queryArg) => ({
          url: `/models/list`,
          method: "POST",
          body: queryArg.modelHubListRequest,
        }),
        invalidatesTags: ["models"],
      }),
      uploadModel: build.mutation<UploadModelApiResponse, UploadModelApiArg>({
        query: (queryArg) => ({
          url: `/models/upload`,
          method: "POST",
          body: queryArg.bodyUploadModel,
        }),
        invalidatesTags: ["models"],
      }),
      startModelDownload: build.mutation<
        StartModelDownloadApiResponse,
        StartModelDownloadApiArg
      >({
        query: (queryArg) => ({
          url: `/models/download`,
          method: "POST",
          body: queryArg.modelDownloadRequest,
        }),
        invalidatesTags: ["models"],
      }),
      checkModelsStatus: build.mutation<
        CheckModelsStatusApiResponse,
        CheckModelsStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/models/check-status`,
          method: "POST",
          body: queryArg.modelCheckStatusRequest,
        }),
        invalidatesTags: ["models"],
      }),
      getPipelineTemplates: build.query<
        GetPipelineTemplatesApiResponse,
        GetPipelineTemplatesApiArg
      >({
        query: () => ({ url: `/pipeline-templates` }),
        providesTags: ["pipeline-templates"],
      }),
      getPipelineTemplate: build.query<
        GetPipelineTemplateApiResponse,
        GetPipelineTemplateApiArg
      >({
        query: (queryArg) => ({
          url: `/pipeline-templates/${queryArg.templateId}`,
        }),
        providesTags: ["pipeline-templates"],
      }),
      getPipelines: build.query<GetPipelinesApiResponse, GetPipelinesApiArg>({
        query: () => ({ url: `/pipelines` }),
        providesTags: ["pipelines"],
      }),
      createPipeline: build.mutation<
        CreatePipelineApiResponse,
        CreatePipelineApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines`,
          method: "POST",
          body: queryArg.pipelineDefinition,
        }),
        invalidatesTags: ["pipelines"],
      }),
      validatePipeline: build.mutation<
        ValidatePipelineApiResponse,
        ValidatePipelineApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/validate`,
          method: "POST",
          body: queryArg.pipelineValidation,
        }),
        invalidatesTags: ["pipelines"],
      }),
      getPipeline: build.query<GetPipelineApiResponse, GetPipelineApiArg>({
        query: (queryArg) => ({ url: `/pipelines/${queryArg.pipelineId}` }),
        providesTags: ["pipelines"],
      }),
      updatePipeline: build.mutation<
        UpdatePipelineApiResponse,
        UpdatePipelineApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}`,
          method: "PATCH",
          body: queryArg.pipelineUpdate,
        }),
        invalidatesTags: ["pipelines"],
      }),
      deletePipeline: build.mutation<
        DeletePipelineApiResponse,
        DeletePipelineApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["pipelines"],
      }),
      optimizeVariant: build.mutation<
        OptimizeVariantApiResponse,
        OptimizeVariantApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}/optimize`,
          method: "POST",
          body: queryArg.pipelineRequestOptimize,
        }),
        invalidatesTags: ["pipelines"],
      }),
      createVariant: build.mutation<
        CreateVariantApiResponse,
        CreateVariantApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants`,
          method: "POST",
          body: queryArg.variantCreate,
        }),
        invalidatesTags: ["pipelines"],
      }),
      deleteVariant: build.mutation<
        DeleteVariantApiResponse,
        DeleteVariantApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["pipelines"],
      }),
      updateVariant: build.mutation<
        UpdateVariantApiResponse,
        UpdateVariantApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}`,
          method: "PATCH",
          body: queryArg.variantUpdate,
        }),
        invalidatesTags: ["pipelines"],
      }),
      convertAdvancedToSimple: build.mutation<
        ConvertAdvancedToSimpleApiResponse,
        ConvertAdvancedToSimpleApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}/convert-to-simple`,
          method: "POST",
          body: queryArg.pipelineGraph,
        }),
        invalidatesTags: ["pipelines"],
      }),
      convertSimpleToAdvanced: build.mutation<
        ConvertSimpleToAdvancedApiResponse,
        ConvertSimpleToAdvancedApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}/convert-to-advanced`,
          method: "POST",
          body: queryArg.pipelineGraph,
        }),
        invalidatesTags: ["pipelines"],
      }),
      exportVariantAsApp: build.mutation<
        ExportVariantAsAppApiResponse,
        ExportVariantAsAppApiArg
      >({
        query: (queryArg) => ({
          url: `/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}/export-app`,
          method: "POST",
        }),
        invalidatesTags: ["pipelines"],
      }),
      runPerformanceTest: build.mutation<
        RunPerformanceTestApiResponse,
        RunPerformanceTestApiArg
      >({
        query: (queryArg) => ({
          url: `/tests/performance`,
          method: "POST",
          body: queryArg.performanceTestSpec,
        }),
        invalidatesTags: ["tests"],
      }),
      runDensityTest: build.mutation<
        RunDensityTestApiResponse,
        RunDensityTestApiArg
      >({
        query: (queryArg) => ({
          url: `/tests/density`,
          method: "POST",
          body: queryArg.densityTestSpec,
        }),
        invalidatesTags: ["tests"],
      }),
      getTimeseriesDataTimeseriesDataGet: build.query<
        GetTimeseriesDataTimeseriesDataGetApiResponse,
        GetTimeseriesDataTimeseriesDataGetApiArg
      >({
        query: (queryArg) => ({
          url: `/timeseries/data`,
          params: {
            limit: queryArg.limit,
          },
        }),
        providesTags: ["timeseries"],
      }),
      streamIngestionTimeseriesIngestionStreamGet: build.query<
        StreamIngestionTimeseriesIngestionStreamGetApiResponse,
        StreamIngestionTimeseriesIngestionStreamGetApiArg
      >({
        query: () => ({ url: `/timeseries/ingestion/stream` }),
        providesTags: ["timeseries"],
      }),
      getDefaultVideoRecordings: build.query<
        GetDefaultVideoRecordingsApiResponse,
        GetDefaultVideoRecordingsApiArg
      >({
        query: () => ({ url: `/videos/default-recordings` }),
        providesTags: ["videos"],
      }),
      startDefaultVideoDownload: build.mutation<
        StartDefaultVideoDownloadApiResponse,
        StartDefaultVideoDownloadApiArg
      >({
        query: (queryArg) => ({
          url: `/videos/download-default`,
          method: "POST",
          body: queryArg.defaultVideoDownloadRequest,
        }),
        invalidatesTags: ["videos"],
      }),
      startDefaultVideoHevcConversion: build.mutation<
        StartDefaultVideoHevcConversionApiResponse,
        StartDefaultVideoHevcConversionApiArg
      >({
        query: (queryArg) => ({
          url: `/videos/convert-hevc`,
          method: "POST",
          body: queryArg.defaultVideoConversionRequest,
        }),
        invalidatesTags: ["videos"],
      }),
      getVideos: build.query<GetVideosApiResponse, GetVideosApiArg>({
        query: () => ({ url: `/videos` }),
        providesTags: ["videos"],
      }),
      checkVideoInputExists: build.query<
        CheckVideoInputExistsApiResponse,
        CheckVideoInputExistsApiArg
      >({
        query: (queryArg) => ({
          url: `/videos/check-video-input-exists`,
          params: {
            filename: queryArg.filename,
          },
        }),
        providesTags: ["videos"],
      }),
      uploadVideo: build.mutation<UploadVideoApiResponse, UploadVideoApiArg>({
        query: (queryArg) => ({
          url: `/videos/upload`,
          method: "POST",
          body: queryArg.bodyUploadVideo,
        }),
        invalidatesTags: ["videos"],
      }),
      getImageSets: build.query<GetImageSetsApiResponse, GetImageSetsApiArg>({
        query: () => ({ url: `/images` }),
        providesTags: ["images"],
      }),
      checkImageSetExists: build.query<
        CheckImageSetExistsApiResponse,
        CheckImageSetExistsApiArg
      >({
        query: (queryArg) => ({
          url: `/images/check-image-set-exists`,
          params: {
            name: queryArg.name,
          },
        }),
        providesTags: ["images"],
      }),
      uploadImageArchive: build.mutation<
        UploadImageArchiveApiResponse,
        UploadImageArchiveApiArg
      >({
        query: (queryArg) => ({
          url: `/images/upload`,
          method: "POST",
          body: queryArg.bodyUploadImageArchive,
        }),
        invalidatesTags: ["images"],
      }),
      listImagesInSet: build.query<
        ListImagesInSetApiResponse,
        ListImagesInSetApiArg
      >({
        query: (queryArg) => ({ url: `/images/${queryArg.name}` }),
        providesTags: ["images"],
      }),
      getCameras: build.query<GetCamerasApiResponse, GetCamerasApiArg>({
        query: () => ({ url: `/cameras` }),
        providesTags: ["cameras"],
      }),
      getCamera: build.query<GetCameraApiResponse, GetCameraApiArg>({
        query: (queryArg) => ({ url: `/cameras/${queryArg.cameraId}` }),
        providesTags: ["cameras"],
      }),
      loadCameraProfiles: build.mutation<
        LoadCameraProfilesApiResponse,
        LoadCameraProfilesApiArg
      >({
        query: (queryArg) => ({
          url: `/cameras/${queryArg.cameraId}/profiles`,
          method: "POST",
          body: queryArg.cameraProfilesRequest,
        }),
        invalidatesTags: ["cameras"],
      }),
      listAudioPipelinesVoicePipelinesGet: build.query<
        ListAudioPipelinesVoicePipelinesGetApiResponse,
        ListAudioPipelinesVoicePipelinesGetApiArg
      >({
        query: () => ({ url: `/voice/pipelines` }),
        providesTags: ["voice"],
      }),
      listAudioRecordingsVoiceRecordingsGet: build.query<
        ListAudioRecordingsVoiceRecordingsGetApiResponse,
        ListAudioRecordingsVoiceRecordingsGetApiArg
      >({
        query: () => ({ url: `/voice/recordings` }),
        providesTags: ["voice"],
      }),
      getAudioRecordingVoiceRecordingsFilenameAudioGet: build.query<
        GetAudioRecordingVoiceRecordingsFilenameAudioGetApiResponse,
        GetAudioRecordingVoiceRecordingsFilenameAudioGetApiArg
      >({
        query: (queryArg) => ({
          url: `/voice/recordings/${queryArg.filename}/audio`,
        }),
        providesTags: ["voice"],
      }),
      listSampleAudioRecordingsVoiceSampleRecordingsGet: build.query<
        ListSampleAudioRecordingsVoiceSampleRecordingsGetApiResponse,
        ListSampleAudioRecordingsVoiceSampleRecordingsGetApiArg
      >({
        query: () => ({ url: `/voice/sample-recordings` }),
        providesTags: ["voice"],
      }),
      downloadSampleAudioRecordingVoiceSampleRecordingsFilenameDownloadPost:
        build.mutation<
          DownloadSampleAudioRecordingVoiceSampleRecordingsFilenameDownloadPostApiResponse,
          DownloadSampleAudioRecordingVoiceSampleRecordingsFilenameDownloadPostApiArg
        >({
          query: (queryArg) => ({
            url: `/voice/sample-recordings/${queryArg.filename}/download`,
            method: "POST",
          }),
          invalidatesTags: ["voice"],
        }),
      runAudioPipelineVariantVoicePipelinesPipelineIdVariantsVariantIdRunsPost:
        build.mutation<
          RunAudioPipelineVariantVoicePipelinesPipelineIdVariantsVariantIdRunsPostApiResponse,
          RunAudioPipelineVariantVoicePipelinesPipelineIdVariantsVariantIdRunsPostApiArg
        >({
          query: (queryArg) => ({
            url: `/voice/pipelines/${queryArg.pipelineId}/variants/${queryArg.variantId}/runs`,
            method: "POST",
            body: queryArg.body,
          }),
          invalidatesTags: ["voice"],
        }),
      getAudioPipelineArtifactVoiceJobsJobIdArtifactGet: build.query<
        GetAudioPipelineArtifactVoiceJobsJobIdArtifactGetApiResponse,
        GetAudioPipelineArtifactVoiceJobsJobIdArtifactGetApiArg
      >({
        query: (queryArg) => ({
          url: `/voice/jobs/${queryArg.jobId}/artifact`,
        }),
        providesTags: ["voice"],
      }),
    }),
    overrideExisting: false,
  });
export { injectedRtkApi as api };
export type GetHealthApiResponse =
  /** status 200 Successful Response */ HealthResponse;
export type GetHealthApiArg = void;
export type GetStatusApiResponse =
  /** status 200 Successful Response */ StatusResponse;
export type GetStatusApiArg = void;
export type GetBenchmarksApiResponse =
  /** status 200 List of benchmark suites with workloads and test cases */ BenchmarkSuite[];
export type GetBenchmarksApiArg = void;
export type GetAllBenchmarkRunsApiResponse =
  /** status 200 List of all suite runs */ BenchmarkSuiteRun[];
export type GetAllBenchmarkRunsApiArg = void;
export type GetBenchmarkSuiteBySlugApiResponse =
  /** status 200 Benchmark suite with workloads and test cases */ BenchmarkSuite;
export type GetBenchmarkSuiteBySlugApiArg = {
  suiteSlug: string;
};
export type RunBenchmarkSuiteApiResponse =
  /** status 202 Benchmark suite job created */ BenchmarkJobResponse;
export type RunBenchmarkSuiteApiArg = {
  suiteSlug: string;
};
export type GetBenchmarkSuiteRunsApiResponse =
  /** status 200 List of suite runs with nested workload and test case runs */ BenchmarkSuiteRun[];
export type GetBenchmarkSuiteRunsApiArg = {
  suiteSlug: string;
};
export type ExportBenchmarkSuiteRunCsvApiResponse =
  /** status 200 CSV file containing workload and test case data */ any;
export type ExportBenchmarkSuiteRunCsvApiArg = {
  suiteSlug: string;
  runId: number;
};
export type GetBenchmarkSuiteRunByIdApiResponse =
  /** status 200 Detailed suite run with nested workload and test case runs */ BenchmarkSuiteRunDetails;
export type GetBenchmarkSuiteRunByIdApiArg = {
  suiteSlug: string;
  runId: number;
};
export type GetBenchmarkTestRunByIdApiResponse =
  /** status 200 Detailed test-case run with test case and suite metadata */ BenchmarkTestCaseRunDetails;
export type GetBenchmarkTestRunByIdApiArg = {
  suiteSlug: string;
  runId: number;
  testRunId: number;
};
export type ListModelsChatModelsGetApiResponse =
  /** status 200 Successful Response */ ChatModelResponse[];
export type ListModelsChatModelsGetApiArg = void;
export type LoadModelChatServablePostApiResponse =
  /** status 202 Successful Response */ ChatServableStatusResponse;
export type LoadModelChatServablePostApiArg = {
  chatServableRequest: ChatServableRequest;
};
export type GetModelStatusChatServableGetApiResponse =
  /** status 200 Successful Response */ ChatServableStatusResponse;
export type GetModelStatusChatServableGetApiArg = {
  modelId: string;
  device: "CPU" | "GPU" | "NPU";
};
export type CreateChatCompletionChatCompletionsPostApiResponse =
  /** status 200 OpenAI-compatible stream of chat completion chunks */ string;
export type CreateChatCompletionChatCompletionsPostApiArg = {
  chatCompletionRequest: ChatCompletionRequest;
};
export type ListRagModelsRagModelsGetApiResponse =
  /** status 200 Successful Response */ RagModelsResponse;
export type ListRagModelsRagModelsGetApiArg = void;
export type LoadRagModelsRagServablesPostApiResponse =
  /** status 202 Successful Response */ RagServablesStatusResponse;
export type LoadRagModelsRagServablesPostApiArg = {
  ragServablesRequest: RagServablesRequest;
};
export type GetRagModelsStatusRagServablesGetApiResponse =
  /** status 200 Successful Response */ RagServablesStatusResponse;
export type GetRagModelsStatusRagServablesGetApiArg = {
  embeddingModelId: string;
  device: "CPU" | "GPU" | "NPU";
  rerankerModelId?: string | null;
};
export type ListRagDocumentsRagDocumentsGetApiResponse =
  /** status 200 Successful Response */ RagDocumentResponse[];
export type ListRagDocumentsRagDocumentsGetApiArg = void;
export type UploadRagDocumentRagDocumentsPostApiResponse =
  /** status 201 Successful Response */ RagDocumentResponse;
export type UploadRagDocumentRagDocumentsPostApiArg = {
  bodyUploadRagDocumentRagDocumentsPost: BodyUploadRagDocumentRagDocumentsPost;
};
export type GetRagDocumentFileRagDocumentsDocumentIdFileGetApiResponse =
  /** status 200 Successful Response */ Blob;
export type GetRagDocumentFileRagDocumentsDocumentIdFileGetApiArg = {
  documentId: string;
};
export type DeleteRagDocumentRagDocumentsDocumentIdDeleteApiResponse = unknown;
export type DeleteRagDocumentRagDocumentsDocumentIdDeleteApiArg = {
  documentId: string;
};
export type CreateRagCompletionRagCompletionsPostApiResponse =
  /** status 200 Sources event followed by OpenAI-compatible completion chunks */ string;
export type CreateRagCompletionRagCompletionsPostApiArg = {
  ragCompletionRequest: RagCompletionRequest;
};
export type ListVoiceChatModelsVoiceChatModelsGetApiResponse =
  /** status 200 Successful Response */ VoiceChatModelsResponse;
export type ListVoiceChatModelsVoiceChatModelsGetApiArg = void;
export type LoadVoiceChatModelsVoiceChatServablesPostApiResponse =
  /** status 202 Successful Response */ VoiceChatServablesStatusResponse;
export type LoadVoiceChatModelsVoiceChatServablesPostApiArg = {
  voiceChatServablesRequest: VoiceChatServablesRequest;
};
export type GetVoiceChatModelsStatusVoiceChatServablesGetApiResponse =
  /** status 200 Successful Response */ VoiceChatServablesStatusResponse;
export type GetVoiceChatModelsStatusVoiceChatServablesGetApiArg = {
  sttModelId: string;
  ttsModelId: string;
  device: "CPU" | "GPU" | "NPU";
};
export type CreateVoiceChatTranscriptionVoiceChatTranscriptionsPostApiResponse =
  /** status 200 Successful Response */ VoiceChatTranscriptionResponse;
export type CreateVoiceChatTranscriptionVoiceChatTranscriptionsPostApiArg = {
  bodyCreateVoiceChatTranscriptionVoiceChatTranscriptionsPost: BodyCreateVoiceChatTranscriptionVoiceChatTranscriptionsPost;
};
export type CreateVoiceChatSpeechVoiceChatSpeechPostApiResponse =
  /** status 200 Successful Response */ Blob;
export type CreateVoiceChatSpeechVoiceChatSpeechPostApiArg = {
  voiceChatSpeechRequest: VoiceChatSpeechRequest;
};
export type ToGraphApiResponse =
  /** status 200 Conversion successful */ PipelineGraphResponse;
export type ToGraphApiArg = {
  pipelineDescription: PipelineDescription;
};
export type ToDescriptionApiResponse =
  /** status 200 Conversion successful */ PipelineDescription;
export type ToDescriptionApiArg = {
  pipelineGraph: PipelineGraph;
};
export type GetDevicesApiResponse =
  /** status 200 List of devices successfully retrieved. */ Device[];
export type GetDevicesApiArg = void;
export type GetAudioStatusesApiResponse =
  /** status 200 Successful Response */ AudioJobSummary[];
export type GetAudioStatusesApiArg = void;
export type GetAudioJobStatusApiResponse =
  /** status 200 Successful Response */ AudioJobStatus;
export type GetAudioJobStatusApiArg = {
  jobId: string;
};
export type StopAudioJobApiResponse =
  /** status 200 Successful Response */ MessageResponse;
export type StopAudioJobApiArg = {
  jobId: string;
};
export type GetPerformanceStatusesApiResponse =
  /** status 200 Successful Response */ PerformanceJobStatus[];
export type GetPerformanceStatusesApiArg = void;
export type GetPerformanceJobStatusApiResponse =
  /** status 200 Successful Response */ PerformanceJobStatus;
export type GetPerformanceJobStatusApiArg = {
  jobId: string;
};
export type GetPerformanceJobSummaryApiResponse =
  /** status 200 Successful Response */ PerformanceJobSummary;
export type GetPerformanceJobSummaryApiArg = {
  jobId: string;
};
export type StopPerformanceTestJobApiResponse =
  /** status 200 Successful Response */ MessageResponse;
export type StopPerformanceTestJobApiArg = {
  jobId: string;
};
export type GetPerformanceJobMetadataSnapshotApiResponse =
  /** status 200 List of metadata records for the specified pipeline stream */ object[];
export type GetPerformanceJobMetadataSnapshotApiArg = {
  jobId: string;
  pipelineId: string;
  fileIndex: number;
  limit?: number;
};
export type StreamPerformanceJobMetadataApiResponse =
  /** status 200 SSE stream of metadata records */ any;
export type StreamPerformanceJobMetadataApiArg = {
  jobId: string;
  pipelineId: string;
  fileIndex: number;
};
export type GetDensityStatusesApiResponse =
  /** status 200 Successful Response */ DensityJobStatus[];
export type GetDensityStatusesApiArg = void;
export type GetDensityJobStatusApiResponse =
  /** status 200 Successful Response */ DensityJobStatus;
export type GetDensityJobStatusApiArg = {
  jobId: string;
};
export type GetDensityJobSummaryApiResponse =
  /** status 200 Successful Response */ DensityJobSummary;
export type GetDensityJobSummaryApiArg = {
  jobId: string;
};
export type StopDensityTestJobApiResponse =
  /** status 200 Successful Response */ MessageResponse;
export type StopDensityTestJobApiArg = {
  jobId: string;
};
export type GetBenchmarkStatusesApiResponse =
  /** status 200 Successful Response */ BenchmarkJobStatus[];
export type GetBenchmarkStatusesApiArg = void;
export type GetBenchmarkJobStatusApiResponse =
  /** status 200 Successful Response */ BenchmarkJobStatus;
export type GetBenchmarkJobStatusApiArg = {
  jobId: string;
};
export type GetBenchmarkJobSummaryApiResponse =
  /** status 200 Successful Response */ BenchmarkJobSummary;
export type GetBenchmarkJobSummaryApiArg = {
  jobId: string;
};
export type StopBenchmarkJobApiResponse =
  /** status 200 Job stopped */ MessageResponse;
export type StopBenchmarkJobApiArg = {
  jobId: string;
};
export type GetOptimizationStatusesApiResponse =
  /** status 200 Successful Response */ OptimizationJobStatus[];
export type GetOptimizationStatusesApiArg = void;
export type GetOptimizationJobSummaryApiResponse =
  /** status 200 Successful Response */ OptimizationJobSummary;
export type GetOptimizationJobSummaryApiArg = {
  jobId: string;
};
export type StopOptimizationJobApiResponse =
  /** status 200 Cancellation requested */ MessageResponse;
export type StopOptimizationJobApiArg = {
  jobId: string;
};
export type GetOptimizationJobStatusApiResponse =
  /** status 200 Successful Response */ OptimizationJobStatus;
export type GetOptimizationJobStatusApiArg = {
  jobId: string;
};
export type GetValidationStatusesApiResponse =
  /** status 200 Successful Response */ ValidationJobStatus[];
export type GetValidationStatusesApiArg = void;
export type GetValidationJobSummaryApiResponse =
  /** status 200 Successful Response */ ValidationJobSummary;
export type GetValidationJobSummaryApiArg = {
  jobId: string;
};
export type GetValidationJobStatusApiResponse =
  /** status 200 Successful Response */ ValidationJobStatus;
export type GetValidationJobStatusApiArg = {
  jobId: string;
};
export type GetModelDownloadStatusesApiResponse =
  /** status 200 Successful Response */ ModelDownloadJobStatus[];
export type GetModelDownloadStatusesApiArg = void;
export type GetModelDownloadJobSummaryApiResponse =
  /** status 200 Successful Response */ ModelDownloadJobSummary;
export type GetModelDownloadJobSummaryApiArg = {
  jobId: string;
};
export type GetModelDownloadJobStatusApiResponse =
  /** status 200 Successful Response */ ModelDownloadJobStatus;
export type GetModelDownloadJobStatusApiArg = {
  jobId: string;
};
export type GetModelsApiResponse =
  /** status 200 List of all installed and available models */ Model[];
export type GetModelsApiArg = void;
export type ListHubModelsApiResponse =
  /** status 200 Successful Response */ ModelHubListResponse;
export type ListHubModelsApiArg = {
  modelHubListRequest: ModelHubListRequest;
};
export type UploadModelApiResponse =
  /** status 200 Successful Response */
  any | /** status 201 Model uploaded successfully */ ModelUploadResponse;
export type UploadModelApiArg = {
  bodyUploadModel: BodyUploadModel;
};
export type StartModelDownloadApiResponse =
  /** status 200 Successful Response */
  | any
  | /** status 202 All requested downloads accepted */ ModelDownloadJobResponse
  | /** status 207 Multi-Status: some downloads accepted, some rejected. Inspect `jobs[<name>].status_code` for per-model outcome. */ ModelDownloadJobResponse;
export type StartModelDownloadApiArg = {
  modelDownloadRequest: ModelDownloadRequest;
};
export type CheckModelsStatusApiResponse =
  /** status 200 Model status check completed */ ModelCheckStatusResponse;
export type CheckModelsStatusApiArg = {
  modelCheckStatusRequest: ModelCheckStatusRequest;
};
export type GetPipelineTemplatesApiResponse =
  /** status 200 List of all available pipeline templates */ Pipeline[];
export type GetPipelineTemplatesApiArg = void;
export type GetPipelineTemplateApiResponse =
  /** status 200 Successful Response */ Pipeline;
export type GetPipelineTemplateApiArg = {
  templateId: string;
};
export type GetPipelinesApiResponse =
  /** status 200 List of all pipelines including predefined and user-created */ Pipeline[];
export type GetPipelinesApiArg = void;
export type CreatePipelineApiResponse =
  /** status 201 Pipeline created */ PipelineCreationResponse;
export type CreatePipelineApiArg = {
  pipelineDefinition: PipelineDefinition;
};
export type ValidatePipelineApiResponse =
  /** status 202 Pipeline validation started */ ValidationJobResponse;
export type ValidatePipelineApiArg = {
  pipelineValidation: PipelineValidation;
};
export type GetPipelineApiResponse =
  /** status 200 Pipeline details retrieved successfully */ Pipeline;
export type GetPipelineApiArg = {
  pipelineId: string;
};
export type UpdatePipelineApiResponse =
  /** status 200 Pipeline successfully updated */ Pipeline;
export type UpdatePipelineApiArg = {
  pipelineId: string;
  pipelineUpdate: PipelineUpdate;
};
export type DeletePipelineApiResponse =
  /** status 200 Pipeline successfully deleted */ MessageResponse;
export type DeletePipelineApiArg = {
  pipelineId: string;
};
export type OptimizeVariantApiResponse =
  /** status 202 Optimization job successfully started */ OptimizationJobResponse;
export type OptimizeVariantApiArg = {
  pipelineId: string;
  variantId: string;
  pipelineRequestOptimize: PipelineRequestOptimize;
};
export type CreateVariantApiResponse =
  /** status 201 Variant successfully created */ Variant;
export type CreateVariantApiArg = {
  pipelineId: string;
  variantCreate: VariantCreate;
};
export type DeleteVariantApiResponse =
  /** status 200 Variant successfully deleted */ MessageResponse;
export type DeleteVariantApiArg = {
  pipelineId: string;
  variantId: string;
};
export type UpdateVariantApiResponse =
  /** status 200 Variant successfully updated */ Variant;
export type UpdateVariantApiArg = {
  pipelineId: string;
  variantId: string;
  variantUpdate: VariantUpdate;
};
export type ConvertAdvancedToSimpleApiResponse =
  /** status 200 Successfully converted to simplified graph */ PipelineGraph;
export type ConvertAdvancedToSimpleApiArg = {
  pipelineId: string;
  variantId: string;
  pipelineGraph: PipelineGraph;
};
export type ConvertSimpleToAdvancedApiResponse =
  /** status 200 Successfully converted to advanced graph */ PipelineGraph;
export type ConvertSimpleToAdvancedApiArg = {
  pipelineId: string;
  variantId: string;
  pipelineGraph: PipelineGraph;
};
export type ExportVariantAsAppApiResponse =
  /** status 200 Zip archive of the app */ Blob;
export type ExportVariantAsAppApiArg = {
  pipelineId: string;
  variantId: string;
};
export type RunPerformanceTestApiResponse =
  /** status 202 Performance test job created */ TestJobResponse;
export type RunPerformanceTestApiArg = {
  performanceTestSpec: PerformanceTestSpec;
};
export type RunDensityTestApiResponse =
  /** status 202 Density test job created */ TestJobResponse;
export type RunDensityTestApiArg = {
  densityTestSpec: DensityTestSpec;
};
export type GetTimeseriesDataTimeseriesDataGetApiResponse =
  /** status 200 Successful Response */ any;
export type GetTimeseriesDataTimeseriesDataGetApiArg = {
  limit?: number;
};
export type StreamIngestionTimeseriesIngestionStreamGetApiResponse =
  /** status 200 Successful Response */ any;
export type StreamIngestionTimeseriesIngestionStreamGetApiArg = void;
export type GetDefaultVideoRecordingsApiResponse =
  /** status 200 Successful Response */ DefaultVideoRecording[];
export type GetDefaultVideoRecordingsApiArg = void;
export type StartDefaultVideoDownloadApiResponse =
  /** status 200 The video is already downloaded or a download is in progress. */
  | DefaultVideoDownloadResponse
  | /** status 202 Successful Response */ DefaultVideoDownloadResponse;
export type StartDefaultVideoDownloadApiArg = {
  defaultVideoDownloadRequest: DefaultVideoDownloadRequest;
};
export type StartDefaultVideoHevcConversionApiResponse =
  /** status 200 The video is already converted, a conversion is running, or no HEVC encoder is available. */
  | DefaultVideoConversionResponse
  | /** status 202 Successful Response */ DefaultVideoConversionResponse;
export type StartDefaultVideoHevcConversionApiArg = {
  defaultVideoConversionRequest: DefaultVideoConversionRequest;
};
export type GetVideosApiResponse =
  /** status 200 Successful Response */ Video[];
export type GetVideosApiArg = void;
export type CheckVideoInputExistsApiResponse =
  /** status 200 Successful Response */ VideoExistsResponse;
export type CheckVideoInputExistsApiArg = {
  /** Video filename to check */
  filename: string;
};
export type UploadVideoApiResponse =
  /** status 201 Successful Response */ Video;
export type UploadVideoApiArg = {
  bodyUploadVideo: BodyUploadVideo;
};
export type GetImageSetsApiResponse =
  /** status 200 Successful Response */ ImageSet[];
export type GetImageSetsApiArg = void;
export type CheckImageSetExistsApiResponse =
  /** status 200 Successful Response */ ImageSetExistsResponse;
export type CheckImageSetExistsApiArg = {
  /** Image set (directory) name to check */
  name: string;
};
export type UploadImageArchiveApiResponse =
  /** status 201 Successful Response */ ImageSet;
export type UploadImageArchiveApiArg = {
  bodyUploadImageArchive: BodyUploadImageArchive;
};
export type ListImagesInSetApiResponse =
  /** status 200 Successful Response */ ImageInfo[];
export type ListImagesInSetApiArg = {
  /** Name of the image set directory */
  name: string;
};
export type GetCamerasApiResponse =
  /** status 200 List of all cameras successfully retrieved. */ Camera[];
export type GetCamerasApiArg = void;
export type GetCameraApiResponse =
  /** status 200 Camera successfully retrieved. */ Camera;
export type GetCameraApiArg = {
  cameraId: string;
};
export type LoadCameraProfilesApiResponse =
  /** status 200 Camera profiles loaded successfully. */ CameraAuthResponse;
export type LoadCameraProfilesApiArg = {
  cameraId: string;
  cameraProfilesRequest: CameraProfilesRequest;
};
export type ListAudioPipelinesVoicePipelinesGetApiResponse =
  /** status 200 Successful Response */ AudioPipelineResponse[];
export type ListAudioPipelinesVoicePipelinesGetApiArg = void;
export type ListAudioRecordingsVoiceRecordingsGetApiResponse =
  /** status 200 Successful Response */ AudioRecordingResponse[];
export type ListAudioRecordingsVoiceRecordingsGetApiArg = void;
export type GetAudioRecordingVoiceRecordingsFilenameAudioGetApiResponse =
  /** status 200 Registered WAV recording */ Blob;
export type GetAudioRecordingVoiceRecordingsFilenameAudioGetApiArg = {
  filename: string;
};
export type ListSampleAudioRecordingsVoiceSampleRecordingsGetApiResponse =
  /** status 200 Successful Response */ SampleAudioRecordingResponse[];
export type ListSampleAudioRecordingsVoiceSampleRecordingsGetApiArg = void;
export type DownloadSampleAudioRecordingVoiceSampleRecordingsFilenameDownloadPostApiResponse =
  /** status 200 Successful Response */ SampleAudioRecordingResponse;
export type DownloadSampleAudioRecordingVoiceSampleRecordingsFilenameDownloadPostApiArg =
  {
    filename: string;
  };
export type RunAudioPipelineVariantVoicePipelinesPipelineIdVariantsVariantIdRunsPostApiResponse =
  /** status 202 Successful Response */ AudioPipelineJobStartResponse;
export type RunAudioPipelineVariantVoicePipelinesPipelineIdVariantsVariantIdRunsPostApiArg =
  {
    pipelineId: string;
    variantId: string;
    body:
      | {
          /** Text to synthesize, from 1 to 200 characters. */
          input: string;
          /** Supported voice selected for speech synthesis. */
          voice:
            | "Ryan"
            | "Miles"
            | "Aaron"
            | "Nora"
            | "Elena"
            | "Kabir"
            | "Angus";
        }
      | {
          /** Registered recording filename. */
          recording: string;
          /** Two-letter lowercase transcription language code. */
          language: string;
        };
  };
export type GetAudioPipelineArtifactVoiceJobsJobIdArtifactGetApiResponse =
  /** status 200 Generated speech WAV */ Blob;
export type GetAudioPipelineArtifactVoiceJobsJobIdArtifactGetApiArg = {
  jobId: string;
};
export type HealthResponse = {
  healthy: boolean;
};
export type AppStatus = "starting" | "initializing" | "ready" | "shutdown";
export type StatusResponse = {
  status: AppStatus;
  message: string | null;
  ready: boolean;
  version: string;
  revision: string;
};
export type BenchmarkTestCase = {
  id: number;
  variant_id: string;
  streams: number;
};
export type BenchmarkWorkload = {
  id: number;
  pipeline_id: string;
  variants: string;
  test_cases: BenchmarkTestCase[];
};
export type BenchmarkSuite = {
  id: number;
  slug: string;
  name: string;
  description: string;
  created_at: string;
  last_run_at: string;
  workloads: BenchmarkWorkload[];
};
export type MessageResponse = {
  /** Human-readable error or status message. */
  message: string;
};
export type BenchmarkTestCaseRunStatus =
  | "created"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "skipped";
export type BenchmarkSuiteRun = {
  id: number;
  suite_id: number;
  suite_slug: string;
  suite_name: string;
  suite_description: string;
  status: BenchmarkTestCaseRunStatus;
  score_total: number | null;
  score_performance: number | null;
  score_efficiency: number | null;
  start_time: number;
  execution_time: number | null;
  job_id: string;
  total_test_cases: number;
  passed_test_cases: number;
};
export type ValidationError = {
  loc: (string | number)[];
  msg: string;
  type: string;
  input?: any;
  ctx?: object;
};
export type HttpValidationError = {
  detail?: ValidationError[];
};
export type BenchmarkJobResponse = {
  /** Identifier of the created benchmark job. */
  job_id: string;
};
export type BenchmarkTestCaseRun = {
  id: number;
  test_case_id: number;
  variant_id: string;
  streams: number;
  workload_run_id: number;
  start_time: number | null;
  execution_time: number | null;
  total_fps: number | null;
  per_stream_fps: number | null;
  cpu_usage: number | null;
  gpu_usage: number | null;
  npu_usage: number | null;
  media_usage: number | null;
  memory_usage: number | null;
  power_usage: number | null;
  latency_avg_ms: number | null;
  latency_avg_stddev_ms: number | null;
  latency_max_ms: number | null;
  latency_max_stddev_ms: number | null;
  latency_min_ms: number | null;
  latency_min_stddev_ms: number | null;
  score_total: number | null;
  score_performance: number | null;
  score_efficiency: number | null;
  metrics: string | null;
  job_id: string;
  status: BenchmarkTestCaseRunStatus;
};
export type BenchmarkWorkloadRun = {
  id: number;
  workload_id: number;
  pipeline_id: string;
  suite_run_id: number;
  status: BenchmarkTestCaseRunStatus;
  score_total: number | null;
  score_performance: number | null;
  score_efficiency: number | null;
  start_time: number | null;
  execution_time: number | null;
  test_case_runs: BenchmarkTestCaseRun[];
  total_test_cases: number;
  passed_test_cases: number;
  failed_test_cases: number;
  pass_rate: number;
};
export type BenchmarkSuiteRunDetails = {
  id: number;
  suite_id: number;
  suite_slug: string;
  suite_name: string;
  suite_description: string;
  status: BenchmarkTestCaseRunStatus;
  score_total: number | null;
  score_performance: number | null;
  score_efficiency: number | null;
  start_time: number;
  execution_time: number | null;
  job_id: string;
  total_test_cases: number;
  passed_test_cases: number;
  workload_runs: BenchmarkWorkloadRun[];
};
export type BenchmarkSuiteRef = {
  id: number;
  slug: string;
  name: string;
  description: string;
};
export type BenchmarkTestCaseRunDetails = {
  id: number;
  test_case_id: number;
  variant_id: string;
  streams: number;
  workload_run_id: number;
  start_time: number | null;
  execution_time: number | null;
  total_fps: number | null;
  per_stream_fps: number | null;
  cpu_usage: number | null;
  gpu_usage: number | null;
  npu_usage: number | null;
  media_usage: number | null;
  memory_usage: number | null;
  power_usage: number | null;
  latency_avg_ms: number | null;
  latency_avg_stddev_ms: number | null;
  latency_max_ms: number | null;
  latency_max_stddev_ms: number | null;
  latency_min_ms: number | null;
  latency_min_stddev_ms: number | null;
  score_total: number | null;
  score_performance: number | null;
  score_efficiency: number | null;
  metrics: string | null;
  job_id: string;
  status: BenchmarkTestCaseRunStatus;
  suite_run_id: number;
  workload_id: number;
  pipeline_id: string;
  test_case: BenchmarkTestCase;
  suite: BenchmarkSuiteRef;
};
export type ChatModelResponse = {
  /** Model directory relative to the models directory. */
  id: string;
  /** Model name derived from the directory layout. */
  name: string;
  /** Weight precision. */
  precision?: string | null;
  /** Where the model files came from. */
  source: "model-download" | "huggingface" | "other";
};
export type ChatServableState =
  | "NOT_LOADED"
  | "LOADING"
  | "AVAILABLE"
  | "FAILED"
  | "UNAVAILABLE";
export type ChatServableStatusResponse = {
  /** Model id. */
  model_id: string;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
  /** Servable name used in OVMS. */
  servable: string;
  /** Servable state. */
  state: ChatServableState;
  /** Error reported by OVMS. */
  error?: string | null;
};
export type ChatServableRequest = {
  /** Model id. */
  model_id: string;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
};
export type ChatMessage = {
  /** Author role. */
  role: "system" | "user" | "assistant";
  /** Message text. */
  content: string;
};
export type ChatCompletionRequest = {
  /** Model id. */
  model_id: string;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
  /** Conversation, oldest first. */
  messages: ChatMessage[];
  temperature?: number;
  top_p?: number;
  max_tokens?: number;
  enable_thinking?: boolean;
};
export type RagModelsResponse = {
  /** Embedding models. */
  embedding: ChatModelResponse[];
  /** Reranker models. */
  reranker: ChatModelResponse[];
};
export type RagServablesStatusResponse = {
  embedding: ChatServableStatusResponse;
  reranker?: ChatServableStatusResponse | null;
};
export type RagServablesRequest = {
  embedding_model_id: string;
  reranker_model_id?: string | null;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
};
export type RagDocumentResponse = {
  id: string;
  filename: string;
  pages: number;
  chunks: number;
  embedding_model_id: string;
  created_at: string;
};
export type BodyUploadRagDocumentRagDocumentsPost = {
  /** PDF document */
  file: string;
  embedding_model_id: string;
  device: "CPU" | "GPU" | "NPU";
};
export type RagCompletionRequest = {
  /** Model id. */
  model_id: string;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
  /** Conversation, oldest first. */
  messages: ChatMessage[];
  temperature?: number;
  top_p?: number;
  max_tokens?: number;
  enable_thinking?: boolean;
  embedding_model_id: string;
  reranker_model_id?: string | null;
  /** Retrieval device. */
  retrieval_device: "CPU" | "GPU" | "NPU";
  top_k?: number;
  top_n?: number;
};
export type VoiceChatModelResponse = {
  /** Model directory relative to the models directory. */
  id: string;
  /** Model name derived from the directory layout. */
  name: string;
  /** Weight precision. */
  precision?: string | null;
  /** Where the model files came from. */
  source: "model-download" | "huggingface" | "other";
  /** Bundled voices. */
  voices?: string[];
};
export type VoiceChatModelsResponse = {
  speech_to_text: VoiceChatModelResponse[];
  text_to_speech: VoiceChatModelResponse[];
};
export type VoiceChatServablesStatusResponse = {
  speech_to_text: ChatServableStatusResponse;
  text_to_speech: ChatServableStatusResponse;
};
export type VoiceChatServablesRequest = {
  stt_model_id: string;
  tts_model_id: string;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
};
export type VoiceChatTranscriptionResponse = {
  /** Recognized text. */
  text: string;
};
export type BodyCreateVoiceChatTranscriptionVoiceChatTranscriptionsPost = {
  /** WAV recording */
  file: string;
  model_id: string;
  device: "CPU" | "GPU" | "NPU";
  language?: string | null;
};
export type VoiceChatSpeechRequest = {
  model_id: string;
  /** Inference device. */
  device: "CPU" | "GPU" | "NPU";
  /** Text to speak. */
  input: string;
  /** Voice name. */
  voice?: string | null;
};
export type Node = {
  id: string;
  type: string;
  data: {
    [key: string]: string;
  };
};
export type Edge = {
  id: string;
  source: string;
  target: string;
};
export type PipelineGraph = {
  /** Logical CPU ids every stream of this graph is pinned to. Empty uses test-level pinning. */
  cpu_pinning?: number[];
  /** List of pipeline nodes. */
  nodes: Node[];
  /** List of directed edges between nodes. */
  edges: Edge[];
};
export type PipelineGraphResponse = {
  /** Advanced graph view with all pipeline elements including technical plumbing. */
  pipeline_graph: PipelineGraph;
  /** Simplified graph view showing only sources, inference nodes, and sinks. */
  pipeline_graph_simple: PipelineGraph;
};
export type PipelineDescription = {
  /** GStreamer pipeline string with elements separated by '!'. */
  pipeline_description: string;
};
export type DeviceType = "DISCRETE" | "INTEGRATED";
export type DeviceFamily = "CPU" | "GPU" | "NPU";
export type CpuTopologySource = "sysfs_pmu" | "sysfs_cache" | "uniform";
export type CpuCoreType = "P" | "E" | "LPE" | "UNIFORM";
export type CpuCore = {
  cpu: number;
  core_type: CpuCoreType;
  core_id: number;
};
export type CpuTopology = {
  is_hybrid: boolean;
  source: CpuTopologySource;
  cores: CpuCore[];
};
export type Device = {
  device_name: string;
  full_device_name: string;
  device_type: DeviceType;
  device_family: DeviceFamily;
  gpu_id: number | null;
  cpu_topology?: CpuTopology | null;
};
export type AudioJobState = "RUNNING" | "COMPLETED" | "FAILED";
export type AudioJobSummary = {
  /** Audio job identifier. */
  id: string;
  /** Identifier of the executed audio pipeline. */
  pipeline_id: string;
  /** Human-readable pipeline name. */
  pipeline_name: string;
  /** Speech conversion operation. */
  operation: "speech_to_text" | "text_to_speech";
  /** Identifier of the selected execution variant. */
  variant_id: string;
  /** Human-readable execution variant name. */
  variant_name: string;
  /** Inference device selected for the run. */
  device: "CPU" | "GPU" | "NPU";
  /** Current audio job state. */
  state: AudioJobState;
  /** Job creation timestamp in UTC. */
  created_at: string;
  /** Last state transition timestamp in UTC. */
  modified_at: string;
  /** Speech-service round-trip time in milliseconds, when available. */
  service_round_trip_ms?: number | null;
  /** Whether an audio artifact is associated with the job. */
  artifact_available: boolean;
  /** Sanitized execution failure message, if any. */
  error?: string | null;
};
export type AudioJobStatus = {
  /** Audio job identifier. */
  id: string;
  /** Identifier of the executed audio pipeline. */
  pipeline_id: string;
  /** Human-readable pipeline name. */
  pipeline_name: string;
  /** Speech conversion operation. */
  operation: "speech_to_text" | "text_to_speech";
  /** Identifier of the selected execution variant. */
  variant_id: string;
  /** Human-readable execution variant name. */
  variant_name: string;
  /** Inference device selected for the run. */
  device: "CPU" | "GPU" | "NPU";
  /** Current audio job state. */
  state: AudioJobState;
  /** Job creation timestamp in UTC. */
  created_at: string;
  /** Last state transition timestamp in UTC. */
  modified_at: string;
  /** Speech-service round-trip time in milliseconds, when available. */
  service_round_trip_ms?: number | null;
  /** Whether an audio artifact is associated with the job. */
  artifact_available: boolean;
  /** Sanitized execution failure message, if any. */
  error?: string | null;
  /** Recognized text for a successful speech-to-text run, otherwise null. */
  transcript?: string | null;
  /** Public URL of generated speech audio, otherwise null. */
  artifact_url?: string | null;
};
export type TestJobState = "RUNNING" | "COMPLETED" | "FAILED";
export type PipelineStreamSpec = {
  /** Pipeline identifier - variant path or synthetic graph ID. */
  id: string;
  /** Number of streams allocated to this pipeline. */
  streams: number;
  /** Stable, stream-unique identifiers for every stream started by this pipeline, in the order streams were created. Each entry has the format `{source_name}__{sink_name}` where both parts are the GStreamer `name` properties applied to the main source and main sink of the stream. These ids are also the keys used in the job's `latency_tracer_metrics` map. The length always equals `streams`. */
  streams_ids?: string[];
};
export type LatencyMetrics = {
  /** Total length of the tracer windows merged into this sample, in ms (about one export period). */
  interval_ms: number;
  /** Mean per-frame latency over the window, in ms: the time from the source element's output to the push into the sink (the sink's own work excluded). */
  avg_ms: number;
  /** Minimum per-frame latency in the window, in ms: the time from the source element's output to the push into the sink (the sink's own work excluded). */
  min_ms: number;
  /** Maximum per-frame latency in the window, in ms: the time from the source element's output to the push into the sink (the sink's own work excluded). */
  max_ms: number;
  /** Deprecated: mean time between output frames in the window, in ms (frame period, = 1000 / fps). It is NOT a frame latency - use `avg_ms` (mean) and `max_ms`. */
  latency_ms: number;
};
export type PipelineEvent = {
  timestamp_ms: number;
  source: string;
  text: string;
  element?: string | null;
  pts_seconds?: number | null;
  prompt?: string | null;
};
export type PerformanceJobStatus = {
  id: string;
  start_time: number;
  elapsed_time: number;
  state: TestJobState;
  details: string[];
  total_fps: number | null;
  per_stream_fps: number | null;
  total_streams: number | null;
  streams_per_pipeline: PipelineStreamSpec[] | null;
  video_output_paths: {
    [key: string]: string[];
  } | null;
  /** FPS of the slowest stream. A density test passes a stream count only if this reaches `fps_floor`. `null` when no per-stream FPS was measured; `per_stream_fps` is then the only measure. */
  min_stream_fps?: number | null;
  /** Last observed DLStreamer `latency_tracer` sample per stream, keyed by `stream_id` (`{source_name}__{sink_name}`). `null` when no latency samples were read: the job was executed with `execution_config.enable_latency_metrics=false`, or latency was requested but DL Streamer Pipeline Server runs without the latency tracer (the job's `details` then say so). An empty object `{}` means samples were read but none arrived — for example when the pipeline stopped before the server's first export. */
  latency_tracer_metrics?: {
    [key: string]: LatencyMetrics;
  } | null;
  live_stream_urls: {
    [key: string]: string;
  } | null;
  metadata_stream_urls: {
    [key: string]: string[];
  } | null;
  /** Most recent live pipeline events (oldest first, bounded), e.g. a `gvaproximitytrigger_py` trigger firing or a `gvagenai` answer. */
  events?: PipelineEvent[];
};
export type PerformanceJobSummary = {
  id: string;
  request: {
    [key: string]: any;
  };
};
export type DensityJobStatus = {
  id: string;
  start_time: number;
  elapsed_time: number;
  state: TestJobState;
  details: string[];
  total_fps: number | null;
  per_stream_fps: number | null;
  total_streams: number | null;
  streams_per_pipeline: PipelineStreamSpec[] | null;
  video_output_paths: {
    [key: string]: string[];
  } | null;
  /** FPS of the slowest stream. A density test passes a stream count only if this reaches `fps_floor`. `null` when no per-stream FPS was measured; `per_stream_fps` is then the only measure. */
  min_stream_fps?: number | null;
  /** Last observed DLStreamer `latency_tracer` sample per stream, keyed by `stream_id` (`{source_name}__{sink_name}`). `null` when no latency samples were read: the job was executed with `execution_config.enable_latency_metrics=false`, or latency was requested but DL Streamer Pipeline Server runs without the latency tracer (the job's `details` then say so). An empty object `{}` means samples were read but none arrived — for example when the pipeline stopped before the server's first export. */
  latency_tracer_metrics?: {
    [key: string]: LatencyMetrics;
  } | null;
};
export type DensityJobSummary = {
  id: string;
  request: {
    [key: string]: any;
  };
};
export type BenchmarkJobStatus = {
  id: string;
  suite_slug: string;
  suite_run_id: number;
  start_time: number;
  elapsed_time: number;
  state: TestJobState;
  details: string[];
  total_test_cases: number;
  completed_test_cases: number;
  current_test_case_run_id: number | null;
  current_performance_job_id: string | null;
};
export type BenchmarkJobSummary = {
  id: string;
  suite_slug: string;
  suite_run_id: number;
};
export type OptimizationType = "preprocess" | "optimize";
export type OptimizationJobState = "RUNNING" | "COMPLETED" | "FAILED";
export type OptimizationJobStatus = {
  id: string;
  type: OptimizationType | null;
  start_time: number;
  elapsed_time: number;
  state: OptimizationJobState;
  details: string[];
  total_fps: number | null;
  original_pipeline_graph: PipelineGraph;
  original_pipeline_graph_simple: PipelineGraph;
  optimized_pipeline_graph: PipelineGraph | null;
  optimized_pipeline_graph_simple: PipelineGraph | null;
  original_pipeline_description: string;
  optimized_pipeline_description: string | null;
};
export type PipelineRequestOptimize = {
  type: OptimizationType;
  parameters: {
    [key: string]: any;
  } | null;
};
export type OptimizationJobSummary = {
  id: string;
  request: PipelineRequestOptimize;
};
export type ValidationJobState = "RUNNING" | "COMPLETED" | "FAILED";
export type ValidationJobStatus = {
  id: string;
  start_time: number;
  elapsed_time: number;
  state: ValidationJobState;
  details: string[];
  is_valid: boolean | null;
};
export type PipelineValidation = {
  pipeline_graph: PipelineGraph;
  parameters?: {
    [key: string]: any;
  } | null;
};
export type ValidationJobSummary = {
  id: string;
  request: PipelineValidation;
};
export type ModelSource =
  | "huggingface"
  | "ultralytics"
  | "pipeline-zoo-models"
  | "omz"
  | "geti"
  | "custom";
export type ModelDownloadJobState = "RUNNING" | "COMPLETED" | "FAILED";
export type ModelDownloadJobStatus = {
  id: string;
  model_name: string;
  source: ModelSource;
  start_time: number;
  elapsed_time: number;
  state: ModelDownloadJobState;
  details: string[];
  progress_message?: string | null;
  model_path?: string | null;
};
export type ModelDownloadJobSummary = {
  id: string;
  model_name: string;
  source: ModelSource;
};
export type ModelCategory =
  | "image_classification"
  | "object_detection"
  | "image_segmentation"
  | "pose_estimation"
  | "vision_language_models"
  | "large_language_models"
  | "automatic_speech_recognition"
  | "text_to_speech"
  | "text_embedding"
  | "text_reranking";
export type ModelInstallStatus =
  | "installed"
  | "not_installed"
  | "installing"
  | "failed";
export type ModelVariant = {
  /** Stable variant identifier. */
  name: string;
  /** Human-readable variant label including precision suffix. */
  display_name: string;
  /** Precision label. */
  precision: string;
  /** Whether the underlying artefacts for this exact variant are present on disk. */
  installed?: boolean;
};
export type ModelGated = "false" | "auto" | "manual";
export type Model = {
  /** Internal model identifier. */
  name: string;
  /** Human-readable model name. */
  display_name: string;
  /** Human-readable explanation of what the model detects or classifies, or null when not provided. */
  description?: string | null;
  /** Logical model category, or null when unknown. */
  category?: ModelCategory | null;
  /** Upstream hub the model is downloaded from. */
  source: ModelSource;
  /** Current install status of the model on the local disk. */
  install_status: ModelInstallStatus;
  /** Selectable variants (one per precision / model-proc). */
  variants?: ModelVariant[];
  /** List of predefined-pipeline ids that reference this model. Non-empty means the model is recommended. */
  used_by_pipelines?: string[];
  /** Whether at least one predefined pipeline references this model. The Models page uses this flag to pre-select recommended models in the bulk-install UI. */
  default?: boolean;
  /** Comma-separated list of devices on which the model cannot run (e.g. 'NPU'), or null when no restrictions exist. */
  unsupported_devices?: string | null;
  /** URL of the model page on its upstream hub (currently only Hugging Face), or null when not available. */
  link?: string | null;
  /** Hugging Face gating mode, or null when unknown or not applicable (non-Hugging Face models). */
  gated?: ModelGated | null;
  /** License of the model (e.g. 'AGPL-3.0'), or null when unknown. */
  license?: string | null;
};
export type ModelHubListResponse = {
  hub: string;
  items: {
    [key: string]: any;
  }[];
  /** Number of items returned in this response. */
  count?: number | null;
  /** Total number of items available, when the hub reports it. */
  total?: number | null;
  limit: number;
  offset: number;
  /** Whether another page is available. */
  has_more?: boolean | null;
  /** Offset to request the next page, when available. */
  next_offset?: number | null;
};
export type ModelHubListRequest = {
  /** Model hub to search, such as huggingface. */
  hub: string;
  /** Hub-specific listing filters, such as author, search, or tags. */
  filters?: {
    [key: string]: any;
  };
  limit?: number;
  offset?: number;
  /** Optional Base64-encoded connection overrides for this request. */
  override_credentials?: {
    [key: string]: string;
  } | null;
};
export type ModelUploadResponse = {
  /** Newly registered model entry. */
  model: Model;
};
export type BodyUploadModel = {
  model_name: string;
  category: ModelCategory;
  file: string;
  description?: string | null;
  license?: string | null;
};
export type ModelDownloadJobItem = {
  /** Model name. */
  name: string;
  /** Identifier of the created model-download job, or null when the request was rejected for this model. */
  job_id?: string | null;
  /** HTTP-like per-model status code. */
  status_code: number;
  /** Human-readable status description. */
  message: string;
};
export type ModelDownloadJobResponse = {
  /** Per-model outcome keyed by the requested model name. */
  jobs: {
    [key: string]: ModelDownloadJobItem;
  };
};
export type ModelDownloadRequest = {
  /** List of supported-model names to install. Must be non-empty and unique. */
  names: string[];
  /** Upstream hub used for names not found in the model catalog. */
  hub?: ModelSource | null;
  /** Model category, required when `hub` is `huggingface` or `geti` (ignored for other hubs). */
  category?: ModelCategory | null;
  /** Gating mode of the hub model, stored on the registered model (null when unknown). */
  gated?: ModelGated | null;
  /** License of the hub model, stored on the registered model (null when unknown). */
  license?: string | null;
};
export type ModelStatusItem = {
  /** Internal model identifier. */
  name: string;
  /** Human-readable model name. */
  display_name: string;
  /** Current install status of the model. */
  install_status: ModelInstallStatus;
};
export type ModelCheckStatusResponse = {
  /** List of model status items for requested display names. */
  models?: ModelStatusItem[];
};
export type ModelCheckStatusRequest = {
  /** Non-empty list of model display names to check. */
  display_names: string[];
};
export type PipelineSource = "PREDEFINED" | "USER_CREATED" | "TEMPLATE";
export type PipelineType = "vision" | "time_series";
export type Variant = {
  /** Unique variant identifier generated by the backend. */
  id: string;
  /** Variant name identifying the hardware target. */
  name: string;
  /** Whether the variant is read-only. Can only be true for PREDEFINED or TEMPLATE pipelines. */
  read_only?: boolean;
  /** Advanced graph view with all pipeline elements for this variant. */
  pipeline_graph: PipelineGraph;
  /** Simplified graph view for this variant. */
  pipeline_graph_simple: PipelineGraph;
  /** Whether the advanced graph only decodes media (decodebin3) without inference elements. Pinned media-only graphs decode on VDBox. Set by backend only. */
  media_only?: boolean;
  /** Creation timestamp as UTC datetime. Set by backend only. */
  created_at: string;
  /** Last modification timestamp as UTC datetime. Set by backend only. */
  modified_at: string;
};
export type Pipeline = {
  id: string;
  name: string;
  description: string;
  source: PipelineSource;
  /** Pipeline type: 'vision' for video/image pipelines, 'time_series' for time-series analytics pipelines. */
  type?: PipelineType;
  /** List of tags for categorizing the pipeline. */
  tags?: string[];
  /** List of pipeline variants for different hardware targets. */
  variants: Variant[];
  /** Base64-encoded thumbnail image. Only for PREDEFINED pipelines. Redacted in logs. */
  thumbnail?: string | null;
  /** Creation timestamp as UTC datetime. Set by backend only. */
  created_at: string;
  /** Last modification timestamp as UTC datetime. Set by backend only. */
  modified_at: string;
};
export type PipelineCreationResponse = {
  id: string;
};
export type VariantCreate = {
  /** Variant name identifying the hardware target. */
  name: string;
  /** Advanced graph view with all pipeline elements for this variant. */
  pipeline_graph: PipelineGraph;
  /** Simplified graph view for this variant. */
  pipeline_graph_simple: PipelineGraph;
};
export type PipelineDefinition = {
  /** Non-empty pipeline name. */
  name: string;
  /** Non-empty human-readable text describing what the pipeline does. */
  description: string;
  source?: PipelineSource;
  /** Pipeline type: 'vision' for video/image pipelines, 'time_series' for time-series analytics pipelines. */
  type?: PipelineType;
  /** List of tags for categorizing the pipeline. */
  tags?: string[];
  /** List of pipeline variants for different hardware targets. */
  variants: VariantCreate[];
};
export type ValidationJobResponse = {
  /** Identifier of the created validation job. */
  job_id: string;
};
export type PipelineUpdate = {
  name?: string | null;
  description?: string | null;
  tags?: string[] | null;
};
export type OptimizationJobResponse = {
  /** Identifier of the created optimization job. */
  job_id: string;
};
export type VariantUpdate = {
  /** New variant name. */
  name?: string | null;
  /** New advanced graph (mutually exclusive with pipeline_graph_simple). */
  pipeline_graph?: PipelineGraph | null;
  /** New simplified graph (mutually exclusive with pipeline_graph). */
  pipeline_graph_simple?: PipelineGraph | null;
};
export type TestJobResponse = {
  /** Identifier of the created test job. */
  job_id: string;
};
export type PipelineDescriptionSource = {
  source?: "description";
  /** GStreamer pipeline string with elements separated by '!'. */
  pipeline_description: string;
  /** Optional custom identifier for pipeline description. Must be URL-safe. */
  description_id?: string | null;
};
export type GraphInline = {
  source?: "graph";
  /** Optional custom identifier for inline graph. Must be URL-safe. */
  graph_id?: string | null;
  /** Inline pipeline graph to use for the test. */
  pipeline_graph: PipelineGraph;
};
export type VariantReference = {
  source?: "variant";
  /** ID of the pipeline containing the variant. */
  pipeline_id: string;
  /** ID of the variant within the pipeline. */
  variant_id: string;
};
export type PipelinePerformanceSpec = {
  /** Graph source - either a reference to existing variant or inline graph. */
  pipeline:
    | ({
        source: "description";
      } & PipelineDescriptionSource)
    | ({
        source: "graph";
      } & GraphInline)
    | ({
        source: "variant";
      } & VariantReference);
  /** Number of parallel streams for this pipeline. */
  streams?: number;
};
export type OutputMode = "disabled" | "file" | "live_stream";
export type MetadataMode = "disabled" | "file";
export type ExecutionConfig = {
  /** Mode for pipeline output generation. */
  output_mode?: OutputMode;
  /** Maximum runtime in seconds (0 = run until EOS, >0 = time limit with looping for live_stream/disabled). */
  max_runtime?: number;
  /** Metadata publishing mode. 'disabled' (default): no metadata produced. 'file': gvametapublish elements write JSON-Lines metadata, available via SSE endpoints. */
  metadata_mode?: MetadataMode;
  /** When true, the job reports DLStreamer `latency_tracer` samples per stream in `latency_tracer_metrics`. This flag does not start the tracer: DL Streamer Pipeline Server runs it for every pipeline when configured server-wide (`DLSPS2_GST_TRACERS` with `post-metrics=true`, and `DLSPS2_OTEL=true`), and ViPPET only reads the samples the server exports to metrics-manager. If the server is not configured that way, the test runs without latency metrics and the job's `details` say so. When false (default), no latency samples are read. */
  enable_latency_metrics?: boolean;
  /** Logical CPU ids the pipeline is pinned to, as reported by `GET /devices` in `cpu_topology.cores[].cpu`. An empty list (default) disables pinning and lets the pipeline run on every CPU available to the service. Ids are de-duplicated and sorted; ids the service itself cannot run on are rejected. */
  pinned_cpu_cores?: number[];
};
export type PerformanceTestSpec = {
  /** List of pipelines with number of streams for each. */
  pipeline_performance_specs: PipelinePerformanceSpec[];
  /** Execution configuration for output and runtime. */
  execution_config?: ExecutionConfig;
};
export type PipelineDensitySpec = {
  /** Graph source - either a reference to existing variant or inline graph. */
  pipeline:
    | ({
        source: "description";
      } & PipelineDescriptionSource)
    | ({
        source: "graph";
      } & GraphInline)
    | ({
        source: "variant";
      } & VariantReference);
  /** Relative share of total streams for this pipeline (percentage). Used only in classic density mode (when no spec sets 'streams'). Ignored in mixed-density mode. */
  stream_rate?: number;
  /** Fixed input stream count for this pipeline. When set on exactly one of two specs, the request switches to mixed-density mode: this pipeline is pinned to 'streams' and the other pipeline is incremented by the benchmark algorithm. Leave unset for classic density mode. */
  streams?: number | null;
};
export type DensityTestSpec = {
  /** Minimum acceptable FPS per stream. */
  fps_floor: number;
  /** List of pipelines. In classic density mode every spec carries `stream_rate` and the values must sum to 100. In mixed-density mode the list must contain exactly two specs and exactly one of them must set `streams` (the fixed pipeline). */
  pipeline_density_specs: PipelineDensitySpec[];
  /** Execution configuration for output and runtime. */
  execution_config?: ExecutionConfig;
};
export type DefaultVideoDownloadState =
  | "available"
  | "queued"
  | "downloading"
  | "downloaded"
  | "failed"
  | "conflict";
export type DefaultVideoConversionState =
  | "not_converted"
  | "queued"
  | "converting"
  | "converted"
  | "failed"
  | "conflict"
  | "unsupported";
export type DefaultVideoRecording = {
  filename: string;
  source: string;
  status: DefaultVideoDownloadState;
  hevc_filename: string;
  conversion_status: DefaultVideoConversionState;
};
export type DefaultVideoDownloadResponse = {
  filename: string;
  status: DefaultVideoDownloadState;
};
export type DefaultVideoDownloadRequest = {
  filename: string;
};
export type DefaultVideoConversionResponse = {
  filename: string;
  hevc_filename: string;
  status: DefaultVideoConversionState;
};
export type DefaultVideoConversionRequest = {
  filename: string;
};
export type VideoSource = "auto" | "uploaded";
export type Video = {
  filename: string;
  width: number;
  height: number;
  fps: number;
  frame_count: number;
  codec: string;
  duration: number;
  /** Origin of the video on disk: 'auto' (auto-downloaded) or 'uploaded' (user-uploaded). */
  source?: VideoSource;
  /** Location of the file prefixed with its source directory name, for example 'auto/traffic_1080p_h264.mp4' or 'uploaded/myclip.mp4'. Clients can build a preview URL as '/assets/videos/input/{path}'. */
  path?: string;
};
export type VideoExistsResponse = {
  /** True if the video file exists, False otherwise. */
  exists: boolean;
  /** The filename that was checked. */
  filename: string;
};
export type VideoUploadErrorKind =
  | "missing_filename"
  | "unsupported_extension"
  | "file_too_large"
  | "unsupported_container"
  | "unsupported_codec"
  | "invalid_video"
  | "file_exists";
export type VideoUploadError = {
  /** Human-readable error message suitable for UI display. */
  detail: string;
  /** Machine-readable error kind. */
  error: VideoUploadErrorKind;
  /** Value that actually failed validation (string, integer, or null). */
  found?: string | number | null;
  /** List of accepted values for the failed check, or null when not applicable. */
  allowed?: (string | number)[] | null;
};
export type BodyUploadVideo = {
  file: string;
};
export type ImageSet = {
  /** Name of the image set directory. */
  name: string;
  /** Original uploaded archive filename. */
  source_archive?: string;
  /** Number of image files in the set. */
  image_count: number;
  /** Lowercase canonical image extension shared by every image. */
  extension?: string;
  /** Common image width in pixels. */
  width?: number;
  /** Common image height in pixels. */
  height?: number;
  /** ISO-8601 UTC timestamp of when the set was created. */
  uploaded_at?: string;
};
export type ImageSetExistsResponse = {
  /** True if the image set directory exists, False otherwise. */
  exists: boolean;
  /** The image set name (directory) that was checked. */
  name: string;
};
export type ImageUploadErrorKind =
  | "missing_filename"
  | "unsupported_archive_format"
  | "invalid_archive_name"
  | "archive_too_large"
  | "archive_corrupted"
  | "archive_contains_subdirectories"
  | "archive_contains_no_images"
  | "archive_mixed_image_extensions"
  | "archive_disallowed_image_extension"
  | "archive_mixed_image_resolutions"
  | "archive_uncompressed_too_large"
  | "image_set_already_exists"
  | "unsafe_archive_path";
export type ImageUploadError = {
  /** Human-readable error message suitable for UI display. */
  detail: string;
  /** Machine-readable error kind. */
  error: ImageUploadErrorKind;
  /** Value that actually failed validation, or null. */
  found?: any | null;
  /** List of accepted values for the failed check, or null. */
  allowed?: any[] | null;
};
export type BodyUploadImageArchive = {
  file: string;
};
export type ImageInfo = {
  /** Filename of the image, relative to the image set root (uses '/' as separator). */
  filename: string;
  /** Lowercase image file extension without the leading dot. */
  extension: string;
  /** Size of the image file in bytes. */
  size_bytes: number;
  /** Image width in pixels, or null if it could not be read. */
  width?: number | null;
  /** Image height in pixels, or null if it could not be read. */
  height?: number | null;
};
export type CameraType = "USB" | "NETWORK" | "GIGE";
export type V4L2BestCapture = {
  fourcc: string;
  width: number;
  height: number;
  fps: number;
};
export type UsbCameraDetails = {
  device_path: string;
  best_capture?: V4L2BestCapture | null;
};
export type CameraProfileInfo = {
  name: string;
  rtsp_url?: string | null;
  resolution?: string | null;
  encoding?: string | null;
  framerate?: number | null;
  bitrate?: number | null;
};
export type NetworkCameraDetails = {
  ip: string;
  port: number;
  profiles: CameraProfileInfo[];
  best_profile?: CameraProfileInfo | null;
};
export type GigECapture = {
  pixel_format?: string | null;
  width?: number | null;
  height?: number | null;
  fps?: number | null;
};
export type GigECameraDetails = {
  ip: string;
  vendor?: string | null;
  model?: string | null;
  serial?: string | null;
  current_capture?: GigECapture | null;
};
export type Camera = {
  device_id: string;
  device_name: string;
  device_type: CameraType;
  details: UsbCameraDetails | NetworkCameraDetails | GigECameraDetails;
};
export type CameraAuthResponse = {
  /** Camera object with populated ONVIF profiles after successful authentication. */
  camera: Camera;
};
export type CameraProfilesRequest = {
  username: string;
  password: string;
};
export type AudioPipelineVariantResponse = {
  /** Variant identifier used when starting a run. */
  id: string;
  /** Human-readable variant name. */
  name: string;
  /** Target inference device. */
  device: "CPU" | "GPU" | "NPU";
};
export type AudioPipelineDefaultsResponse = {
  /** Default registered recording filename for transcription. */
  audio?: string | null;
  /** Default two-letter transcription language code. */
  language?: string | null;
  /** Default text for speech synthesis. */
  text?: string | null;
  /** Default speech synthesis voice. */
  voice?: string | null;
  /** Default chatbot model name. */
  model?: string | null;
  /** Default chatbot system prompt. */
  system_prompt?: string | null;
  /** Default chatbot sampling temperature. */
  temperature?: number | null;
  /** Default chatbot nucleus sampling probability. */
  top_p?: number | null;
  /** Default chatbot response length limit. */
  max_tokens?: number | null;
  /** Default RAG embedding model name. */
  embedding_model?: string | null;
  /** Default RAG reranker model name. */
  reranker_model?: string | null;
  /** Default Audio Chatbot speech-to-text model name. */
  stt_model?: string | null;
  /** Default Audio Chatbot text-to-speech model name. */
  tts_model?: string | null;
  /** Default Audio Chatbot text-to-speech voice. */
  tts_voice?: string | null;
};
export type AudioPipelineResponse = {
  /** Pipeline identifier used when starting a run. */
  id: string;
  /** Human-readable pipeline name. */
  name: string;
  /** Description of the speech conversion operation. */
  description: string;
  /** Pipeline category, always audio. */
  type: "audio";
  /** Conversational AI operation. */
  operation:
    | "speech_to_text"
    | "text_to_speech"
    | "chatbot"
    | "rag"
    | "audio_chatbot";
  /** Tags used to categorize the pipeline. */
  tags: string[];
  /** Optional Base64-encoded pipeline thumbnail. */
  thumbnail?: string | null;
  /** Names of models required by the pipeline. */
  required_models: string[];
  /** Available device-specific execution variants. */
  variants: AudioPipelineVariantResponse[];
  /** Default inputs supplied by the pipeline. */
  defaults: AudioPipelineDefaultsResponse;
};
export type AudioRecordingResponse = {
  /** Registered WAV recording filename. */
  filename: string;
  /** Recording duration in seconds. */
  duration_seconds: number;
  /** Public API URL for playing or downloading the recording. */
  audio_url: string;
};
export type SampleAudioRecordingResponse = {
  /** Allowlisted sample WAV filename. */
  filename: string;
  /** Speaker gender reported by the sample catalog. */
  gender: "F" | "M";
  /** Audio encoding description. */
  format: string;
  /** Sample rate description. */
  sample_rate: string;
  /** Description of the recorded speech. */
  description: string;
  /** Whether the sample is available locally. */
  downloaded: boolean;
};
export type AudioPipelineJobStartResponse = {
  /** Job identifier used to poll status and retrieve results. */
  job_id: string;
  /** Job state when the run was accepted. */
  status: AudioJobState;
};
export const {
  useGetHealthQuery,
  useLazyGetHealthQuery,
  useGetStatusQuery,
  useLazyGetStatusQuery,
  useGetBenchmarksQuery,
  useLazyGetBenchmarksQuery,
  useGetAllBenchmarkRunsQuery,
  useLazyGetAllBenchmarkRunsQuery,
  useGetBenchmarkSuiteBySlugQuery,
  useLazyGetBenchmarkSuiteBySlugQuery,
  useRunBenchmarkSuiteMutation,
  useGetBenchmarkSuiteRunsQuery,
  useLazyGetBenchmarkSuiteRunsQuery,
  useExportBenchmarkSuiteRunCsvQuery,
  useLazyExportBenchmarkSuiteRunCsvQuery,
  useGetBenchmarkSuiteRunByIdQuery,
  useLazyGetBenchmarkSuiteRunByIdQuery,
  useGetBenchmarkTestRunByIdQuery,
  useLazyGetBenchmarkTestRunByIdQuery,
  useListModelsChatModelsGetQuery,
  useLazyListModelsChatModelsGetQuery,
  useLoadModelChatServablePostMutation,
  useGetModelStatusChatServableGetQuery,
  useLazyGetModelStatusChatServableGetQuery,
  useCreateChatCompletionChatCompletionsPostMutation,
  useListRagModelsRagModelsGetQuery,
  useLazyListRagModelsRagModelsGetQuery,
  useLoadRagModelsRagServablesPostMutation,
  useGetRagModelsStatusRagServablesGetQuery,
  useLazyGetRagModelsStatusRagServablesGetQuery,
  useListRagDocumentsRagDocumentsGetQuery,
  useLazyListRagDocumentsRagDocumentsGetQuery,
  useUploadRagDocumentRagDocumentsPostMutation,
  useGetRagDocumentFileRagDocumentsDocumentIdFileGetQuery,
  useLazyGetRagDocumentFileRagDocumentsDocumentIdFileGetQuery,
  useDeleteRagDocumentRagDocumentsDocumentIdDeleteMutation,
  useCreateRagCompletionRagCompletionsPostMutation,
  useListVoiceChatModelsVoiceChatModelsGetQuery,
  useLazyListVoiceChatModelsVoiceChatModelsGetQuery,
  useLoadVoiceChatModelsVoiceChatServablesPostMutation,
  useGetVoiceChatModelsStatusVoiceChatServablesGetQuery,
  useLazyGetVoiceChatModelsStatusVoiceChatServablesGetQuery,
  useCreateVoiceChatTranscriptionVoiceChatTranscriptionsPostMutation,
  useCreateVoiceChatSpeechVoiceChatSpeechPostMutation,
  useToGraphMutation,
  useToDescriptionMutation,
  useGetDevicesQuery,
  useLazyGetDevicesQuery,
  useGetAudioStatusesQuery,
  useLazyGetAudioStatusesQuery,
  useGetAudioJobStatusQuery,
  useLazyGetAudioJobStatusQuery,
  useStopAudioJobMutation,
  useGetPerformanceStatusesQuery,
  useLazyGetPerformanceStatusesQuery,
  useGetPerformanceJobStatusQuery,
  useLazyGetPerformanceJobStatusQuery,
  useGetPerformanceJobSummaryQuery,
  useLazyGetPerformanceJobSummaryQuery,
  useStopPerformanceTestJobMutation,
  useGetPerformanceJobMetadataSnapshotQuery,
  useLazyGetPerformanceJobMetadataSnapshotQuery,
  useStreamPerformanceJobMetadataQuery,
  useLazyStreamPerformanceJobMetadataQuery,
  useGetDensityStatusesQuery,
  useLazyGetDensityStatusesQuery,
  useGetDensityJobStatusQuery,
  useLazyGetDensityJobStatusQuery,
  useGetDensityJobSummaryQuery,
  useLazyGetDensityJobSummaryQuery,
  useStopDensityTestJobMutation,
  useGetBenchmarkStatusesQuery,
  useLazyGetBenchmarkStatusesQuery,
  useGetBenchmarkJobStatusQuery,
  useLazyGetBenchmarkJobStatusQuery,
  useGetBenchmarkJobSummaryQuery,
  useLazyGetBenchmarkJobSummaryQuery,
  useStopBenchmarkJobMutation,
  useGetOptimizationStatusesQuery,
  useLazyGetOptimizationStatusesQuery,
  useGetOptimizationJobSummaryQuery,
  useLazyGetOptimizationJobSummaryQuery,
  useStopOptimizationJobMutation,
  useGetOptimizationJobStatusQuery,
  useLazyGetOptimizationJobStatusQuery,
  useGetValidationStatusesQuery,
  useLazyGetValidationStatusesQuery,
  useGetValidationJobSummaryQuery,
  useLazyGetValidationJobSummaryQuery,
  useGetValidationJobStatusQuery,
  useLazyGetValidationJobStatusQuery,
  useGetModelDownloadStatusesQuery,
  useLazyGetModelDownloadStatusesQuery,
  useGetModelDownloadJobSummaryQuery,
  useLazyGetModelDownloadJobSummaryQuery,
  useGetModelDownloadJobStatusQuery,
  useLazyGetModelDownloadJobStatusQuery,
  useGetModelsQuery,
  useLazyGetModelsQuery,
  useListHubModelsMutation,
  useUploadModelMutation,
  useStartModelDownloadMutation,
  useCheckModelsStatusMutation,
  useGetPipelineTemplatesQuery,
  useLazyGetPipelineTemplatesQuery,
  useGetPipelineTemplateQuery,
  useLazyGetPipelineTemplateQuery,
  useGetPipelinesQuery,
  useLazyGetPipelinesQuery,
  useCreatePipelineMutation,
  useValidatePipelineMutation,
  useGetPipelineQuery,
  useLazyGetPipelineQuery,
  useUpdatePipelineMutation,
  useDeletePipelineMutation,
  useOptimizeVariantMutation,
  useCreateVariantMutation,
  useDeleteVariantMutation,
  useUpdateVariantMutation,
  useConvertAdvancedToSimpleMutation,
  useConvertSimpleToAdvancedMutation,
  useExportVariantAsAppMutation,
  useRunPerformanceTestMutation,
  useRunDensityTestMutation,
  useGetTimeseriesDataTimeseriesDataGetQuery,
  useLazyGetTimeseriesDataTimeseriesDataGetQuery,
  useStreamIngestionTimeseriesIngestionStreamGetQuery,
  useLazyStreamIngestionTimeseriesIngestionStreamGetQuery,
  useGetDefaultVideoRecordingsQuery,
  useLazyGetDefaultVideoRecordingsQuery,
  useStartDefaultVideoDownloadMutation,
  useStartDefaultVideoHevcConversionMutation,
  useGetVideosQuery,
  useLazyGetVideosQuery,
  useCheckVideoInputExistsQuery,
  useLazyCheckVideoInputExistsQuery,
  useUploadVideoMutation,
  useGetImageSetsQuery,
  useLazyGetImageSetsQuery,
  useCheckImageSetExistsQuery,
  useLazyCheckImageSetExistsQuery,
  useUploadImageArchiveMutation,
  useListImagesInSetQuery,
  useLazyListImagesInSetQuery,
  useGetCamerasQuery,
  useLazyGetCamerasQuery,
  useGetCameraQuery,
  useLazyGetCameraQuery,
  useLoadCameraProfilesMutation,
  useListAudioPipelinesVoicePipelinesGetQuery,
  useLazyListAudioPipelinesVoicePipelinesGetQuery,
  useListAudioRecordingsVoiceRecordingsGetQuery,
  useLazyListAudioRecordingsVoiceRecordingsGetQuery,
  useGetAudioRecordingVoiceRecordingsFilenameAudioGetQuery,
  useLazyGetAudioRecordingVoiceRecordingsFilenameAudioGetQuery,
  useListSampleAudioRecordingsVoiceSampleRecordingsGetQuery,
  useLazyListSampleAudioRecordingsVoiceSampleRecordingsGetQuery,
  useDownloadSampleAudioRecordingVoiceSampleRecordingsFilenameDownloadPostMutation,
  useRunAudioPipelineVariantVoicePipelinesPipelineIdVariantsVariantIdRunsPostMutation,
  useGetAudioPipelineArtifactVoiceJobsJobIdArtifactGetQuery,
  useLazyGetAudioPipelineArtifactVoiceJobsJobIdArtifactGetQuery,
} = injectedRtkApi;
