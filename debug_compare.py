import sys
import subprocess
sys.path.insert(0, r"d:\trae-bz\TraeProjects\13")

from git_host.repository import Repository

repo = Repository.get("test-repo", "tester")
print(f"Repo: {repo.path}")

# 用 requests 获取真实的 body
import requests
r = requests.get("http://127.0.0.1:8000/health")
print(f"Health: {r.status_code}")

# 构造一个假的 receive-pack 请求体，然后喂给真正的 git receive-pack
# 先获取真实客户端的 body — 直接从之前的服务端日志里我们知道结构
# 更好的办法：让我们用 Python 模拟 git push 的 receive-pack 调用

# 直接用 git 命令行和 subprocess 测试：对一个已知 body，看 git 输出什么
# 先构造一个简单的 body：创建分支的命令 + 空 pack（不行，需要真 pack）

# 直接让服务端保存 body，然后我们拿那个 body 喂给 git receive-pack
print("\n=== Calling service with actual body ===")
# 读取刚才服务端的 body — 直接用 requests 模拟一个假请求不行，那我们直接让 git receive-pack 处理一个真实 push
# 换个思路：写一个测试程序，把 body 通过管道传给 git receive-pack --stateless-rpc
# 对比其输出和我们的输出

print("先拿一个真 body：看服务端日志中 Body length=416 的内容，我们直接用 requests 模拟不了")
print("换方法：在 main.py 的调试代码里把 body 保存到文件，然后读出来喂给 git receive-pack")
