"""Corvane Policy Copilot core package (no web framework dependencies)."""
from functools import lru_cache

from . import config
from .ingest import load_corpus
from .retriever import HybridRetriever


@lru_cache(maxsize=1)
def default_retriever() -> HybridRetriever:
    return HybridRetriever(load_corpus(config.POLICY_DIR))
