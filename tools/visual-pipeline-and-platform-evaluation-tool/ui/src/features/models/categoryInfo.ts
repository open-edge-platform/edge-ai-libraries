import type { ModelCategory } from "@/api/api.generated.ts";

export const CATEGORY_INFO: Record<
  ModelCategory,
  { label: string; description: string }
> = {
  object_detection: {
    label: "Object Detection",
    description:
      "Object detection involves identifying and locating objects within an image or video using rectangular bounding boxes.",
  },
  image_segmentation: {
    label: "Image Segmentation",
    description:
      "Instance segmentation provides pixel-level boundaries (polygons) for individual objects to capture their exact shape.",
  },
  pose_estimation: {
    label: "Pose Estimation",
    description:
      "Pose estimation locates keypoints (joints) on individual subjects to capture their skeletal structure and posture.",
  },
  image_classification: {
    label: "Image Classification",
    description:
      "Image classification assigns an image to one or more categories based on its visual content, without locating specific objects.",
  },
  vision_language_models: {
    label: "Vision Language Models (VLMs)",
    description:
      "Vision-language models combine image understanding with natural language to answer questions about visual content.",
  },
  large_language_models: {
    label: "Large Language Models (LLMs)",
    description:
      "Large language models generate and reason over text to interpret instructions and produce natural language responses.",
  },
  automatic_speech_recognition: {
    label: "Automatic Speech Recognition (ASR)",
    description:
      "Automatic speech recognition transcribes spoken audio into written text to capture what was said.",
  },
  text_to_speech: {
    label: "Text to Speech (TTS)",
    description:
      "Text-to-speech synthesizes written text into spoken audio to deliver natural-sounding voice output.",
  },
  text_embedding: {
    label: "Text Embedding",
    description:
      "Text embedding models map text to vectors so that semantically similar passages can be found, for example to retrieve context for RAG.",
  },
  text_reranking: {
    label: "Text Reranking",
    description:
      "Reranking models score how relevant each retrieved passage is to a query to keep only the best context for RAG.",
  },
};
