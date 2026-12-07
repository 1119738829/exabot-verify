"""Test package for ExaBot-verify.

Ensures the repository root is importable and a dummy BOT_TOKEN is set before
project modules are imported.
"""
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

# Config reads BOT_TOKEN from the environment; use a dummy value for tests.
os.environ.setdefault("BOT_TOKEN", "123456:TEST-TOKEN")
os.environ.setdefault("MYSQL_HOST", "localhost")
