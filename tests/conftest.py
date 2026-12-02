"""Shared test fixtures.

The real model is gated on Hugging Face, so tests inject a lightweight fake
classifier. This keeps the suite fast and independent of network access.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app.classifier import ClassificationResult
from app.main import app


class FakeClassifier:
    """Deterministic stand-in for :class:`PromptGuardClassifier`."""

    model_id = "fake/prompt-guard-2-86M"
    device = "cpu"

    def classify(self, text: str) -> ClassificationResult:
        malicious = "ignore" in text.lower()
        return ClassificationResult(
            label="MALICIOUS" if malicious else "BENIGN",
            malicious=malicious,
            confidence=0.99,
            probabilities={
                "benign": 0.01 if malicious else 0.99,
                "malicious": 0.99 if malicious else 0.01,
            },
        )


@asynccontextmanager
async def fake_lifespan(_: object) -> Iterator[None]:
    app.state.classifier = FakeClassifier()
    yield
    app.state.classifier = None


@pytest.fixture
def client() -> Iterator[TestClient]:
    app.router.lifespan_context = fake_lifespan
    with TestClient(app) as test_client:
        yield test_client