import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """Configure root + app logging to stderr, unconditionally.

    force=True: uvicorn (or any host) may install root handlers
    before app import, which makes plain basicConfig a no-op and
    silently swallows app warnings (storage provider_code lines
    never reached Render logs). The app logger is capped at
    WARNING so a stray LOG_LEVEL=ERROR cannot hide provider
    failures either.
    """
    resolved = getattr(logging, str(level).upper(), logging.INFO)
    if not isinstance(resolved, int):
        resolved = logging.INFO
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=resolved, handlers=[handler], force=True)
    logging.getLogger("app").setLevel(min(resolved, logging.WARNING))
