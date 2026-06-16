import json
import subprocess
import tempfile
import shutil
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel

from .repository import Repository


class MergeStatus(str, Enum):
    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"
    CONFLICT = "conflict"


class MergeRequestInfo(BaseModel):
    id: int
    title: str
    description: str = ""
    source_branch: str
    target_branch: str
    source_sha: str
    target_sha: str
    status: MergeStatus = MergeStatus.OPEN
    mergeable: Optional[bool] = None
    conflict_files: List[str] = []
    created_at: float = 0.0
    merged_at: Optional[float] = None


class MergeRequestManager:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.mr_dir = repo.path / "merge_requests"
        self.mr_dir.mkdir(exist_ok=True)

    def create(
        self,
        title: str,
        source_branch: str,
        target_branch: str,
        description: str = "",
    ) -> MergeRequestInfo:
        source_sha = self.repo.get_ref(f"refs/heads/{source_branch}")
        target_sha = self.repo.get_ref(f"refs/heads/{target_branch}")
        if not source_sha:
            raise ValueError(f"Source branch not found: {source_branch}")
        if not target_sha:
            raise ValueError(f"Target branch not found: {target_branch}")

        mr_id = self._next_id()
        mergeable, conflict_files = self._check_mergeable(source_branch, target_branch)

        mr = MergeRequestInfo(
            id=mr_id,
            title=title,
            description=description,
            source_branch=source_branch,
            target_branch=target_branch,
            source_sha=source_sha,
            target_sha=target_sha,
            mergeable=mergeable,
            conflict_files=conflict_files,
            status=MergeStatus.CONFLICT if not mergeable else MergeStatus.OPEN,
            created_at=datetime.now().timestamp(),
        )
        self._save(mr)
        return mr

    def get(self, mr_id: int) -> Optional[MergeRequestInfo]:
        path = self.mr_dir / f"{mr_id}.json"
        if path.exists():
            with open(path, "r") as f:
                return MergeRequestInfo(**json.load(f))
        return None

    def list_all(self, status: Optional[MergeStatus] = None) -> List[MergeRequestInfo]:
        mrs = []
        for f in self.mr_dir.glob("*.json"):
            with open(f, "r") as fp:
                mr = MergeRequestInfo(**json.load(fp))
                if status is None or mr.status == status:
                    mrs.append(mr)
        mrs.sort(key=lambda x: x.id)
        return mrs

    def refresh_mergeable(self, mr_id: int) -> Optional[MergeRequestInfo]:
        mr = self.get(mr_id)
        if not mr:
            return None

        source_sha = self.repo.get_ref(f"refs/heads/{mr.source_branch}")
        target_sha = self.repo.get_ref(f"refs/heads/{mr.target_branch}")
        if source_sha:
            mr.source_sha = source_sha
        if target_sha:
            mr.target_sha = target_sha

        mergeable, conflict_files = self._check_mergeable(mr.source_branch, mr.target_branch)
        mr.mergeable = mergeable
        mr.conflict_files = conflict_files
        if mr.status == MergeStatus.OPEN and not mergeable:
            mr.status = MergeStatus.CONFLICT
        elif mr.status == MergeStatus.CONFLICT and mergeable:
            mr.status = MergeStatus.OPEN

        self._save(mr)
        return mr

    def merge(self, mr_id: int) -> MergeRequestInfo:
        mr = self.get(mr_id)
        if not mr:
            raise ValueError(f"Merge request {mr_id} not found")
        if mr.status not in (MergeStatus.OPEN, MergeStatus.CONFLICT):
            raise ValueError(f"Cannot merge MR with status: {mr.status}")

        mergeable, _ = self._check_mergeable(mr.source_branch, mr.target_branch)
        if not mergeable:
            raise ValueError("Merge has conflicts, resolve conflicts first")

        self._do_merge(mr.source_branch, mr.target_branch)

        mr.status = MergeStatus.MERGED
        mr.merged_at = datetime.now().timestamp()
        self._save(mr)
        return mr

    def close(self, mr_id: int) -> Optional[MergeRequestInfo]:
        mr = self.get(mr_id)
        if not mr:
            return None
        mr.status = MergeStatus.CLOSED
        self._save(mr)
        return mr

    def _check_mergeable(self, source_branch: str, target_branch: str) -> tuple[bool, List[str]]:
        source_sha = self.repo.get_ref(f"refs/heads/{source_branch}")
        target_sha = self.repo.get_ref(f"refs/heads/{target_branch}")
        if not source_sha or not target_sha:
            return False, []

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            work_repo = tmp_path / "work"
            subprocess.run(
                ["git", "clone", "--no-checkout", str(self.repo.path), str(work_repo)],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(work_repo), "checkout", target_branch],
                capture_output=True,
                check=True,
            )

            result = subprocess.run(
                ["git", "-C", str(work_repo), "merge", "--no-commit", "--no-ff", source_branch],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                subprocess.run(
                    ["git", "-C", str(work_repo), "merge", "--abort"],
                    capture_output=True,
                )
                return True, []

            status_result = subprocess.run(
                ["git", "-C", str(work_repo), "status", "--porcelain"],
                capture_output=True,
                text=True,
            )
            conflict_files = []
            for line in status_result.stdout.splitlines():
                if line.startswith("UU") or line.startswith("AA") or line.startswith("DD"):
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        conflict_files.append(parts[1])

            subprocess.run(
                ["git", "-C", str(work_repo), "merge", "--abort"],
                capture_output=True,
            )
            return False, conflict_files

    def _do_merge(self, source_branch: str, target_branch: str) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            work_repo = tmp_path / "work"
            subprocess.run(
                ["git", "clone", "--no-checkout", str(self.repo.path), str(work_repo)],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(work_repo), "checkout", target_branch],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(work_repo), "config", "user.email", "git-host@local"],
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(work_repo), "config", "user.name", "Git Host"],
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(work_repo), "merge", "--no-ff", source_branch, "-m", f"Merge branch '{source_branch}' into {target_branch}"],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(work_repo), "push", "origin", target_branch],
                capture_output=True,
                check=True,
            )

    def _next_id(self) -> int:
        ids = [0]
        for f in self.mr_dir.glob("*.json"):
            try:
                ids.append(int(f.stem))
            except ValueError:
                pass
        return max(ids) + 1

    def _save(self, mr: MergeRequestInfo) -> None:
        path = self.mr_dir / f"{mr.id}.json"
        with open(path, "w") as f:
            json.dump(mr.model_dump(), f, indent=2)
