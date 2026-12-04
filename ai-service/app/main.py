from __future__ import annotations

import base64
import json
import logging
import math
import mimetypes
import os
import time
from collections.abc import Iterable
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

ContentType = Literal["comic", "manga", "webtoon"]
GEMINI_REQUEST_TIMEOUT_SECONDS = 100
GEMINI_RETRY_WINDOW_SECONDS = 5
GEMINI_RETRY_DELAY_SECONDS = 0.5
logger = logging.getLogger("uvicorn.error")
logger.setLevel(logging.INFO)


class DetectionRequest(BaseModel):
    comicId: str = Field(min_length=1, max_length=200)
    page: int = Field(ge=1)
    imagePath: str = Field(min_length=1)
    readingDirection: Literal["ltr", "rtl", "vertical"] = "ltr"
    contentType: ContentType = "comic"


class Point(BaseModel):
    x: float
    y: float


class BoundingBox(BaseModel):
    x: float
    y: float
    width: float
    height: float


class DetectedPanel(BaseModel):
    confidence: float
    polygon: list[Point]
    boundingBox: BoundingBox


class DetectionResponse(BaseModel):
    width: int
    height: int
    modelVersion: str
    panels: list[DetectedPanel]


class ModelRuntime:
    def __init__(self) -> None:
        self._model = None
        self._roboflow_client = None
        self._gemini_client = None
        self._lock = Lock()

    @property
    def provider(self) -> str:
        return os.environ.get("PANEL_AI_PROVIDER", "local").strip().lower()

    @property
    def model_path(self) -> Path:
        return Path(os.environ.get("PANEL_MODEL_PATH", "/models/comic-panel-seg.pt"))

    def model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                if not self.model_path.is_file():
                    raise RuntimeError(f"model checkpoint not found: {self.model_path}")
                from ultralytics import YOLO

                self._model = YOLO(str(self.model_path))
        return self._model

    def detect(self, image_path: Path, content_type: ContentType = "comic") -> DetectionResponse:
        if self.provider == "roboflow":
            if os.environ.get("ROBOFLOW_WORKFLOW_ID", "").strip():
                return self.detect_roboflow_hybrid(image_path, content_type)
            return self.detect_roboflow(image_path, content_type)
        if self.provider == "roboflow_workflow":
            return self.detect_roboflow_workflow(image_path, content_type)
        if self.provider == "roboflow_hybrid":
            return self.detect_roboflow_hybrid(image_path, content_type)
        if self.provider == "gemini":
            return self.detect_gemini(image_path, content_type)
        if self.provider != "local":
            raise RuntimeError(f"unsupported panel AI provider: {self.provider}")
        return self.detect_local(image_path)

    def detect_local(self, image_path: Path) -> DetectionResponse:
        from PIL import Image

        with Image.open(image_path) as image:
            width, height = image.size

        confidence_threshold = float(os.environ.get("PANEL_CONFIDENCE", "0.25"))
        image_size = int(os.environ.get("PANEL_IMAGE_SIZE", "1280"))
        device = os.environ.get("PANEL_DEVICE", "") or None
        results = self.model().predict(
            source=str(image_path),
            conf=confidence_threshold,
            imgsz=image_size,
            device=device,
            verbose=False,
        )

        panels: list[DetectedPanel] = []
        if results:
            result = results[0]
            boxes = result.boxes
            masks = result.masks
            count = len(boxes) if boxes is not None else 0
            for index in range(count):
                confidence = float(boxes.conf[index].item())
                x0, y0, x1, y1 = [float(value) for value in boxes.xyxy[index].tolist()]
                polygon: list[Point] = []
                if masks is not None and index < len(masks.xy):
                    polygon = simplify_polygon(masks.xy[index], width, height)
                if len(polygon) < 3:
                    polygon = [
                        Point(x=x0 / width, y=y0 / height),
                        Point(x=x1 / width, y=y0 / height),
                        Point(x=x1 / width, y=y1 / height),
                        Point(x=x0 / width, y=y1 / height),
                    ]
                panels.append(
                    DetectedPanel(
                        confidence=confidence,
                        polygon=polygon,
                        boundingBox=BoundingBox(
                            x=x0 / width,
                            y=y0 / height,
                            width=(x1 - x0) / width,
                            height=(y1 - y0) / height,
                        ),
                    )
                )

        return DetectionResponse(
            width=width,
            height=height,
            modelVersion=os.environ.get("PANEL_MODEL_VERSION", self.model_path.stem),
            panels=panels,
        )

    def gemini_client(self):
        if self._gemini_client is not None:
            return self._gemini_client
        with self._lock:
            if self._gemini_client is None:
                api_key = os.environ.get("GEMINI_API_KEY", "").strip()
                if not api_key:
                    raise RuntimeError("GEMINI_API_KEY is not configured")
                from google import genai
                from google.genai import types

                self._gemini_client = genai.Client(
                    api_key=api_key,
                    http_options=types.HttpOptions(
                        timeout=GEMINI_REQUEST_TIMEOUT_SECONDS * 1000,
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                )
                logger.info("Gemini client ready")
        return self._gemini_client

    def detect_gemini(self, image_path: Path, content_type: ContentType = "comic") -> DetectionResponse:
        from PIL import Image

        with Image.open(image_path) as image:
            width, height = image.size
            image_format = (image.format or "").lower()
        mime_type = {
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "webp": "image/webp",
            "heic": "image/heic",
            "heif": "image/heif",
        }.get(image_format)
        if not mime_type:
            mime_type, _ = mimetypes.guess_type(image_path.name)
        if mime_type not in {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}:
            raise RuntimeError("Gemini detector does not support this image format")

        model = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
        prompt = (
            "Detect the distinct comic panel frames on this page. Return only actual panels, "
            "not speech balloons, individual characters, text, or the whole page. Treat a "
            "borderless panel as a panel when its scene is visually distinct. Coordinates "
            "must be [ymin, xmin, ymax, xmax] normalized to integers from 0 to 1000. "
            "Give each panel a rough confidence from 0 to 1; this is an estimate, not a calibrated probability. "
            f"The page content type is {content_type}. Return at most 500 panels."
        )
        schema = {
            "type": "object",
            "properties": {
                "panels": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "box_2d": {"type": "array", "items": {"type": "integer"}},
                            "confidence": {"type": "number"},
                        },
                        "required": ["box_2d", "confidence"],
                    },
                },
            },
            "required": ["panels"],
        }
        image_data = base64.b64encode(image_path.read_bytes()).decode("ascii")
        logger.info("Gemini inference started model=%s image_base64_chars=%d thinking_level=low", model, len(image_data))
        inference_started = time.perf_counter()
        request = {
            "model": model,
            "input": [
                {"type": "text", "text": prompt},
                {
                    "type": "image",
                    "data": image_data,
                    "mime_type": mime_type,
                },
            ],
            "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
            "generation_config": {"thinking_level": "low"},
            "store": False,
            "timeout": GEMINI_REQUEST_TIMEOUT_SECONDS,
            "automatic_continuation": False,
        }
        client = self.gemini_client()
        for attempt in range(2):
            try:
                response = client.interactions.create(**request)
                break
            except Exception as error:
                upstream_status = getattr(error, "status_code", None)
                transient_server_error = (
                    isinstance(upstream_status, int) and 500 <= upstream_status < 600
                ) or type(error).__name__ == "InternalServerError"
                elapsed = time.perf_counter() - inference_started
                if attempt != 0 or not transient_server_error or elapsed > GEMINI_RETRY_WINDOW_SECONDS:
                    raise
                logger.warning(
                    "Gemini transient server error; retrying model=%s upstream_status=%s error_type=%s",
                    model,
                    upstream_status if upstream_status is not None else "unknown",
                    type(error).__name__,
                )
                time.sleep(GEMINI_RETRY_DELAY_SECONDS)
        logger.info(
            "Gemini inference completed model=%s duration_ms=%d",
            model,
            round((time.perf_counter() - inference_started) * 1000),
        )
        try:
            data = json.loads(response.output_text)
        except (AttributeError, TypeError, json.JSONDecodeError) as error:
            raise RuntimeError("Gemini returned invalid panel JSON") from error
        if not isinstance(data, dict) or not isinstance(data.get("panels"), list) or len(data["panels"]) > 500:
            raise RuntimeError("Gemini returned invalid panel results")

        panels: list[DetectedPanel] = []
        for index, item in enumerate(data["panels"]):
            if not isinstance(item, dict):
                raise RuntimeError(f"Gemini returned an invalid panel at index {index}")
            box = item.get("box_2d")
            confidence = item.get("confidence")
            if (
                not isinstance(box, list)
                or len(box) != 4
                or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > 1000 for value in box)
                or not isinstance(confidence, (int, float))
                or isinstance(confidence, bool)
                or not math.isfinite(confidence)
                or not 0 <= confidence <= 1
            ):
                raise RuntimeError(f"Gemini returned invalid panel geometry at index {index}")
            y0, x0, y1, x1 = (value / 1000 for value in box)
            if x1 <= x0 or y1 <= y0:
                raise RuntimeError(f"Gemini returned an empty panel box at index {index}")
            panels.append(
                DetectedPanel(
                    confidence=float(confidence),
                    polygon=[],
                    boundingBox=BoundingBox(x=x0, y=y0, width=x1 - x0, height=y1 - y0),
                )
            )
        return DetectionResponse(width=width, height=height, modelVersion=f"gemini/{model}", panels=panels)

    def roboflow_client(self):
        if self._roboflow_client is not None:
            return self._roboflow_client
        with self._lock:
            if self._roboflow_client is None:
                api_key = os.environ.get("ROBOFLOW_API_KEY", "").strip()
                if not api_key:
                    raise RuntimeError("ROBOFLOW_API_KEY is not configured")
                from inference_sdk import InferenceConfiguration, InferenceHTTPClient

                client = InferenceHTTPClient(
                    api_url=os.environ.get("ROBOFLOW_API_URL", "https://serverless.roboflow.com"),
                    api_key=api_key,
                )
                client.configure(InferenceConfiguration(api_key_transport="header"))
                self._roboflow_client = client
        return self._roboflow_client

    def detect_roboflow(self, image_path: Path, content_type: ContentType = "comic") -> DetectionResponse:
        from PIL import Image

        with Image.open(image_path) as image:
            width, height = image.size
        model_id = roboflow_model_id(content_type)
        result = self.roboflow_client().infer(str(image_path), model_id=model_id)
        return convert_roboflow_result(result, width, height, model_id, roboflow_panel_classes(content_type))

    def detect_roboflow_workflow(self, image_path: Path, content_type: ContentType = "comic") -> DetectionResponse:
        from PIL import Image

        with Image.open(image_path) as image:
            width, height = image.size
        workspace = os.environ.get("ROBOFLOW_WORKSPACE", "").strip()
        workflow_id = os.environ.get("ROBOFLOW_WORKFLOW_ID", "").strip()
        if not workspace or not workflow_id:
            raise RuntimeError("ROBOFLOW_WORKSPACE and ROBOFLOW_WORKFLOW_ID are required")
        result = self.roboflow_client().run_workflow(
            workspace_name=workspace,
            workflow_id=workflow_id,
            images={"image": str(image_path)},
            parameters={"classes": roboflow_workflow_classes(content_type)},
            use_cache=True,
        )
        return convert_roboflow_workflow_result(result, width, height, workspace, workflow_id)

    def detect_roboflow_hybrid(self, image_path: Path, content_type: ContentType = "comic") -> DetectionResponse:
        boxes: DetectionResponse | None = None
        masks: DetectionResponse | None = None
        box_error: Exception | None = None
        mask_error: Exception | None = None
        try:
            boxes = self.detect_roboflow(image_path, content_type)
        except Exception as error:
            box_error = error
        try:
            masks = self.detect_roboflow_workflow(image_path, content_type)
        except Exception as error:
            mask_error = error
        if boxes and masks:
            return refine_detections(boxes, masks)
        if masks:
            return masks
        if boxes:
            return boxes
        raise RuntimeError(f"Roboflow detector and segmentation workflow failed: {box_error}; {mask_error}")


def simplify_polygon(points, width: int, height: int) -> list[Point]:
    if len(points) < 3:
        return []
    maximum_points = int(os.environ.get("PANEL_MAX_POLYGON_POINTS", "64"))
    step = max(1, len(points) // maximum_points)
    selected = points[::step][:maximum_points]
    return [
        Point(
            x=min(1.0, max(0.0, float(point[0]) / width)),
            y=min(1.0, max(0.0, float(point[1]) / height)),
        )
        for point in selected
    ]


def roboflow_model_id(content_type: ContentType) -> str:
    comic = os.environ.get("ROBOFLOW_COMIC_MODEL_ID", "").strip() or os.environ.get("ROBOFLOW_MODEL_ID", "").strip() or "comic-panel-detectors/7"
    if content_type == "manga":
        return os.environ.get("ROBOFLOW_MANGA_MODEL_ID", "").strip() or "manga-test/2"
    if content_type == "webtoon":
        return os.environ.get("ROBOFLOW_WEBTOON_MODEL_ID", "").strip() or comic
    return comic


def roboflow_panel_classes(content_type: ContentType) -> str:
    comic = os.environ.get("ROBOFLOW_COMIC_PANEL_CLASSES", "").strip() or os.environ.get("ROBOFLOW_PANEL_CLASSES", "panel,panels")
    if content_type == "manga":
        return os.environ.get("ROBOFLOW_MANGA_PANEL_CLASSES", "").strip() or "manga-panel"
    if content_type == "webtoon":
        return os.environ.get("ROBOFLOW_WEBTOON_PANEL_CLASSES", "").strip() or comic
    return comic


def roboflow_workflow_classes(content_type: ContentType) -> str:
    specific = os.environ.get(f"ROBOFLOW_{content_type.upper()}_WORKFLOW_CLASSES", "").strip()
    return specific or os.environ.get("ROBOFLOW_WORKFLOW_CLASSES", "Cover, Panels")


def convert_roboflow_result(
    result: object,
    width: int,
    height: int,
    model_id: str,
    class_allowlist: str | Iterable[str] | None = None,
) -> DetectionResponse:
    if not isinstance(result, dict):
        raise RuntimeError("Roboflow returned an invalid response")
    image = result.get("image")
    if isinstance(image, dict):
        width = positive_int(image.get("width"), width)
        height = positive_int(image.get("height"), height)
    predictions = result.get("predictions", [])
    if not isinstance(predictions, list):
        raise RuntimeError("Roboflow predictions are invalid")

    allowlist = class_allowlist if class_allowlist is not None else os.environ.get("ROBOFLOW_PANEL_CLASSES", "panel,panels")
    class_names = allowlist.split(",") if isinstance(allowlist, str) else allowlist
    configured_classes = {
        value.strip().casefold()
        for value in class_names
        if value.strip()
    }
    threshold = float(os.environ.get("PANEL_CONFIDENCE", "0.25"))
    panels: list[DetectedPanel] = []
    for prediction in predictions:
        if not isinstance(prediction, dict):
            continue
        class_name = str(prediction.get("class", prediction.get("class_name", ""))).strip().casefold()
        if configured_classes and class_name not in configured_classes:
            continue
        try:
            confidence = float(prediction.get("confidence", prediction.get("score", 0)))
        except (TypeError, ValueError):
            continue
        if confidence < threshold or confidence > 1:
            continue
        polygon = roboflow_polygon(prediction_points(prediction), width, height)
        box = prediction_box(prediction, polygon, width, height)
        if box is None:
            continue
        panels.append(
            DetectedPanel(
                confidence=confidence,
                polygon=polygon,
                boundingBox=box,
            )
        )
    if not panels:
        raise RuntimeError("Roboflow returned no valid panel predictions")
    return DetectionResponse(
        width=width,
        height=height,
        modelVersion=f"roboflow/{model_id}",
        panels=panels,
    )


def convert_roboflow_workflow_result(result: object, width: int, height: int, workspace: str, workflow_id: str) -> DetectionResponse:
    predictions, image = find_workflow_predictions(result)
    payload: dict[str, object] = {"predictions": predictions}
    if image:
        payload["image"] = image
    return convert_roboflow_result(payload, width, height, f"workflow/{workspace}/{workflow_id}")


def find_workflow_predictions(value: object) -> tuple[list[dict], dict | None]:
    candidates: list[tuple[list[dict], dict | None]] = []

    def visit(node: object, inherited_image: dict | None = None) -> None:
        if isinstance(node, list):
            if node and all(isinstance(item, dict) and prediction_like(item) for item in node):
                candidates.append((node, inherited_image))
                return
            for item in node:
                visit(item, inherited_image)
            return
        if not isinstance(node, dict):
            return
        image = node.get("image") if isinstance(node.get("image"), dict) else inherited_image
        predictions = node.get("predictions")
        if isinstance(predictions, list) and (not predictions or all(isinstance(item, dict) for item in predictions)):
            candidates.append((predictions, image))
        for child in node.values():
            if child is not predictions and child is not image:
                visit(child, image)

    visit(value)
    if not candidates:
        raise RuntimeError("Roboflow workflow response contains no predictions")
    return max(candidates, key=lambda candidate: len(candidate[0]))


def prediction_like(value: dict) -> bool:
    return any(key in value for key in ("x", "points", "polygon", "mask"))


def prediction_points(prediction: dict) -> object:
    for key in ("points", "polygon", "segmentation"):
        value = prediction.get(key)
        if isinstance(value, list):
            return value
    mask = prediction.get("mask")
    if isinstance(mask, dict):
        for key in ("points", "polygon"):
            value = mask.get(key)
            if isinstance(value, list):
                return value
    return []


def prediction_box(prediction: dict, polygon: list[Point], width: int, height: int) -> BoundingBox | None:
    try:
        box_width = float(prediction["width"])
        box_height = float(prediction["height"])
        center_x = float(prediction["x"])
        center_y = float(prediction["y"])
        if box_width > 0 and box_height > 0:
            x0 = max(0.0, center_x - box_width / 2)
            y0 = max(0.0, center_y - box_height / 2)
            x1 = min(float(width), center_x + box_width / 2)
            y1 = min(float(height), center_y + box_height / 2)
            if x1 > x0 and y1 > y0:
                return BoundingBox(x=x0 / width, y=y0 / height, width=(x1 - x0) / width, height=(y1 - y0) / height)
    except (KeyError, TypeError, ValueError):
        pass
    if len(polygon) >= 3:
        xs, ys = [point.x for point in polygon], [point.y for point in polygon]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        if x1 > x0 and y1 > y0:
            return BoundingBox(x=x0, y=y0, width=x1 - x0, height=y1 - y0)
    return None


def refine_detections(boxes: DetectionResponse, masks: DetectionResponse) -> DetectionResponse:
    remaining = list(masks.panels)
    refined: list[DetectedPanel] = []
    for detected in boxes.panels:
        matches = [(box_iou(detected.boundingBox, candidate.boundingBox), candidate) for candidate in remaining if len(candidate.polygon) >= 3]
        score, match = max(matches, default=(0.0, None), key=lambda item: item[0])
        if match is not None and score >= float(os.environ.get("ROBOFLOW_MASK_MATCH_IOU", "0.30")):
            refined.append(DetectedPanel(confidence=min(detected.confidence, match.confidence), polygon=match.polygon, boundingBox=match.boundingBox))
            remaining.remove(match)
        else:
            refined.append(detected)
    for candidate in remaining:
        if len(candidate.polygon) >= 3 and not any(box_iou(candidate.boundingBox, current.boundingBox) >= 0.60 for current in refined):
            refined.append(candidate)
    return DetectionResponse(width=boxes.width, height=boxes.height, modelVersion=f"{boxes.modelVersion}+{masks.modelVersion}", panels=refined)


def box_iou(left: BoundingBox, right: BoundingBox) -> float:
    x0, y0 = max(left.x, right.x), max(left.y, right.y)
    x1 = min(left.x + left.width, right.x + right.width)
    y1 = min(left.y + left.height, right.y + right.height)
    intersection = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = left.width * left.height + right.width * right.height - intersection
    return intersection / union if union > 0 else 0.0


def roboflow_polygon(raw_points: object, width: int, height: int) -> list[Point]:
    if not isinstance(raw_points, list) or len(raw_points) < 3:
        return []
    points: list[Point] = []
    maximum_points = int(os.environ.get("PANEL_MAX_POLYGON_POINTS", "64"))
    step = max(1, len(raw_points) // maximum_points)
    for raw in raw_points[::step][:maximum_points]:
        try:
            if isinstance(raw, dict):
                x, y = float(raw["x"]), float(raw["y"])
            elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
                x, y = float(raw[0]), float(raw[1])
            else:
                return []
        except (KeyError, TypeError, ValueError, IndexError):
            return []
        # Roboflow usually returns pixels, but accept already-normalized masks.
        if x > 1 or y > 1:
            x, y = x / width, y / height
        points.append(Point(x=min(1.0, max(0.0, x)), y=min(1.0, max(0.0, y))))
    return points if len(points) >= 3 else []


def positive_int(value: object, fallback: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return fallback
    return parsed if parsed > 0 else fallback


def safe_image_path(raw_path: str) -> Path:
    try:
        path = Path(raw_path).resolve(strict=True)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="page image not found") from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail="page image is not accessible") from error
    except OSError as error:
        raise HTTPException(status_code=422, detail="page image path is invalid") from error
    roots = os.environ.get("PANEL_ALLOWED_IMAGE_ROOTS", "/data").split(os.pathsep)
    allowed = [Path(root).resolve() for root in roots if root]
    if not any(path == root or root in path.parents for root in allowed):
        raise HTTPException(status_code=403, detail="image path is outside allowed storage roots")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="page image not found")
    return path


runtime = ModelRuntime()
app = FastAPI(title="Panel Reader AI", version="1.0.0")


@app.get("/health")
def health() -> dict[str, str | bool]:
    if runtime.provider == "gemini":
        configured = bool(os.environ.get("GEMINI_API_KEY", "").strip())
        model = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
        return {
            "status": "ok" if configured else "credentials_missing",
            "provider": "gemini",
            "modelConfigured": configured,
            "modelVersion": f"gemini/{model}",
        }
    if runtime.provider in {"roboflow", "roboflow_workflow", "roboflow_hybrid"}:
        configured = bool(os.environ.get("ROBOFLOW_API_KEY", "").strip())
        return {
            "status": "ok" if configured else "credentials_missing",
            "provider": runtime.provider,
            "modelConfigured": configured,
            "modelVersion": f"comic=roboflow/{roboflow_model_id('comic')};manga=roboflow/{roboflow_model_id('manga')};workflow={os.environ.get('ROBOFLOW_WORKFLOW_ID', '')}",
        }
    return {
        "status": "ok" if runtime.model_path.is_file() else "model_missing",
        "provider": "local",
        "modelConfigured": runtime.model_path.is_file(),
        "modelVersion": os.environ.get("PANEL_MODEL_VERSION", runtime.model_path.stem),
    }


@app.post("/internal/v1/panel-detection", response_model=DetectionResponse)
def panel_detection(request: DetectionRequest) -> DetectionResponse:
    started = time.perf_counter()
    provider = runtime.provider
    if provider == "gemini":
        model = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
    elif provider == "local":
        model = os.environ.get("PANEL_MODEL_VERSION", runtime.model_path.stem)
    elif provider.startswith("roboflow"):
        model = roboflow_model_id(request.contentType)
    else:
        model = provider
    logger.info("panel detection started provider=%s model=%s duration_ms=0", provider, model)
    try:
        path = safe_image_path(request.imagePath)
        response = runtime.detect(path, request.contentType)
    except RuntimeError as error:
        logger.error(
            "panel detection failed provider=%s model=%s duration_ms=%d status_code=503 error_type=%s",
            provider,
            model,
            round((time.perf_counter() - started) * 1000),
            type(error).__name__,
        )
        raise HTTPException(status_code=503, detail=str(error)) from error
    except HTTPException as error:
        logger.warning(
            "panel detection failed provider=%s model=%s duration_ms=%d status_code=%d error_type=%s",
            provider,
            model,
            round((time.perf_counter() - started) * 1000),
            error.status_code,
            type(error).__name__,
        )
        raise
    except Exception as error:
        upstream_status = getattr(error, "status_code", None)
        is_gemini_rate_limit = provider == "gemini" and (
            type(error).__name__ == "RateLimitError" or upstream_status == 429
        )
        if is_gemini_rate_limit:
            logger.warning(
                "panel detection failed provider=%s model=%s duration_ms=%d status_code=429 error_type=%s",
                provider,
                model,
                round((time.perf_counter() - started) * 1000),
                type(error).__name__,
            )
            raise HTTPException(
                status_code=429,
                detail="Gemini API rate limit exceeded; check the project quota and retry later.",
            ) from error
        is_gemini_server_error = provider == "gemini" and (
            (isinstance(upstream_status, int) and 500 <= upstream_status < 600)
            or type(error).__name__ == "InternalServerError"
        )
        if is_gemini_server_error:
            logger.error(
                "panel detection failed provider=%s model=%s duration_ms=%d upstream_status=%s error_type=%s",
                provider,
                model,
                round((time.perf_counter() - started) * 1000),
                upstream_status if upstream_status is not None else "unknown",
                type(error).__name__,
            )
            raise HTTPException(
                status_code=503,
                detail="Gemini API is temporarily unavailable; retry detection later.",
            ) from error
        if provider == "gemini":
            logger.error(
                "panel detection failed provider=%s model=%s duration_ms=%d upstream_status=%s error_type=%s",
                provider,
                model,
                round((time.perf_counter() - started) * 1000),
                upstream_status if upstream_status is not None else "unknown",
                type(error).__name__,
            )
            raise HTTPException(
                status_code=502,
                detail="Gemini API request failed; check provider configuration and retry.",
            ) from error
        logger.error(
            "panel detection failed provider=%s model=%s duration_ms=%d status_code=422 error_type=%s",
            provider,
            model,
            round((time.perf_counter() - started) * 1000),
            type(error).__name__,
        )
        raise HTTPException(status_code=422, detail="panel inference failed") from error
    logger.info(
        "panel detection completed provider=%s model=%s duration_ms=%d panel_count=%d",
        provider,
        response.modelVersion,
        round((time.perf_counter() - started) * 1000),
        len(response.panels),
    )
    return response
