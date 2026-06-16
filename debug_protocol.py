import sys
sys.path.insert(0, r"d:\trae-bz\TraeProjects\13")

from git_host.repository import Repository
from git_host.protocol import GitSmartHTTP, parse_receive_pack_body

repo = Repository.get("test-repo", "tester")
print("=== REPO PATH ===")
print(repo.path)

print("\n=== info/refs (receive-pack) ===")
g = GitSmartHTTP(repo)
data = g.info_refs("git-receive-pack")
print(f"Raw bytes length: {len(data)}")
print(f"First 200 bytes hex: {data[:200].hex()}")
print(f"First 200 bytes repr: {repr(data[:200])}")

print("\n=== Manual test: parse fake receive_pack body ===")
# 构造一个测试 receive-pack body（空 pack，两个引用更新）
body_parts = []
# 第一行带 capabilities
import struct
cap_line = f"0000000000000000000000000000000000000000 1709669c9c3a2c7ef8b1f7c9e6e0c9e9c0a6d9e9 refs/heads/feature-x\x00report-status delete-refs\n"
# 加长度前缀
length = len(cap_line) + 4
hex_len = f"{length:04x}"
body_parts.append(hex_len.encode() + cap_line.encode())
body_parts.append(b"0000")  # flush pkt
body_parts.append(b"PACK\x00\x00\x00\x02\x00\x00\x00\x00")  # 假 pack，无对象

test_body = b"".join(body_parts)
updates, caps, pack = parse_receive_pack_body(test_body)
print(f"Updates: {updates}")
print(f"Caps: {caps}")
print(f"Pack data length: {len(pack)}")
