"""Model loading and inference for Llama Prompt Guard 2.

The model is loaded once at application start-up and kept in memory. All
inference runs on CPU with gradients disabled for a minimal footprint.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from .config import Settings

logger = logging.getLogger(__name__)

# Canonical class order used by Llama Prompt Guard 2.
BENIGN = "BENIGN"
MALICIOUS = "MALICIOUS"


@dataclass(frozen=True)
class ClassificationResult:
    """Internal, framework-agnostic classification result."""

    label: str
    malicious: bool
    confidence: float
    probabilities: dict[str, float]


class PromptGuardClassifier:
    """Thin, thread-safe wrapper around the sequence-classification model."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._model: AutoModelForSequenceClassification | None = None
        self._tokenizer: AutoTokenizer | None = None
        self._device = "cpu"
        self._malicious_index = 1
        self._id2label: dict[int, str] = {}

    @property
    def model_id(self) -> str:
        return self._settings.model_id

    @property
    def device(self) -> str:
        return self._device

    def load(self) -> None:
        """Load tokenizer and model into memory. Blocks until ready."""
        settings = self._settings

        if settings.torch_threads > 0:
            torch.set_num_threads(settings.torch_threads)

        # The service is CPU-first; honour the flag but never require CUDA.
        if settings.cpu_only or not torch.cuda.is_available():
            self._device = "cpu"
        else:
            self._device = "cuda"

        logger.info(
            "Loading model '%s' on device '%s' (threads=%s)",
            settings.model_id,
            self._device,
            torch.get_num_threads(),
        )

        token = settings.hf_token or None
        try:
            self._tokenizer = AutoTokenizer.from_pretrained(
                settings.model_id, token=token
            )
            model = AutoModelForSequenceClassification.from_pretrained(
                settings.model_id, token=token
            )
        except Exception:
            logger.exception("Failed to load model '%s'", settings.model_id)
            raise

        model.to(self._device)
        model.eval()
        self._model = model

        # Resolve the malicious class index from the model config when
        # available, falling back to the documented index 1.
        self._id2label = {
            int(idx): str(label)
            for idx, label in (model.config.id2label or {}).items()
        }
        self._malicious_index = self._resolve_malicious_index()
        logger.info(
            "Model ready. id2label=%s malicious_index=%s",
            self._id2label,
            self._malicious_index,
        )

    def _resolve_malicious_index(self) -> int:
        for idx, label in self._id2label.items():
            normalized = label.strip().lower()
            if "malicious" in normalized or normalized in {"label_1", "1"}:
                return idx
        return 1

    def classify(self, text: str) -> ClassificationResult:
        """Classify ``text`` and return the result.

        Raises:
            RuntimeError: if the model has not been loaded.
        """
        if self._model is None or self._tokenizer is None:
            raise RuntimeError("Classifier is not initialised; call load() first.")

        # Serialise the whole pipeline (tokenisation + inference) under one lock.
        # Tokenising a very long input can allocate large tensors, so it must not
        # run concurrently across the threadpool; keeping it inside the lock
        # bounds peak memory to a single in-flight request. ``max_length`` is set
        # explicitly because the model's tokenizer reports an effectively
        # infinite ``model_max_length``, which makes ``truncation=True`` a no-op.
        with self._lock:
            inputs = self._tokenizer(
                text,
                return_tensors="pt",
                truncation=True,
                max_length=self._settings.max_tokens,
            )
            inputs = {key: value.to(self._device) for key, value in inputs.items()}

            with torch.inference_mode():
                logits = self._model(**inputs).logits
                probabilities = torch.softmax(logits, dim=-1)[0]
                probs = [float(p) for p in probabilities.tolist()]
        predicted_index = max(range(len(probs)), key=probs.__getitem__)

        probabilities_map = self._build_probability_map(probs)
        label = self._label_for_index(predicted_index)
        malicious = predicted_index == self._malicious_index

        return ClassificationResult(
            label=label,
            malicious=malicious,
            confidence=probs[predicted_index],
            probabilities=probabilities_map,
        )

    def _label_for_index(self, index: int) -> str:
        raw = self._id2label.get(index, "")
        normalized = raw.strip().lower()
        if "malicious" in normalized or normalized in {"label_1", "1"}:
            return MALICIOUS
        return BENIGN

    def _build_probability_map(self, probs: list[float]) -> dict[str, float]:
        result: dict[str, float] = {}
        for index, probability in enumerate(probs):
            result[self._label_for_index(index).lower()] = probability
        # Guarantee both keys exist even for unexpected label configs.
        result.setdefault("benign", 0.0)
        result.setdefault("malicious", 0.0)
        return result