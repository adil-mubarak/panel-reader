import type { ImageInferenceContract } from "./provider";
import { yolo11SegContract } from "./yolo11-seg";

// This contract is tied to the locally approved YOLO11n-seg artifact SHA and its sidecar.
export function getPanelAiInferenceContract(): ImageInferenceContract {
  return yolo11SegContract;
}
