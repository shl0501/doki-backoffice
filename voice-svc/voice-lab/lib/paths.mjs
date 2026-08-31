import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

export const PIPELINE_ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
export const RESULTS_ROOT = process.env.VOICE_LAB_RESULTS_ROOT ?? join(PIPELINE_ROOT, "results");
export const GENERATION_CONFIG_ROOT = join(PIPELINE_ROOT, "generation", "config");
export const GENERATION_ARTIFACT_ROOT = join(PIPELINE_ROOT, "generation", "artifacts");
export const AXIS_VALIDATION_DATA_ROOT = join(PIPELINE_ROOT, "data", "axis-validation");
export const EMOTION_REFERENCE_DATA_ROOT = join(PIPELINE_ROOT, "data", "emotion-reference");
