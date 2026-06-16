# Git Host - 代码托管平台核心后端

基于 Python + FastAPI 实现的轻量级 Git 代码托管平台，完整实现了 Git Smart HTTP 协议、仓库管理、分支管理、合并请求等核心功能。

## 快速开始

### 安装依赖

```bash
pip install -r requirements.txt
```

### 启动服务

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### 认证

所有写操作需要在请求头中携带 `Authorization: Bearer admin-token-123`

---

## 项目结构

```
├── main.py                    # FastAPI 主应用入口
├── requirements.txt           # 依赖列表
└── git_host/
    ├── __init__.py
    ├── config.py              # 全局配置（仓库根目录、受保护分支等）
    ├── repository.py          # 仓库管理（创建、查询、引用读取）
    ├── protocol.py            # Git Smart HTTP 协议核心实现
    ├── hooks.py               # 服务端钩子（pre-receive / update）
    ├── branches.py            # 分支管理
    └── merge_requests.py      # 合并请求与冲突检测
```

---

## 一、Git Smart HTTP 协议详解

Git 有两种 HTTP 传输模式：**Dumb HTTP**（废弃）和 **Smart HTTP**（现代）。Smart HTTP 复用了 Git 原生的 pack 协议，通过 HTTP POST 传输二进制数据，效率接近 SSH。

### 1.1 pkt-line 帧格式

Git 协议的基本传输单位是 **pkt-line**，是一种带长度前缀的帧：

```
+--------+---------------------------+
| 4 bytes|  N-4 bytes                |
| 长度HEX|  实际数据（不包含末尾换行）|
+--------+---------------------------+
```

- 长度是 4 位十六进制数字，表示整个帧的字节数（包括这 4 字节）
- `0000` 是 flush-pkt，表示流的结束
- `0001` 是 delim-pkt，用于分隔不同的消息部分

关键实现见 [protocol.py](file:///d:/trae-bz/TraeProjects/13/git_host/protocol.py#L12-L33)。

### 1.2 info/refs 流程（服务发现）

客户端在任何推拉操作之前，都会先访问 `GET /{owner}/{repo}.git/info/refs?service=git-xxx-pack`。

**服务端响应格式：**

```
001e# service=git-upload-pack\n
0000
00581e2faf5b9d3f1a2b3c4d5e6f7a8b9c0d1e2f3a HEAD\0multi_ack thin-pack side-band side-band-64k ofs-delta shallow deepen-since deepen-not deepen-relative no-progress include-tag multi_ack_detailed allow-tip-sha1-in-want allow-reachable-sha1-in-want no-done filter object-format=sha1 agent=git/2.43.0
003f1e2faf5b9d3f1a2b3c4d5e6f7a8b9c0d1e2f3a refs/heads/main
0000
```

流程说明：
1. 第一个 pkt-line 声明服务类型，紧跟 flush-pkt 分隔
2. 然后列出所有引用（SHA + ref 名），第一行附加 `\0` 后带能力列表（capabilities）
3. 最后以 flush-pkt 结束

关键实现见 [protocol.py - info_refs](file:///d:/trae-bz/TraeProjects/13/git_host/protocol.py#L167-L185) 和 [main.py - git_info_refs](file:///d:/trae-bz/TraeProjects/13/main.py#L163-L178)。

### 1.3 upload-pack 流程（git pull / fetch）

客户端获取 info/refs 后，会向 `POST /{owner}/{repo}.git/git-upload-pack` 发送 want/have 协商：

```
Client:  want <sha1> <capabilities>
         want <sha2>
         ...
         0000
         have <sha3>
         have <sha4>
         ...
         done
         0000

Server:  ACK / NAK 协商
         PACK 数据（二进制 packfile）
```

实现方式：直接调用系统 `git upload-pack --stateless-rpc` 子进程，将客户端原始 body 喂给它，并将 stdout 原样返回给客户端。Git 自带的 upload-pack 已经完整实现了：
- want/have 协商、ACK/NAK 握手
- 增量打包（thin-pack）
- delta 压缩
- side-band 多路复用（数据 + 进度信息）

关键实现见 [protocol.py - upload_pack](file:///d:/trae-bz/TraeProjects/13/git_host/protocol.py#L191-L198)。

### 1.4 receive-pack 流程（git push）

客户端向 `POST /{owner}/{repo}.git/git-receive-pack` 发送引用更新命令 + pack 文件：

```
Client:  <old-sha> <new-sha> <ref-name>\0<capabilities>
         <old-sha> <new-sha> <ref-name>
         ...
         0000
         PACK 二进制数据（所有提交/树/blob 对象）
```

我们的实现步骤（见 [protocol.py - receive_pack](file:///d:/trae-bz/TraeProjects/13/git_host/protocol.py#L257-L300)）：

1. **解析请求体**：`parse_receive_pack_body` 分离引用更新列表、capabilities、pack 数据
2. **执行 pre-receive 钩子**：在任何修改前做整体校验（受保护分支等），失败则**全部**引用更新被拒绝
3. **接收并索引 pack 文件**：将 pack 数据写入 `objects/pack/pack-<sha>.pack`，调用 `git index-pack --fix-thin` 校验完整性；索引失败则删除坏 pack 并拒绝推送
4. **校验对象可达性**：用 `git cat-file -e <sha>` 逐个验证每个 new_sha 对象是否真实存在且可读，不存在则拒绝更新引用
5. **原子更新引用**：获取全局文件锁，在锁内先校验所有引用的 CAS、钩子、分支创建冲突，全部通过才逐条写入；任何一个失败则**全部回滚**，不做任何写入

服务端响应（report-status 能力开启时）：

```
0012unpack ok
0022ok refs/heads/feature-x
0000
```

失败时：

```
0012unpack ok
005ang refs/heads/main [remote rejected] main - force push to protected branch is not allowed
0000
```

---

## 二、引用原子更新机制（避免并发推送覆盖）

### 问题场景

两个开发者几乎同时推送：
- 用户 A：main 从 aaaa → bbbb
- 用户 B：main 从 aaaa → cccc（不知道 A 的推送）

如果不加校验直接写文件，会出现最后写入者胜出，A 的提交丢失。

### 解决方案

[protocol.py - RefUpdater](file:///d:/trae-bz/TraeProjects/13/git_host/protocol.py#L101-L140) 实现了两个层面的保护：

#### 1. 文件锁（粗粒度串行化）

```python
self.lock_path = repo.path / "refs.lock"
# 使用 filelock 库，跨平台的文件锁
lock = FileLock(str(self.lock_path), timeout=30)
with lock:
    # 所有引用更新操作都在锁内执行
```

保证同一时刻只有一个推送在修改引用。

#### 2. Compare-And-Swap（细粒度 CAS）

```python
current_sha = self.repo.get_ref(ref_name)
# 客户端声明的 old-sha 必须等于当前值
if old_sha != zero_sha and current_sha != old_sha:
    return False, "[rejected] (non-fast-forward or stale old value)"
# 校验通过才写入新值
ref_path.write_text(new_sha + "\n")
```

Git 协议中客户端推送时会携带它看到的 old-sha。如果该值与服务端当前值不一致，说明在本次推送期间引用已被他人修改，此时拒绝推送并让用户先 pull 合并。

这完全模拟了真实 Git 服务器的行为，保证了并发安全。

---

## 三、Pack 文件接收与存储

### Pack 文件格式

Git 为了高效传输，会将需要传输的所有对象打包成一个二进制 pack 文件：

```
+-------+---------+----------+---------+-----+---------+-------+
| 4B magic|4B version|4B 对象数|对象1...| ... |对象N...|20B SHA|
| 'PACK'  |         |          |         |     |         |校验和 |
+-------+---------+----------+---------+-----+---------+-------+
```

每个对象内部有类型（commit/tree/blob/tag）、解压后大小、zlib 压缩数据（或 delta 指令）。

### 接收流程

1. **写入临时/正式文件**：`_write_pack_file` 将 pack 数据整体写入 `objects/pack/pack-<sha>.pack`，文件名使用内容的 SHA-1
2. **索引与校验**：`_index_pack_file` 调用系统 `git index-pack --fix-thin`：
   - 校验 pack 文件的完整性与 SHA 校验和
   - 解析所有对象并建立 SHA → 偏移量的 `.idx` 索引
   - `--fix-thin` 选项会补全 thin pack（只包含 delta 基对象的增量引用）中缺失的基础对象
3. **引用到对象数据库**：Git 发现 pack/.idx 对后，会自动将其纳入对象数据库，`git cat-file` 等命令即可访问

关键代码见 [protocol.py](file:///d:/trae-bz/TraeProjects/13/git_host/protocol.py#L236-L269)。

---

## 四、合并请求与冲突检测

### 冲突检测原理

[merge_requests.py - _check_mergeable](file:///d:/trae-bz/TraeProjects/13/git_host/merge_requests.py#L110-L152) 采用最可靠的方式：**在临时工作副本中真实执行一次 git merge**。

步骤：
1. `git clone --no-checkout` 克隆 bare 仓库到临时目录
2. `git checkout <target_branch>` 切换到目标分支
3. `git merge --no-commit --no-ff <source_branch>` 尝试合并但不提交
4. 若 returncode == 0 → 可自动合并，然后 `git merge --abort` 清理
5. 若 returncode != 0 → 有冲突，用 `git status --porcelain` 解析冲突文件列表：
   - `UU <file>` 表示双方修改（unmerged, both modified）
   - `AA <file>` 表示双方都新增同名文件
   - `DD <file>` 表示双方都删除

使用真实 `git merge` 而不是自己实现 diff/3-way-merge 的原因：Git 的合并算法非常复杂，包含重命名检测、模式变更处理、二进制文件识别等，自行实现极易出错。

### 合并执行

[_do_merge](file:///d:/trae-bz/TraeProjects/13/git_host/merge_requests.py#L154-L176) 同样在临时工作副本中执行：
1. checkout 目标分支
2. `git merge --no-ff` 创建合并提交（即使可 fast-forward 也保留合并轨迹）
3. `git push origin <target_branch>` 将结果推回 bare 仓库

---

## 五、服务端钩子

Git 有三个传统钩子，我们在 [hooks.py](file:///d:/trae-bz/TraeProjects/13/git_host/hooks.py) 中实现了其逻辑：

| 钩子 | 触发时机 | 用途 |
|------|----------|------|
| `pre-receive` | 所有引用更新前，一次性拿到所有更新列表 | 整体校验（如权限、代码扫描） |
| `update` | 每个引用更新前单独调用 | 单分支校验（受保护分支） |
| `post-receive` | 所有引用更新完成后 | 通知 CI、Webhook 等 |

### 受保护分支拦截逻辑

[_check_protected_branch](file:///d:/trae-bz/TraeProjects/13/git_host/hooks.py#L41-L63)：

1. 非 `refs/heads/*` 的引用（tag 等）不受限
2. `main`、`master`、`develop` 为受保护分支（可在 `config.py` 配置）
3. 分支创建允许（old-sha 全为 0）
4. **分支删除拒绝**
5. **force push 拒绝**：通过 `git merge-base --is-ancestor old new` 判断，若旧提交不是新提交的祖先，说明是 rebase/force 后的非快进推送

---

## API 速览

### 仓库管理
| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/repos` | 创建仓库 |
| GET | `/api/repos` | 列出所有仓库 |
| GET | `/api/repos/{owner}/{repo}` | 获取仓库信息 |
| DELETE | `/api/repos/{owner}/{repo}` | 删除仓库 |

### 分支管理
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/repos/{owner}/{repo}/branches` | 列出分支 |
| POST | `/api/repos/{owner}/{repo}/branches` | 创建分支 |
| DELETE | `/api/repos/{owner}/{repo}/branches/{branch}` | 删除分支 |

### 合并请求
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/repos/{owner}/{repo}/merge_requests` | 列出 MR |
| POST | `/api/repos/{owner}/{repo}/merge_requests` | 创建 MR |
| GET | `/api/repos/{owner}/{repo}/merge_requests/{id}` | 获取 MR |
| POST | `/api/repos/{owner}/{repo}/merge_requests/{id}/refresh` | 重新检测冲突 |
| POST | `/api/repos/{owner}/{repo}/merge_requests/{id}/merge` | 执行合并 |
| POST | `/api/repos/{owner}/{repo}/merge_requests/{id}/close` | 关闭 MR |

### Git Smart HTTP
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/{owner}/{repo}.git/info/refs?service=...` | 引用发现 |
| POST | `/{owner}/{repo}.git/git-upload-pack` | 拉取（fetch/pull） |
| POST | `/{owner}/{repo}.git/git-receive-pack` | 推送（push） |

---

## 使用示例

### 1. 创建仓库

```bash
curl -X POST http://localhost:8000/api/repos \
  -H "Authorization: Bearer admin-token-123" \
  -H "Content-Type: application/json" \
  -d '{"name": "demo", "owner": "alice", "default_branch": "main"}'
```

### 2. 本地克隆与推送

```bash
# 新建本地仓库并做一次提交
mkdir demo && cd demo && git init -b main
echo "# Demo" > README.md && git add . && git commit -m "init"

# 添加远端并推送
git remote add origin http://localhost:8000/alice/demo.git
git push origin main
```

### 3. 创建合并请求

```bash
# 开发一个新分支
git checkout -b feature/add-doc
echo "more content" >> README.md && git add . && git commit -m "update doc"
git push origin feature/add-doc

# 创建 MR
curl -X POST http://localhost:8000/api/repos/alice/demo/merge_requests \
  -H "Authorization: Bearer admin-token-123" \
  -H "Content-Type: application/json" \
  -d '{"title": "Add more docs", "source_branch": "feature/add-doc", "target_branch": "main"}'
```

### 4. 尝试直接推送受保护分支（会被拒绝）

```bash
# 正常推送 main 会被拒绝
git push origin main
# 报错: ! [remote rejected] main - direct push to protected branch is not allowed, use merge request

# 强制推送也会被拒绝
git push --force origin main
# 报错: ! [remote rejected] main - direct push to protected branch is not allowed, use merge request

# 正确做法：推到 feature 分支，再通过 MR 合入 main
git push origin feature/add-doc
curl -X POST http://localhost:8000/api/repos/alice/demo/merge_requests \
  -H "Authorization: Bearer admin-token-123" \
  -H "Content-Type: application/json" \
  -d '{"title": "Add docs", "source_branch": "feature/add-doc", "target_branch": "main"}'
```
