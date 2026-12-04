import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from PIL import Image

from app.main import DetectionRequest, DetectionResponse, ModelRuntime, health, panel_detection


class GeminiProviderTests(unittest.TestCase):
    def make_page(self, directory: str) -> Path:
        path = Path(directory) / "page.png"
        Image.new("RGB", (1000, 1500), "white").save(path, format="PNG")
        return path

    def test_detect_returns_normalized_box_and_model_attribution(self):
        runtime = ModelRuntime()
        runtime._gemini_client = MagicMock()
        runtime._gemini_client.interactions.create.return_value.output_text = json.dumps(
            {"panels": [{"box_2d": [100, 200, 500, 800], "confidence": 0.91}]}
        )
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_page(directory)
            with patch.dict(os.environ, {"GEMINI_MODEL": "gemini-4-hydrogen"}, clear=True):
                response = runtime.detect_gemini(path, "manga")

        self.assertEqual(response.width, 1000)
        self.assertEqual(response.height, 1500)
        self.assertEqual(response.modelVersion, "gemini/gemini-4-hydrogen")
        self.assertAlmostEqual(response.panels[0].boundingBox.x, 0.2)
        self.assertAlmostEqual(response.panels[0].boundingBox.y, 0.1)
        self.assertAlmostEqual(response.panels[0].boundingBox.width, 0.6)
        self.assertAlmostEqual(response.panels[0].boundingBox.height, 0.4)
        self.assertEqual(response.panels[0].polygon, [])
        call = runtime._gemini_client.interactions.create.call_args.kwargs
        self.assertEqual(call["model"], "gemini-4-hydrogen")
        self.assertEqual(call["generation_config"], {"thinking_level": "low"})
        self.assertFalse(call["store"])
        self.assertEqual(call["timeout"], 100)
        self.assertFalse(call["automatic_continuation"])
        self.assertIn("manga", call["input"][0]["text"])
        self.assertEqual(call["input"][1]["mime_type"], "image/png")

    def test_detect_retries_one_fast_gemini_server_error(self):
        class InternalServerError(Exception):
            status_code = 500

        runtime = ModelRuntime()
        runtime._gemini_client = MagicMock()
        success = MagicMock()
        success.output_text = json.dumps({"panels": []})
        runtime._gemini_client.interactions.create.side_effect = [InternalServerError(), success]
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_page(directory)
            with patch("app.main.time.sleep") as sleep:
                response = runtime.detect_gemini(path)

        self.assertEqual(response.panels, [])
        self.assertEqual(runtime._gemini_client.interactions.create.call_count, 2)
        sleep.assert_called_once_with(0.5)

    def test_detection_endpoint_logs_provider_model_and_duration_without_image_path(self):
        runtime_response = DetectionResponse(width=1000, height=1500, modelVersion="gemini/gemini-4-hydrogen", panels=[])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-page.png"
            path.write_bytes(b"test image")
            request = DetectionRequest(comicId="comic-test", page=3, imagePath=str(path))
            with patch.dict(os.environ, {
                "PANEL_AI_PROVIDER": "gemini",
                "GEMINI_MODEL": "gemini-4-hydrogen",
                "PANEL_ALLOWED_IMAGE_ROOTS": directory,
            }):
                with patch("app.main.runtime.detect", return_value=runtime_response):
                    with self.assertLogs("uvicorn.error", level="INFO") as captured:
                        response = panel_detection(request)

        self.assertIs(response, runtime_response)
        output = "\n".join(captured.output)
        self.assertIn("panel detection started provider=gemini model=gemini-4-hydrogen", output)
        self.assertIn("panel detection completed provider=gemini model=gemini/gemini-4-hydrogen", output)
        self.assertIn("duration_ms=", output)
        self.assertNotIn(str(path), output)

    def test_detection_endpoint_failure_log_omits_error_details_and_image_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-page.png"
            path.write_bytes(b"test image")
            request = DetectionRequest(comicId="comic-test", page=3, imagePath=str(path))
            with patch.dict(os.environ, {
                "PANEL_AI_PROVIDER": "gemini",
                "GEMINI_MODEL": "gemini-4-hydrogen",
                "PANEL_ALLOWED_IMAGE_ROOTS": directory,
            }):
                with patch("app.main.runtime.detect", side_effect=RuntimeError(f"failure at {path} secret-value")):
                    with self.assertLogs("uvicorn.error", level="INFO") as captured:
                        with self.assertRaises(HTTPException) as raised:
                            panel_detection(request)

        self.assertEqual(raised.exception.status_code, 503)
        output = "\n".join(captured.output)
        self.assertIn("panel detection failed provider=gemini model=gemini-4-hydrogen", output)
        self.assertIn("status_code=503", output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertNotIn(str(path), output)
        self.assertNotIn("secret-value", output)

    def test_detection_endpoint_maps_gemini_rate_limit_to_safe_429(self):
        class RateLimitError(Exception):
            status_code = 429

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-page.png"
            path.write_bytes(b"test image")
            request = DetectionRequest(comicId="comic-test", page=3, imagePath=str(path))
            with patch.dict(os.environ, {
                "PANEL_AI_PROVIDER": "gemini",
                "GEMINI_MODEL": "gemini-4-hydrogen",
                "PANEL_ALLOWED_IMAGE_ROOTS": directory,
            }):
                with patch("app.main.runtime.detect", side_effect=RateLimitError(f"secret response at {path}")):
                    with self.assertLogs("uvicorn.error", level="INFO") as captured:
                        with self.assertRaises(HTTPException) as raised:
                            panel_detection(request)

        self.assertEqual(raised.exception.status_code, 429)
        self.assertEqual(
            raised.exception.detail,
            "Gemini API rate limit exceeded; check the project quota and retry later.",
        )
        output = "\n".join(captured.output)
        self.assertIn("status_code=429", output)
        self.assertNotIn(str(path), output)
        self.assertNotIn("secret response", output)

    def test_detection_endpoint_maps_gemini_sdk_status_429(self):
        class ApiError(Exception):
            status_code = 429

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-page.png"
            path.write_bytes(b"test image")
            request = DetectionRequest(comicId="comic-test", page=3, imagePath=str(path))
            with patch.dict(os.environ, {
                "PANEL_AI_PROVIDER": "gemini",
                "GEMINI_MODEL": "gemini-4-hydrogen",
                "PANEL_ALLOWED_IMAGE_ROOTS": directory,
            }):
                with patch("app.main.runtime.detect", side_effect=ApiError("upstream body")):
                    with self.assertRaises(HTTPException) as raised:
                        panel_detection(request)

        self.assertEqual(raised.exception.status_code, 429)
        self.assertEqual(
            raised.exception.detail,
            "Gemini API rate limit exceeded; check the project quota and retry later.",
        )

    def test_detection_endpoint_maps_gemini_internal_server_error_to_503(self):
        class InternalServerError(Exception):
            status_code = 500

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-page.png"
            path.write_bytes(b"test image")
            request = DetectionRequest(comicId="comic-test", page=3, imagePath=str(path))
            with patch.dict(os.environ, {
                "PANEL_AI_PROVIDER": "gemini",
                "GEMINI_MODEL": "gemini-4-hydrogen",
                "PANEL_ALLOWED_IMAGE_ROOTS": directory,
            }):
                with patch("app.main.runtime.detect", side_effect=InternalServerError("private provider response")):
                    with self.assertLogs("uvicorn.error", level="INFO") as captured:
                        with self.assertRaises(HTTPException) as raised:
                            panel_detection(request)

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            raised.exception.detail,
            "Gemini API is temporarily unavailable; retry detection later.",
        )
        output = "\n".join(captured.output)
        self.assertIn("upstream_status=500", output)
        self.assertIn("error_type=InternalServerError", output)
        self.assertNotIn("private provider response", output)

    def test_detection_endpoint_maps_other_gemini_api_errors_to_502(self):
        class BadRequestError(Exception):
            status_code = 400

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private-page.png"
            path.write_bytes(b"test image")
            request = DetectionRequest(comicId="comic-test", page=3, imagePath=str(path))
            with patch.dict(os.environ, {
                "PANEL_AI_PROVIDER": "gemini",
                "GEMINI_MODEL": "gemini-4-hydrogen",
                "PANEL_ALLOWED_IMAGE_ROOTS": directory,
            }):
                with patch("app.main.runtime.detect", side_effect=BadRequestError("private provider response")):
                    with self.assertRaises(HTTPException) as raised:
                        panel_detection(request)

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(
            raised.exception.detail,
            "Gemini API request failed; check provider configuration and retry.",
        )

    def test_rejects_invalid_geometry_in_model_response(self):
        runtime = ModelRuntime()
        runtime._gemini_client = MagicMock()
        runtime._gemini_client.interactions.create.return_value.output_text = json.dumps(
            {"panels": [{"box_2d": [100, 200, 1200, 800], "confidence": 0.91}]}
        )
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_page(directory)
            with self.assertRaisesRegex(RuntimeError, "invalid panel geometry"):
                runtime.detect_gemini(path)

    def test_missing_key_fails_before_sdk_request(self):
        runtime = ModelRuntime()
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_page(directory)
            with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "GEMINI_API_KEY is not configured"):
                    runtime.detect_gemini(path)

    def test_gemini_client_sets_a_finite_transport_timeout(self):
        runtime = ModelRuntime()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret"}, clear=True):
            with patch("google.genai.Client") as client:
                runtime.gemini_client()

        options = client.call_args.kwargs["http_options"]
        self.assertEqual(options.timeout, 100_000)
        self.assertEqual(options.retry_options.attempts, 1)

    def test_provider_dispatches_to_gemini(self):
        runtime = ModelRuntime()
        expected = MagicMock()
        with patch.dict(os.environ, {"PANEL_AI_PROVIDER": "gemini"}, clear=True):
            with patch.object(runtime, "detect_gemini", return_value=expected) as detect:
                result = runtime.detect(Path("page.png"), "webtoon")
        self.assertIs(result, expected)
        detect.assert_called_once_with(Path("page.png"), "webtoon")

    def test_health_reports_gemini_key_configuration_without_exposing_key(self):
        with patch.dict(os.environ, {"PANEL_AI_PROVIDER": "gemini", "GEMINI_API_KEY": "test-secret"}, clear=True):
            status = health()
        self.assertEqual(status["provider"], "gemini")
        self.assertEqual(status["modelVersion"], "gemini/gemini-4-hydrogen")
        self.assertTrue(status["modelConfigured"])
        self.assertNotIn("test-secret", json.dumps(status))

    def test_health_reports_missing_gemini_credentials(self):
        with patch.dict(os.environ, {"PANEL_AI_PROVIDER": "gemini", "GEMINI_API_KEY": ""}, clear=True):
            status = health()
        self.assertEqual(status["status"], "credentials_missing")
        self.assertFalse(status["modelConfigured"])


if __name__ == "__main__":
    unittest.main()
