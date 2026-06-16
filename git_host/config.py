import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

REPO_ROOT = Path(os.environ.get("GIT_HOST_REPO_ROOT", BASE_DIR / "repositories"))
REPO_ROOT.mkdir(parents=True, exist_ok=True)

MAX_PACK_SIZE = int(os.environ.get("GIT_HOST_MAX_PACK_SIZE", str(2 * 1024 * 1024 * 1024)))  # 2GB

PROTECTED_BRANCHES = {"main", "master", "develop"}

ADMIN_TOKENS = {"admin-token-123"}
