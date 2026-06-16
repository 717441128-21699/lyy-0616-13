import hashlib
import io
import os
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import AsyncGenerator, BinaryIO, Dict, List, Optional, Tuple

from filelock import FileLock

from .hooks import ServerHooks
from .repository import Repository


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

    def atomically_update_refs(self, updates: List[Tuple[str, str, str]]) -> Tuple[bool, List[str]]:
        lock = FileLock(str(self.lock_path), timeout=30)
        with lock:
            errors = []
            for old_sha, new_sha, ref_name in updates:
                ok, msg = self._update_one_ref(old_sha, new_sha, ref_name)
                if not ok:
                    errors.append(msg)
            if errors:
                return False, errors
            return True, []

    def _update_one_ref(self, old_sha: str, new_sha: str, ref_name: str) -> Tuple[bool, str]:
        zero_sha = "0" * 40
        ref_path = self.repo.path / ref_name

        current_sha = self.repo.get_ref(ref_name)

        if old_sha != zero_sha and current_sha != old_sha:
            return False, f"[rejected] {ref_name} (non-fast-forward or stale old value, expected {old_sha}, got {current_sha})"

        if new_sha == zero_sha:
            if ref_path.exists():
                ref_path.unlink()
            return True, ""

        ref_path.parent.mkdir(parents=True, exist_ok=True)
        ref_path.write_text(new_sha + "\n")
        return True, ""

    def verify_object_exists(self, sha: str) -> bool:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.repo.path), "cat-file", "-e", sha],
                capture_output=True,
            )
            return result.returncode == 0
        except Exception:
            return False


class GitSmartHTTP:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.ref_updater = RefUpdater(repo)
        self.hooks = ServerHooks(repo)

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

        hook_result = self.hooks.pre_receive(updates)
        if not hook_result.allowed:
            return self._build_receive_response(updates, [(False, hook_result.message) for _ in updates])

        if pack_data:
            self._write_pack_file(pack_data)
            index_ok = self._index_pack_file()
            if not index_ok:
                return self._build_receive_response(
                    updates,
                    [(False, "[remote rejected] pack file verification failed") for _ in updates],
                )

        results = []
        has_report_status = "report-status" in caps
        for old_sha, new_sha, ref_name in updates:
            hook_result = self.hooks.update(ref_name, old_sha, new_sha)
            if not hook_result.allowed:
                results.append((False, hook_result.message))
                continue
            ok, msgs = self.ref_updater.atomically_update_refs([(old_sha, new_sha, ref_name)])
            if ok:
                results.append((True, ""))
            else:
                results.append((False, msgs[0] if msgs else "unknown error"))

        return self._build_receive_response(updates, results, has_report_status)

    def _write_pack_file(self, data: bytes) -> Path:
        obj_dir = self.repo.path / "objects"
        pack_dir = obj_dir / "pack"
        pack_dir.mkdir(parents=True, exist_ok=True)

        sha = hashlib.sha1(data).hexdigest()
        pack_path = pack_dir / f"pack-{sha}.pack"
        pack_path.write_bytes(data)
        return pack_path

    def _index_pack_file(self) -> bool:
        pack_dir = self.repo.path / "objects" / "pack"
        pack_files = list(pack_dir.glob("tmp_pack_*.pack")) + list(pack_dir.glob("pack-*.pack"))

        for pack_file in pack_files:
            idx_file = pack_file.with_suffix(".idx")
            if idx_file.exists():
                continue
            try:
                result = subprocess.run(
                    ["git", "index-pack", "--fix-thin", str(pack_file)],
                    capture_output=True,
                    cwd=str(self.repo.path),
                )
                if result.returncode != 0:
                    return False
            except Exception:
                return False
        return True

    def _build_receive_response(
        self,
        updates: List[Tuple[str, str, str]],
        results: List[Tuple[bool, str]],
        report_status: bool = False,
    ) -> bytes:
        out = io.BytesIO()
        if report_status:
            out.write(write_pkt_line(b"unpack ok\n"))
            for (old_sha, new_sha, ref_name), (ok, msg) in zip(updates, results):
                if ok:
                    out.write(write_pkt_line(f"ok {ref_name}\n".encode("utf-8")))
                else:
                    out.write(write_pkt_line(f"ng {ref_name} {msg}\n".encode("utf-8")))
        out.write(flush_pkt())
        return out.getvalue()
