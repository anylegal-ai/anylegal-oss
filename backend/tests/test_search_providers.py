"""Offline tests for provider resolution and the Keenable provider.

The module is loaded from its file so the test does not import the rest of the
`anylegal_oss.workspace.tools` package. No network calls are made.
"""

import asyncio
import importlib.util
from pathlib import Path

import httpx
import pytest

_PATH = (
    Path(__file__).resolve().parents[1]
    / "anylegal_oss" / "workspace" / "tools" / "_search_providers.py"
)
_spec = importlib.util.spec_from_file_location("_search_providers_under_test", _PATH)
sp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sp)

_KEYS = ("SERPER_API_KEY", "BRAVE_SEARCH_API_KEY", "KEENABLE_API_KEY", "SEARCH_PROVIDER")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in _KEYS:
        monkeypatch.delenv(k, raising=False)


def _patch_client(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(sp.httpx, "AsyncClient", factory)


def test_serper_stays_default_when_keenable_key_is_also_set(monkeypatch):
    monkeypatch.setenv("SERPER_API_KEY", "s")
    monkeypatch.setenv("KEENABLE_API_KEY", "k")
    assert sp.resolve_provider().name == "serper"


def test_brave_still_wins_over_keenable(monkeypatch):
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "b")
    monkeypatch.setenv("KEENABLE_API_KEY", "k")
    assert sp.resolve_provider().name == "brave"


def test_keenable_used_when_it_is_the_only_key(monkeypatch):
    monkeypatch.setenv("KEENABLE_API_KEY", "k")
    assert sp.resolve_provider().name == "keenable"


def test_search_provider_can_pin_keenable(monkeypatch):
    monkeypatch.setenv("SERPER_API_KEY", "s")
    monkeypatch.setenv("KEENABLE_API_KEY", "k")
    monkeypatch.setenv("SEARCH_PROVIDER", "keenable")
    assert sp.resolve_provider().name == "keenable"


def test_no_keys_means_not_configured():
    assert sp.resolve_provider() is None


def test_keenable_request_and_normalized_results(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("X-API-Key")
        seen["body"] = request.read()
        return httpx.Response(200, json={"results": [
            {"title": "A", "url": "https://a.example", "snippet": "first"},
            {"title": "B", "url": "https://b.example", "snippet": None},
            {"title": "C", "url": "https://c.example", "snippet": "third"},
        ]})

    _patch_client(monkeypatch, handler)
    monkeypatch.setenv("KEENABLE_API_KEY", "k-test")
    out = asyncio.run(sp.KeenableProvider().search("unpaid shares", {"country": "sg"}, 2))

    assert seen["url"] == "https://api.keenable.ai/v1/search"
    assert seen["key"] == "k-test"
    assert b'"max_results":2' in seen["body"].replace(b" ", b"")
    assert out["success"] is True and out["provider"] == "keenable"
    assert out["results"] == [
        {"title": "A", "url": "https://a.example", "description": "first", "position": 1, "source": "organic"},
        {"title": "B", "url": "https://b.example", "description": "", "position": 2, "source": "organic"},
    ]


def test_keenable_error_status_is_reported(monkeypatch):
    _patch_client(monkeypatch, lambda request: httpx.Response(401, json={"error": "bad key"}))
    monkeypatch.setenv("KEENABLE_API_KEY", "bad")
    out = asyncio.run(sp.KeenableProvider().search("q", None, 5))
    assert out == {
        "success": False,
        "provider": "keenable",
        "error": "Keenable returned status 401",
        "results": [],
    }
