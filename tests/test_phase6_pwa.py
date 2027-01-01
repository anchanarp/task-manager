"""Phase 6 tests: PWA manifest, local icons, service worker headers, and offline shell."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from app import create_app


def _png_dimensions(raw: bytes) -> tuple[int, int]:
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", "Not a valid PNG file"
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        "testing",
        {
            "DATABASE_PATH": str(tmp_path / "pwa.db"),
            "WTF_CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": False,
        },
    )


class TestPWAManifestAndIcons:
    def test_manifest_served_with_local_icons(self, app):
        client = app.test_client()
        resp = client.get("/manifest.json")
        assert resp.status_code == 200
        assert "application/manifest+json" in resp.content_type

        data = json.loads(resp.get_data(as_text=True))
        assert data["display"] == "standalone"
        assert data["start_url"] == "/tasks"
        assert data["scope"] == "/"
        assert len(data["icons"]) >= 3

        purposes = {icon.get("purpose") for icon in data["icons"]}
        assert {"any", "maskable"} <= purposes

        for icon in data["icons"]:
            src = icon["src"]
            assert src.startswith("/static/icons/"), f"Icon must be local: {src}"
            expected_w, expected_h = map(int, icon["sizes"].split("x"))
            icon_resp = client.get(src)
            assert icon_resp.status_code == 200
            assert _png_dimensions(icon_resp.data) == (expected_w, expected_h)

    def test_apple_touch_icon_served(self, app):
        client = app.test_client()
        resp = client.get("/static/icons/apple-touch-icon.png")
        assert resp.status_code == 200
        assert _png_dimensions(resp.data) == (180, 180)


class TestServiceWorkerAndOfflineShell:
    def test_service_worker_headers_and_caching_rules(self, app):
        client = app.test_client()
        resp = client.get("/sw.js")
        assert resp.status_code == 200
        assert resp.headers.get("Service-Worker-Allowed") == "/"
        assert "no-cache" in resp.headers.get("Cache-Control", "")

        js = resp.get_data(as_text=True)
        assert "/api/" in js
        assert "OFFLINE_URL" in js
        assert "caches.delete" in js

    def test_offline_page_renders_cleanly(self, app):
        client = app.test_client()
        resp = client.get("/offline")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "offline" in html.lower()
        assert "/manifest.json" in html

    @pytest.mark.parametrize("path", ["/login", "/register"])
    def test_manifest_and_sw_loader_present_on_auth_pages(self, app, path):
        client = app.test_client()
        html = client.get(path).get_data(as_text=True)
        assert 'rel="manifest" href="/manifest.json"' in html
        assert "apple-touch-icon" in html
        assert "/static/js/pwa.js" in html

    def test_root_directory_source_files_not_exposed(self, app):
        client = app.test_client()
        assert client.get("/app.py").status_code == 404
        assert client.get("/wsgi.py").status_code == 404
        assert client.get("/requirements.txt").status_code == 404
