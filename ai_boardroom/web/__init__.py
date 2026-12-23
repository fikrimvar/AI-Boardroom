"""Localhost-only FastAPI + SSE web backend and pywebview desktop launcher for AI-Boardroom."""
from .app import BoardroomWebApp, create_app

__all__ = ["BoardroomWebApp", "create_app"]
