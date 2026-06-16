import subprocess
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
    def __init__(self, repo: Repository, bypass_protection: bool = False):
        self.repo = repo
        self.bypass_protection = bypass_protection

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

        if self.bypass_protection:
            return HookResult(True, "OK")

        zero_sha = "0" * 40

        if old_sha == zero_sha and new_sha != zero_sha:
            return HookResult(
                False,
                f"[remote rejected] {branch_name} - creating protected branch via push is not allowed, use merge request",
                1,
            )

        if new_sha == zero_sha:
            return HookResult(
                False,
                f"[remote rejected] {branch_name} - deleting protected branch is not allowed",
                1,
            )

        return HookResult(
            False,
            f"[remote rejected] {branch_name} - direct push to protected branch is not allowed, use merge request",
            1,
        )
