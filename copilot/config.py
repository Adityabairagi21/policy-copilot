"""Central configuration. Everything tunable lives here or in environment variables."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

POLICY_DIR = Path(os.getenv("POLICY_DIR", ROOT / "data" / "policies"))
INDEX_DIR = Path(os.getenv("INDEX_DIR", ROOT / "data" / "index"))

# Embeddings: a small local model, so policy text never leaves the machine for indexing.
EMBED_MODEL = os.getenv("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
os.environ.setdefault("HF_HOME", r"D:\hf-cache")

# Generation
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.1"))
MAX_TOOL_ROUNDS = 4

# Retrieval
TOP_K = 5
RRF_K = 60  # reciprocal-rank-fusion constant
# Below this cosine similarity of the best dense hit, the question is treated as
# probably out of scope. The value was chosen on the dev questions in eval/ (see EVALUATION.md).
MIN_DENSE_SCORE = float(os.getenv("MIN_DENSE_SCORE", "0.30"))

# Security
MAX_QUESTION_CHARS = 1000
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "12"))
