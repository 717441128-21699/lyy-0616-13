import time
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse, Response as FastAPIResponse
from pydantic import BaseModel

from git_host.branches import BranchInfo, BranchManager
from git_host.config import ADMIN_TOKENS, PROTECTED_BRANCHES
from git_host.merge_requests import MergeRequestInfo, MergeRequestManager, MergeStatus
from git_host.protocol import GitSmartHTTP
from git_host.repository import Repository, RepositoryInfo

app = FastAPI(title="Git Host Core API", version="0.1.0")


def _get_repo_or_404(owner: str, repo_name: str) -> Repository:
    repo = Repository.get(repo_name, owner)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo


def _check_auth(request: Request) -> None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
        if token in ADMIN_TOKENS:
            return
    raise HTTPException(status_code=401, detail="Unauthorized")


class CreateRepoRequest(BaseModel):
    name: str
    owner: str
    description: str = ""
    is_private: bool = False
    default_branch: str = "main"


class CreateBranchRequest(BaseModel):
    name: str
    source: str = "HEAD"


class CreateMergeRequestRequest(BaseModel):
    title: str
    source_branch: str
    target_branch: str
    description: str = ""


@app.get("/health")
def health():
    return {"status": "ok", "time": time.time()}


@app.post("/api/repos", response_model=RepositoryInfo)
def create_repository(req: CreateRepoRequest, request: Request):
    _check_auth(request)
    try:
        repo = Repository.create(
            name=req.name,
            owner=req.owner,
            description=req.description,
            is_private=req.is_private,
            default_branch=req.default_branch,
        )
        return repo.get_meta()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/repos", response_model=List[RepositoryInfo])
def list_repositories():
    repos = Repository.list_all()
    return [r.get_meta() for r in repos]


@app.get("/api/repos/{owner}/{repo_name}", response_model=RepositoryInfo)
def get_repository(owner: str, repo_name: str):
    repo = _get_repo_or_404(owner, repo_name)
    return repo.get_meta()


@app.delete("/api/repos/{owner}/{repo_name}")
def delete_repository(owner: str, repo_name: str, request: Request):
    _check_auth(request)
    repo = _get_repo_or_404(owner, repo_name)
    repo.delete()
    return {"status": "deleted"}


@app.get("/api/repos/{owner}/{repo_name}/branches", response_model=List[BranchInfo])
def list_branches(owner: str, repo_name: str):
    repo = _get_repo_or_404(owner, repo_name)
    bm = BranchManager(repo)
    return bm.list_branches()


@app.post("/api/repos/{owner}/{repo_name}/branches", response_model=BranchInfo)
def create_branch(owner: str, repo_name: str, req: CreateBranchRequest, request: Request):
    _check_auth(request)
    repo = _get_repo_or_404(owner, repo_name)
    bm = BranchManager(repo)
    try:
        return bm.create_branch(req.name, req.source)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/repos/{owner}/{repo_name}/branches/{branch_name}")
def delete_branch(owner: str, repo_name: str, branch_name: str, request: Request):
    _check_auth(request)
    repo = _get_repo_or_404(owner, repo_name)
    if branch_name in PROTECTED_BRANCHES:
        raise HTTPException(status_code=403, detail="Cannot delete protected branch")
    bm = BranchManager(repo)
    ok = bm.delete_branch(branch_name)
    if not ok:
        raise HTTPException(status_code=404, detail="Branch not found")
    return {"status": "deleted"}


@app.get("/api/repos/{owner}/{repo_name}/merge_requests", response_model=List[MergeRequestInfo])
def list_merge_requests(owner: str, repo_name: str, status: Optional[MergeStatus] = None):
    repo = _get_repo_or_404(owner, repo_name)
    mrm = MergeRequestManager(repo)
    return mrm.list_all(status)


@app.post("/api/repos/{owner}/{repo_name}/merge_requests", response_model=MergeRequestInfo)
def create_merge_request(owner: str, repo_name: str, req: CreateMergeRequestRequest, request: Request):
    _check_auth(request)
    repo = _get_repo_or_404(owner, repo_name)
    mrm = MergeRequestManager(repo)
    try:
        return mrm.create(req.title, req.source_branch, req.target_branch, req.description)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/repos/{owner}/{repo_name}/merge_requests/{mr_id}", response_model=MergeRequestInfo)
def get_merge_request(owner: str, repo_name: str, mr_id: int):
    repo = _get_repo_or_404(owner, repo_name)
    mrm = MergeRequestManager(repo)
    mr = mrm.get(mr_id)
    if not mr:
        raise HTTPException(status_code=404, detail="Merge request not found")
    return mr


@app.post("/api/repos/{owner}/{repo_name}/merge_requests/{mr_id}/refresh", response_model=MergeRequestInfo)
def refresh_merge_request(owner: str, repo_name: str, mr_id: int):
    repo = _get_repo_or_404(owner, repo_name)
    mrm = MergeRequestManager(repo)
    mr = mrm.refresh_mergeable(mr_id)
    if not mr:
        raise HTTPException(status_code=404, detail="Merge request not found")
    return mr


@app.post("/api/repos/{owner}/{repo_name}/merge_requests/{mr_id}/merge", response_model=MergeRequestInfo)
def merge_merge_request(owner: str, repo_name: str, mr_id: int, request: Request):
    _check_auth(request)
    repo = _get_repo_or_404(owner, repo_name)
    mrm = MergeRequestManager(repo)
    try:
        return mrm.merge(mr_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/repos/{owner}/{repo_name}/merge_requests/{mr_id}/close", response_model=MergeRequestInfo)
def close_merge_request(owner: str, repo_name: str, mr_id: int, request: Request):
    _check_auth(request)
    repo = _get_repo_or_404(owner, repo_name)
    mrm = MergeRequestManager(repo)
    mr = mrm.close(mr_id)
    if not mr:
        raise HTTPException(status_code=404, detail="Merge request not found")
    return mr


@app.get("/{owner}/{repo_name}.git/info/refs")
async def git_info_refs(owner: str, repo_name: str, service: str):
    repo = _get_repo_or_404(owner, repo_name)
    if not service.startswith("git-"):
        raise HTTPException(status_code=400, detail="Invalid service")
    smart_http = GitSmartHTTP(repo)
    try:
        data = smart_http.info_refs(service)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Service error: {e}")

    content_type = f"application/x-{service}-advertisement"
    head = f"# service={service}\n"
    head_bytes = head.encode("utf-8")
    preamble = format(len(head_bytes) + 4, "04x").encode("ascii") + head_bytes + b"0000"
    return FastAPIResponse(content=preamble + data, media_type=content_type)


@app.post("/{owner}/{repo_name}.git/git-upload-pack")
async def git_upload_pack(owner: str, repo_name: str, request: Request):
    repo = _get_repo_or_404(owner, repo_name)
    body = await request.body()
    smart_http = GitSmartHTTP(repo)
    try:
        data = smart_http.upload_pack(body)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Upload-pack error: {e}")
    return FastAPIResponse(content=data, media_type="application/x-git-upload-pack-result")


@app.post("/{owner}/{repo_name}.git/git-receive-pack")
async def git_receive_pack(owner: str, repo_name: str, request: Request):
    repo = _get_repo_or_404(owner, repo_name)
    body = await request.body()
    print(f"\n=== DEBUG receive_pack ===")
    print(f"Body length: {len(body)}")
    print(f"Content-Type req: {request.headers.get('content-type')}")
    from git_host.protocol import parse_receive_pack_body
    updates, caps, pack_data = parse_receive_pack_body(body)
    print(f"Updates: {updates}")
    print(f"Caps: {caps}")
    print(f"Pack data length: {len(pack_data)}")
    smart_http = GitSmartHTTP(repo)
    try:
        data = smart_http.receive_pack(body)
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Receive-pack error: {e}")
    print(f"Response length: {len(data)}")
    print(f"Response hex: {data.hex()}")
    print(f"=== END DEBUG ===\n")
    return FastAPIResponse(content=data, media_type="application/x-git-receive-pack-result")
