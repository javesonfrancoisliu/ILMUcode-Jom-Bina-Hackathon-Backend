"""Run the API locally on Windows or Linux.

psycopg's async driver needs a selector event loop on Windows, while uvicorn
defaults to ProactorEventLoop there. Uvicorn's own ``loop`` setting cannot use a
custom factory, so the Windows path serves on a selector loop directly.

Usage:
    .\\.venv\\Scripts\\python.exe -m scripts.dev_server
"""

from __future__ import annotations

import asyncio
import selectors
import sys

import uvicorn


def _serve_with_selector_loop(server: uvicorn.Server) -> None:
    """Serve uvicorn on a selector event loop."""
    loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
    try:
        loop.run_until_complete(server.serve())
    finally:
        loop.close()


def main() -> None:
    """Run the script entry point."""
    if sys.platform == "win32":
        # psycopg async is incompatible with ProactorEventLoop.
        config = uvicorn.Config("app.main:app", host="127.0.0.1", port=8000)
        _serve_with_selector_loop(uvicorn.Server(config))
        return

    # Linux/macOS can use the normal reloader.
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    main()
