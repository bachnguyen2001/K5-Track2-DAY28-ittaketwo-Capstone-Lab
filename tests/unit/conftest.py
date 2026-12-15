import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "common"))
sys.path.insert(0, str(ROOT / "services" / "agent-api"))

os.environ.setdefault("JWT_SECRET", "unit-test-secret-0123456789abcdef")
os.environ.setdefault("ANALYST_PASSWORD", "analyst-pw")
os.environ.setdefault("VIEWER_PASSWORD", "viewer-pw")
os.environ.setdefault("AGENT_MODE", "stub")
