"""Cross-platform asyncio runner.

psycopg's async driver cannot run on Windows' default ProactorEventLoop, so
CLI/seed/Alembic entry points use a selector loop there. Linux/Render is
unaffected.
"""

from __future__ import annotations

import asyncio
import selectors
import sys
from collections.abc import Coroutine
from typing import Any, TypeVar

T = TypeVar("T")


def _windows_selector_loop() -> asyncio.AbstractEventLoop:
    return asyncio.SelectorEventLoop(selectors.SelectSelector())


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    if sys.platform == "win32":
        return asyncio.run(coro, loop_factory=_windows_selector_loop)
    return asyncio.run(coro)
