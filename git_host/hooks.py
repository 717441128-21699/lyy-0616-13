from dataclasses import dataclass
from typing import List, Optional, Tuple

from .config import PROTECTED_BRANCHES
from .repository import Repository


@dataclass
class HookResult:
    allowed: bool
    message: str
    status_code: int = 0


class ServerHooks:
    def __init__(self, repo: Repository):
        self.repo = repo

    def pre_receive(self, updates: List[Tuple[str, str, str]]) -> HookResult:
        for old_sha, new_sha, ref_name in updates:
            branch_result = self._check_protected_branch(ref_name, old_sha, new_sha)
            if not branch_result.allowed:
                return branch_result
        return HookResult(True, "OK")

    def update(self, ref_name: str, old_sha: str, new_sha: str) -> HookResult:
        branch_result = self._check_protected_branch(ref_name, old_sha, new_sha)
        if not branch_result.allowed:
            return branch_result
        return HookResult(True, "OK")

    def _check_protected_branch(self, ref_name: str, old_sha: str, new_sha: str) -> HookResult:
        if not ref_name.startswith("refs/heads/"):
            return HookResult(True, "OK")

        branch_name = ref_name[len("refs/heads/"):]
        if branch_name not in PROTECTED_BRANCHES:
            return HookResult(True, "OK")

        zero_sha = "0" * 40
        if old_sha == zero_sha:
            return HookResult(True, "OK")

        if new_sha == zero_sha:
            return HookResult(
                False,
                f"[remote rejected] {branch_name} - deleting protected branch is not allowed",
                1,
            )

        if self._is_force_push(old_sha, new_sha):
            return HookResult(
                False,
                f"[remote rejected] {branch_name} - force push to protected branch is not allowed",
                1,
            )

        return HookResult(True, "OK")

    def _is_force_push(self, old_sha: str, new_sha: str) -> bool:
        try:
            result = __import__("subprocess").run(
                ["git", "-C", str(self.repo.path), "merge-base", "--is-ancestor", old_sha, new_sha],
                capture_output=True,
            )
            return result.returncode != 0
        except Exception:
            return False
