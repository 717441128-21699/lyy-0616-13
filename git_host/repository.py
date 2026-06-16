import json
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from .config import REPO_ROOT


class RepositoryInfo(BaseModel):
    name: str
    description: str = ""
    owner: str
    is_private: bool = False
    default_branch: str = "main"
    created_at: float = 0.0


class Repository:
    def __init__(self, name: str, owner: str):
        self.name = name
        self.owner = owner
        self.path = REPO_ROOT / owner / f"{name}.git"
        self.meta_path = self.path / "repo_meta.json"

    @classmethod
    def create(
        cls,
        name: str,
        owner: str,
        description: str = "",
        is_private: bool = False,
        default_branch: str = "main",
    ) -> "Repository":
        repo = cls(name, owner)
        if repo.path.exists():
            raise ValueError(f"Repository {owner}/{name} already exists")

        repo.path.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init", "--bare", "-b", default_branch, str(repo.path)],
            check=True,
            capture_output=True,
        )

        meta = RepositoryInfo(
            name=name,
            description=description,
            owner=owner,
            is_private=is_private,
            default_branch=default_branch,
        )
        repo._save_meta(meta)
        return repo

    @classmethod
    def get(cls, name: str, owner: str) -> Optional["Repository"]:
        repo = cls(name, owner)
        if repo.path.exists():
            return repo
        return None

    @classmethod
    def list_all(cls) -> List["Repository"]:
        repos = []
        if not REPO_ROOT.exists():
            return repos
        for owner_dir in REPO_ROOT.iterdir():
            if not owner_dir.is_dir():
                continue
            for git_dir in owner_dir.glob("*.git"):
                if git_dir.is_dir():
                    repo_name = git_dir.stem
                    repos.append(cls(repo_name, owner_dir.name))
        return repos

    def delete(self) -> None:
        if self.path.exists():
            shutil.rmtree(self.path)

    def _save_meta(self, meta: RepositoryInfo) -> None:
        with open(self.meta_path, "w") as f:
            json.dump(meta.model_dump(), f)

    def get_meta(self) -> RepositoryInfo:
        with open(self.meta_path, "r") as f:
            data = json.load(f)
        return RepositoryInfo(**data)

    def update_meta(self, **kwargs) -> RepositoryInfo:
        meta = self.get_meta()
        for key, value in kwargs.items():
            if hasattr(meta, key):
                setattr(meta, key, value)
        self._save_meta(meta)
        return meta

    def get_head_ref(self) -> Optional[str]:
        head_path = self.path / "HEAD"
        if not head_path.exists():
            return None
        content = head_path.read_text().strip()
        if content.startswith("ref: "):
            return content[5:]
        return content

    def get_ref(self, ref_name: str) -> Optional[str]:
        ref_path = self.path / ref_name
        if ref_path.exists():
            return ref_path.read_text().strip()
        packed_refs_path = self.path / "packed-refs"
        if packed_refs_path.exists():
            for line in packed_refs_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("#") or not line:
                    continue
                if line.startswith("^"):
                    continue
                parts = line.split()
                if len(parts) == 2 and parts[1] == ref_name:
                    return parts[0]
        return None

    def list_refs(self, prefix: str = "") -> Dict[str, str]:
        refs = {}
        refs_dir = self.path / "refs"
        if refs_dir.exists():
            for ref_file in refs_dir.rglob("*"):
                if ref_file.is_file():
                    rel_path = str(ref_file.relative_to(self.path)).replace("\\", "/")
                    if not prefix or rel_path.startswith(prefix):
                        refs[rel_path] = ref_file.read_text().strip()
        packed_refs_path = self.path / "packed-refs"
        if packed_refs_path.exists():
            for line in packed_refs_path.read_text().splitlines():
                line = line.strip()
                if line.startswith("#") or not line:
                    continue
                if line.startswith("^"):
                    continue
                parts = line.split()
                if len(parts) == 2:
                    sha, ref_name = parts
                    if (not prefix or ref_name.startswith(prefix)) and ref_name not in refs:
                        refs[ref_name] = sha
        return refs
