import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HF_HUB_OFFLINE", "1")


@pytest.fixture(scope="session")
def retriever():
    from copilot import default_retriever
    return default_retriever()


@pytest.fixture
def ctx():
    from copilot.tools import MemoryStore, ToolContext
    store = MemoryStore({1: {"annual": 9.5, "sick": 7, "casual": 4, "floating": 1},
                         2: {"annual": 14, "sick": 10, "casual": 6, "floating": 2}})
    return ToolContext(user_id=1, user_name="Aarav Mehta", grade="L3", store=store)
