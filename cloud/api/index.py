# -*- coding: utf-8 -*-
"""Vercel entry point: every path is rewritten here (vercel.json) and served by the FastAPI app."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aifyn_cloud.main import create_app  # noqa: E402

app = create_app()
