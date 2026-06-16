import sys
sys.path.insert(0, r"d:\trae-bz\TraeProjects\13")
from git_host.protocol import parse_receive_pack_body, read_pkt_line
from io import BytesIO

# 模拟 git 客户端的典型 receive-pack body
# 第一行：<old> <new> <ref>\0caps\n
# 然后：0000（flush）
# 然后：PACK 数据

# 构造一个真实的最小化 receive-pack 请求
cap_line = "0000000000000000000000000000000000000000 1709669c9c3a2c7ef8b1f7c9e6e0c9e9c0a6d9e9 refs/heads/feature-x\x00report-status delete-refs side-band-64k quiet atomic ofs-delta object-format=sha1 agent=git/2.54.0\n"
length = len(cap_line) + 4
pkt1 = f"{length:04x}".encode() + cap_line.encode()
flush = b"0000"
pack = b"PACK\x00\x00\x00\x02" + b"\x00\x00\x00\x00"  # 假空 pack

body = pkt1 + flush + pack
print("=== Fake receive-pack body ===")
print(f"Total length: {len(body)}")
print(f"First 300 hex: {body[:300].hex()}")

updates, caps, pack_data = parse_receive_pack_body(body)
print(f"\n=== Parse result ===")
print(f"Updates: {updates}")
print(f"Caps: {caps}")
print(f"report-status in caps: {'report-status' in caps}")
print(f"Pack data length: {len(pack_data)}")
