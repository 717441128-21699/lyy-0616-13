import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional

from .repository import Repository


@dataclass
class BranchInfo:
    name: str
    sha: str
    is_remote: bool = False


class BranchManager:
    def __init__(self, repo: Repository):
        self.repo = repo

    def list_branches(self) -> List[BranchInfo]:
        refs = self.repo.list_refs("refs/heads/")
        branches = []
        for ref_name, sha in refs.items():
            name = ref_name[len("refs/heads/"):]
            branches.append(BranchInfo(name=name, sha=sha))
        return branches

    def get_branch(self, name: str) -> Optional[BranchInfo]:
        sha = self.repo.get_ref(f"refs/heads/{name}")
        if sha:
            return BranchInfo(name=name, sha=sha)
        return None

    def create_branch(self, name: str, source: str = "HEAD") -> BranchInfo:
        source_sha = self.repo.get_ref(f"refs/heads/{source}")
        if not source_sha:
            source_sha = self._resolve_ref(source)
        if not source_sha:
            raise ValueError(f"Source ref not found: {source}")

        ref_path = self.repo.path / "refs" / "heads" / name
        if ref_path.exists():
            raise ValueError(f"Branch {name} already exists")

        ref_path.parent.mkdir(parents=True, exist_ok=True)
        ref_path.write_text(source_sha + "\n")
        return BranchInfo(name=name, sha=source_sha)

    def delete_branch(self, name: str) -> bool:
        ref_path = self.repo.path / "refs" / "heads" / name
        if ref_path.exists():
            ref_path.unlink()
            return True
        return False

    def _resolve_ref(self, ref: str) -> Optional[str]:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.repo.path), "rev-parse", ref],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception:
            pass
        return None
