"""API smoke tests for FastAPI serving layer.

Uses fastapi.testclient.TestClient when fastapi and httpx are installed;
otherwise verifies graceful module/route inspection.
"""

from __future__ import annotations

import importlib.util
import unittest

FASTAPI_AVAILABLE = importlib.util.find_spec("fastapi") is not None
HTTPX_AVAILABLE = importlib.util.find_spec("httpx") is not None


@unittest.skipUnless(FASTAPI_AVAILABLE and HTTPX_AVAILABLE, "fastapi or httpx not installed")
class TestAPI(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient

        from src.api.main import app

        self.client = TestClient(app)

    def test_health(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertGreaterEqual(body["corridor_count"], 1)

    def test_corridors(self) -> None:
        resp = self.client.get("/corridors")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("corridors", resp.json())

    def test_corridor_sla_found_and_not_found(self) -> None:
        ok = self.client.get("/corridors/39A/sla")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["corridor"]["route_id"].upper(), "39A")

        missing = self.client.get("/corridors/NOPE/sla")
        self.assertEqual(missing.status_code, 404)

    def test_rain_regression_and_quarantine(self) -> None:
        rain = self.client.get("/rain-regression")
        self.assertEqual(rain.status_code, 200)
        self.assertIn("rain_regression", rain.json())

        quar = self.client.get("/quarantine/summary")
        self.assertEqual(quar.status_code, 200)
        self.assertIn("quarantine_summary", quar.json())


class TestAPIRouteFallback(unittest.TestCase):
    def test_api_file_defines_expected_routes(self) -> None:
        from pathlib import Path

        api_path = Path(__file__).resolve().parents[1] / "src" / "api" / "main.py"
        src = api_path.read_text(encoding="utf-8")
        for route in (
            '@app.get("/health")',
            '@app.get("/corridors")',
            '@app.get("/corridors/{route_id}/sla")',
            '@app.get("/rain-regression")',
            '@app.get("/quarantine/summary")',
        ):
            self.assertIn(route, src)


if __name__ == "__main__":
    unittest.main()
