import type { TensorMetadata } from "./provider";

export const PINNED_MODEL_SHA256 = "cc5e788a1940807371c4889d54322d4783c1e11630b0572b5ce4c8bf0432e82d";
export const PINNED_MODEL_BYTES = 11_719_608;
export const YOLO_INPUT = { name: "images", shape: [1, 3, 640, 640], type: "float32" } as const;
export const YOLO_OUTPUTS = [
  { name: "output0", shape: [1, 116, 8400], type: "float32" },
  { name: "output1", shape: [1, 32, 160, 160], type: "float32" },
] as const;
export const COCO_CLASSES = [
  "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light",
  "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
  "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
  "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket", "bottle",
  "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
  "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant", "bed",
  "dining table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard", "cell phone", "microwave", "oven",
  "toaster", "sink", "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush",
] as const;

export function assertYoloSessionMetadata(inputs: TensorMetadata, outputs: TensorMetadata): void {
  assertTensorList("input", inputs, [YOLO_INPUT]);
  assertYoloOutputMetadata(outputs);
}

export function assertYoloOutputMetadata(outputs: TensorMetadata): void {
  assertTensorList("output", outputs, YOLO_OUTPUTS);
}

function assertTensorList(kind: string, actual: TensorMetadata, expected: readonly { name: string; shape: readonly number[]; type: string }[]): void {
  if (actual.names.length !== expected.length || actual.details.length !== expected.length) throw new Error(`Pinned YOLO11-seg ${kind} count mismatch.`);
  for (let index = 0; index < expected.length; index += 1) {
    const want = expected[index];
    const got = actual.details[index] as { name?: unknown; shape?: unknown; dimensions?: unknown; type?: unknown; isTensor?: unknown } | undefined;
    const shape = Array.isArray(got?.shape) ? got.shape : Array.isArray(got?.dimensions) ? got.dimensions : undefined;
    if (actual.names[index] !== want.name || got?.name !== want.name || got?.type !== want.type || got?.isTensor === false
        || !shape || shape.length !== want.shape.length || shape.some((dimension, axis) => dimension !== want.shape[axis])) {
      throw new Error(`Pinned YOLO11-seg ${kind} ${index + 1} does not match ${want.name} ${JSON.stringify(want.shape)} float32.`);
    }
  }
}
