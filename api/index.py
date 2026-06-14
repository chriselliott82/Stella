"""Vercel entrypoint.

Vercel's Python runtime auto-detects a Flask instance named ``app`` in
api/index.py and routes every path to it, serving the whole STELLA application
from a single Vercel Function.
See https://vercel.com/docs/frameworks/backend/flask

The real app lives in server/app.py; we just re-export it here so Vercel can
find it. ``server`` is on the project root, so make sure that's importable.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.app import app  # noqa: E402  re-exported for Vercel to discover

__all__ = ["app"]
