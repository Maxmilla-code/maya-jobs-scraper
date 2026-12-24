"""Shared test setup: puts scraper/ on the import path, and provides `load_fixture` and `fake_http`
so every test runs offline."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scraper"))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def load_fixture():
    def _load(name: str):
        with (FIXTURES / name).open(encoding="utf-8") as fh:
            return json.load(fh)

    return _load


class FakeHttp:
    """Stands in for HttpClient: returns canned JSON per URL, or raises for URLs mapped to an exception."""

    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[tuple[str, dict | None]] = []

    def get_json(self, url, params=None, headers=None):
        self.calls.append((url, params))
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return result(params)
        return result

    def get(self, url, params=None, headers=None):
        """Raw response: an int maps to that status code, anything else is a 200 JSON body."""
        self.calls.append((url, params))
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        status = result if isinstance(result, int) else 200
        body = {} if isinstance(result, int) else result
        return SimpleNamespace(status_code=status, ok=status < 400, json=lambda: body)


@pytest.fixture
def fake_http():
    return FakeHttp
