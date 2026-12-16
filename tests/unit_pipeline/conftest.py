import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "common"))
sys.path.insert(0, str(ROOT / "services" / "pipeline"))

os.environ["LAKE_ROOT"] = tempfile.mkdtemp(prefix="lake-")
os.environ["CONTRACTS_DIR"] = str(ROOT / "contracts")
os.environ.setdefault("PIPELINE_TOKEN", "pipeline-token-0123456789abcdef")
os.environ.setdefault("JWT_SECRET", "unit-test-secret-0123456789abcdef")
