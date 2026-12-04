"""Test bootstrap.

psycopg's async driver cannot run on Windows' default ProactorEventLoop, so the
DB-backed tests need a selector loop there. Linux/CI is unaffected.
"""

import asyncio
import sys
import warnings

if sys.platform == "win32":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
