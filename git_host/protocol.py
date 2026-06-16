import hashlib
import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import AsyncGenerator, BinaryIO, Dict, List, Optional, Tuple

from filelock import FileLock

from .hooks import ServerHooks
from .repository import Repository


ZERO_SHA = "0" * 40


def read_pkt_line(stream: BinaryIO) -> Optional[bytes]:
    header = stream.read(4)
    if len(header) < 4:
        return None
    try:
        length = int(header.decode("ascii"), 16)
    except ValueError:
        return None
    if length == 0:
        return b""
    if length < 4:
        return None
    data = stream.read(length - 4)
    return data


def write_pkt_line(data: bytes) -> bytes:
    length = len(data) + 4
    if length > 0xFFFF:
        raise ValueError(f"pkt-line too large: {length}")
    return f"{length:04x}".encode("ascii") + data


def flush_pkt() -> bytes:
    return b"0000"


def delim_pkt() -> bytes:
    return b"0001"


def parse_caps(line: str) -> Tuple[str, List[str]]:
    if "\0" in line:
        cmd_part, caps_part = line.split("\0", 1)
        caps = caps_part.split()
        return cmd_part.strip(), caps
    return line.strip(), []


def parse_refs_advertisement(data: bytes) -> Dict[str, str]:
    refs = {}
    buf = io.BytesIO(data)
    first = True
    while True:
        line = read_pkt_line(buf)
        if line is None:
            break
        if line == b"":
            break
        line_str = line.decode("utf-8", errors="replace")
        if first:
            line_str, _ = parse_caps(line_str)
            first = False
        line_str = line_str.strip()
        if not line_str:
            continue
        parts = line_str.split(None, 1)
        if len(parts) == 2:
            sha, ref = parts
            refs[ref] = sha
    return refs


def parse_receive_pack_body(data: bytes) -> Tuple[List[Tuple[str, str, str]], List[str], bytes]:
    buf = io.BytesIO(data)
    updates = []
    caps = []

    line = read_pkt_line(buf)
    if line is None:
        return updates, caps, b""

    line_str = line.decode("utf-8", errors="replace")
    if line_str.strip():
        first_line, first_caps = parse_caps(line_str)
        caps = first_caps
        parts = first_line.strip().split()
        if len(parts) == 3:
            updates.append((parts[0], parts[1], parts[2]))

    while True:
        line = read_pkt_line(buf)
        if line is None:
            break
        if line == b"":
            break
        line_str = line.decode("utf-8", errors="replace").strip()
        if not line_str:
            continue
        parts = line_str.split()
        if len(parts) == 3:
            updates.append((parts[0], parts[1], parts[2]))

    pack_data = buf.read()
    return updates, caps, pack_data


class RefUpdater:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.lock_path = repo.path / "refs.lock"

    def validate_atomic_push(
        self,
        updates: List[Tuple[str, str, str]],
        hooks: ServerHooks,
    ) -> Tuple[bool, List[Tuple[bool, str]]]:
        """
        原子推送的预校验阶段：只做 CAS 比较和钩子检查，不做实际写入。
        所有校验在文件锁内执行，保证并发一致性。
        """
        lock = FileLock(str(self.lock_path), timeout=30)
        with lock:
            validations = self._validate_all(updates, hooks)
            has_error = any(not ok for ok, _ in validations)
            if has_error:
                return False, validations
            return True, [(True, "") for _ in updates]

    def atomic_push(
        self,
        updates: List[Tuple[str, str, str]],
        hooks: ServerHooks,
    ) -> Tuple[bool, List[Tuple[bool, str]]]:
        """
        原子推送：所有校验通过才一起写入，任何一个失败则全部回滚。
        """
        lock = FileLock(str(self.lock_path), timeout=30)
        with lock:
            validations = self._validate_all(updates, hooks)
            has_error = any(not ok for ok, _ in validations)
            if has_error:
                return False, validations

            self._apply_all(updates)
            return True, [(True, "") for _ in updates]

    def _validate_all(
        self,
        updates: List[Tuple[str, str, str]],
        hooks: ServerHooks,
    ) -> List[Tuple[bool, str]]:
        results = []
        for old_sha, new_sha, ref_name in updates:
            hook_result = hooks.update(ref_name, old_sha, new_sha)
            if not hook_result.allowed:
                results.append((False, hook_result.message))
                continue

            cas_ok, cas_msg = self._validate_cas(old_sha, new_sha, ref_name)
            if not cas_ok:
                results.append((False, cas_msg))
                continue

            results.append((True, ""))
        return results

    def _validate_cas(self, old_sha: str, new_sha: str, ref_name: str) -> Tuple[bool, str]:
        current_sha = self.repo.get_ref(ref_name)

        if old_sha == ZERO_SHA:
            if current_sha is not None:
                return False, f"[rejected] {ref_name} - branch already exists on remote"
        else:
            if current_sha is None:
                return False, f"[rejected] {ref_name} - stale old value, ref does not exist on remote (expected {old_sha})"
            if current_sha != old_sha:
                return False, f"[rejected] {ref_name} - non-fast-forward, old value mismatch (expected {old_sha}, got {current_sha})"

        return True, ""

    def _apply_all(self, updates: List[Tuple[str, str, str]]) -> None:
        for old_sha, new_sha, ref_name in updates:
            ref_path = self.repo.path / ref_name
            if new_sha == ZERO_SHA:
                if ref_path.exists():
                    ref_path.unlink()
            else:
                ref_path.parent.mkdir(parents=True, exist_ok=True)
                ref_path.write_text(new_sha + "\n")

    def verify_objects_exist(self, shas: List[str]) -> Tuple[bool, Optional[str]]:
        for sha in shas:
            if sha == ZERO_SHA:
                continue
            try:
                result = subprocess.run(
                    ["git", "-C", str(self.repo.path), "cat-file", "-e", sha],
                    capture_output=True,
                )
                if result.returncode != 0:
                    return False, f"object {sha} not found in repository"
            except Exception as e:
                return False, f"object {sha} verification failed: {e}"
        return True, None

    def verify_new_commits_reachable(self, updates: List[Tuple[str, str, str]]) -> Tuple[bool, Optional[str]]:
        """
        校验所有非零的 new_sha 对象是否真的存在且可读。
        对于非删除操作（new_sha != 0...0），检查对象是否存在。
        """
        new_shas = [new_sha for old_sha, new_sha, ref_name in updates if new_sha != ZERO_SHA]
        if not new_shas:
            return True, None
        return self.verify_objects_exist(new_shas)


class GitSmartHTTP:
    def __init__(self, repo: Repository, bypass_protection: bool = False):
        self.repo = repo
        self.ref_updater = RefUpdater(repo)
        self.hooks = ServerHooks(repo, bypass_protection=bypass_protection)

    def info_refs(self, service: str) -> bytes:
        if service == "git-upload-pack":
            return self._info_refs_upload_pack()
        elif service == "git-receive-pack":
            return self._info_refs_receive_pack()
        else:
            raise ValueError(f"Unknown service: {service}")

    def _info_refs_upload_pack(self) -> bytes:
        output = subprocess.run(
            ["git", "-C", str(self.repo.path), "upload-pack", "--stateless-rpc", "--advertise-refs", "."],
            capture_output=True,
            check=True,
        ).stdout
        return output

    def _info_refs_receive_pack(self) -> bytes:
        output = subprocess.run(
            ["git", "-C", str(self.repo.path), "receive-pack", "--stateless-rpc", "--advertise-refs", "."],
            capture_output=True,
            check=True,
        ).stdout
        return output

    def upload_pack(self, body: bytes) -> bytes:
        process = subprocess.run(
            ["git", "-C", str(self.repo.path), "upload-pack", "--stateless-rpc", "."],
            input=body,
            capture_output=True,
            check=True,
        )
        return process.stdout

    def receive_pack(self, body: bytes) -> bytes:
        updates, caps, pack_data = parse_receive_pack_body(body)

        if updates:
            hook_result = self.hooks.pre_receive(updates)
            if not hook_result.allowed:
                return self._build_receive_response(
                    updates,
                    [(False, hook_result.message) for _ in updates],
                    "report-status" in caps or "report-status-v2" in caps,
                    "side-band-64k" in caps,
                )

            has_new_objects = any(new_sha != ZERO_SHA for _, new_sha, _ in updates)
            if has_new_objects and pack_data:
                pack_ok, pack_error = self._receive_and_index_pack(pack_data)
                if not pack_ok:
                    return self._build_receive_response(
                        updates,
                        [(False, f"[remote rejected] pack file error: {pack_error}") for _ in updates],
                        "report-status" in caps or "report-status-v2" in caps,
                        "side-band-64k" in caps,
                    )

            objects_ok, objects_error = self.ref_updater.verify_new_commits_reachable(updates)
            if not objects_ok:
                return self._build_receive_response(
                    updates,
                    [(False, f"[remote rejected] object verification failed: {objects_error}") for _ in updates],
                    "report-status" in caps or "report-status-v2" in caps,
                    "side-band-64k" in caps,
                )

            success, results = self.ref_updater.validate_atomic_push(updates, self.hooks)
            if not success:
                return self._build_receive_response(
                    updates,
                    results,
                    "report-status" in caps or "report-status-v2" in caps,
                    "side-band-64k" in caps,
                )

        try:
            process = subprocess.run(
                ["git", "-C", str(self.repo.path), "receive-pack", "--stateless-rpc", "."],
                input=body,
                capture_output=True,
                check=True,
            )
            return process.stdout
        except subprocess.CalledProcessError as e:
            stderr = e.stderr.decode("utf-8", errors="replace").strip()
            updates_out, caps_out, _ = parse_receive_pack_body(body)
            return self._build_receive_response(
                updates_out,
                [(False, f"[remote rejected] {stderr}") for _ in updates_out],
                "report-status" in caps_out or "report-status-v2" in caps_out,
                "side-band-64k" in caps_out,
            )

    def _all_objects_already_present(self, updates: List[Tuple[str, str, str]]) -> bool:
        new_shas = [new_sha for _, new_sha, _ in updates if new_sha != ZERO_SHA]
        ok, _ = self.ref_updater.verify_objects_exist(new_shas)
        return ok

    def _receive_and_index_pack(self, data: bytes) -> Tuple[bool, Optional[str]]:
        obj_dir = self.repo.path / "objects"
        pack_dir = obj_dir / "pack"
        pack_dir.mkdir(parents=True, exist_ok=True)

        sha = hashlib.sha1(data).hexdigest()
        pack_path = pack_dir / f"pack-{sha}.pack"
        idx_path = pack_path.with_suffix(".idx")

        if idx_path.exists():
            return True, None

        try:
            result = subprocess.run(
                ["git", "index-pack", "--fix-thin", "--stdin", f"--keep=git-host-{sha}"],
                input=data,
                capture_output=True,
                cwd=str(self.repo.path),
            )
            if result.returncode != 0:
                stderr = result.stderr.decode("utf-8", errors="replace").strip()
                for f in pack_dir.glob(f"pack-{sha}.*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                return False, f"index-pack failed: {stderr}"
        except Exception as e:
            for f in pack_dir.glob(f"pack-{sha}.*"):
                try:
                    f.unlink()
                except Exception:
                    pass
            return False, f"index-pack error: {e}"

        return True, None

    def _build_receive_response(
        self,
        updates: List[Tuple[str, str, str]],
        results: List[Tuple[bool, str]],
        report_status: bool = False,
        side_band_64k: bool = False,
    ) -> bytes:
        out = io.BytesIO()
        inner = io.BytesIO()
        if report_status:
            any_failed = any(not ok for ok, _ in results)
            if any_failed:
                inner.write(write_pkt_line(b"unpack error\n"))
            else:
                inner.write(write_pkt_line(b"unpack ok\n"))
            for (old_sha, new_sha, ref_name), (ok, msg) in zip(updates, results):
                if ok:
                    inner.write(write_pkt_line(f"ok {ref_name}\n".encode("utf-8")))
                else:
                    clean_msg = msg.replace("\n", " ").strip()
                    inner.write(write_pkt_line(f"ng {ref_name} {clean_msg}\n".encode("utf-8")))
        inner_bytes = inner.getvalue()

        if side_band_64k:
            if inner_bytes:
                payload = b"\x01" + inner_bytes
                length = len(payload) + 4
                if length > 0xFFFF:
                    chunks = []
                    pos = 0
                    max_chunk = 0xFFFF - 5
                    while pos < len(inner_bytes):
                        chunk = inner_bytes[pos:pos+max_chunk]
                        chunks.append(b"\x01" + chunk)
                        pos += max_chunk
                    for c in chunks:
                        out.write(f"{len(c)+4:04x}".encode("ascii") + c)
                else:
                    out.write(f"{length:04x}".encode("ascii") + payload)
        else:
            out.write(inner_bytes)

        out.write(flush_pkt())
        return out.getvalue()
