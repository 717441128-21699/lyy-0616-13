import sys
import requests
sys.path.insert(0, r"d:\trae-bz\TraeProjects\13")
from git_host.protocol import parse_receive_pack_body, read_pkt_line
from io import BytesIO

url_refs = "http://127.0.0.1:8000/tester/test-repo.git/info/refs?service=git-receive-pack"
resp = requests.get(url_refs)
print("=== info/refs ===")
print(f"Status: {resp.status_code}")
print(f"Content-Type: {resp.headers.get('Content-Type')}")
print(f"Content-Length: {len(resp.content)}")
print(f"Raw repr first 300: {resp.content[:300]}")

data = resp.content
preamble_end = data.find(b"0000")
print(f"\nPreamble (before 1st 0000): {repr(data[:preamble_end+4])}")

refs_data = data[preamble_end+4:]
print(f"Parsed refs part first 200 hex: {refs_data[:200].hex()}")

# Decode pkt lines from refs_data
print("\n=== Decoded pkt-lines from refs ===")
buf = BytesIO(refs_data)
while True:
    line = read_pkt_line(buf)
    if line is None:
        print("EOF")
        break
    if line == b"":
        print("<flush-pkt>")
        break
    print(f"[{len(line)} bytes] {repr(line[:200])}")
