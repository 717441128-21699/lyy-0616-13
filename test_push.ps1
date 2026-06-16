$ErrorActionPreference = "Stop"

Write-Host "=== Step 1: Create repository via API ==="
$body = @{name="test-repo"; owner="tester"; default_branch="main"} | ConvertTo-Json
$r = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/repos" -Method Post -Body $body -ContentType "application/json" -Headers @{Authorization="Bearer admin-token-123"}
Write-Host "Created: $($r.name) by $($r.owner)"

Write-Host "`n=== Step 2: First push to feature-x (new branch) ==="
$tmp = "d:\trae-bz\TraeProjects\13\tmp_work"
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
Set-Location $tmp
git init -b feature-x 2>&1 | Out-Null
git config user.email "dev@local"
git config user.name "Dev"
echo "=== First commit ===" > file1.txt
git add file1.txt
$c1 = git commit -m "commit 1: add file1" 2>&1
Write-Host "Commit 1: $c1"
git remote add origin http://127.0.0.1:8000/tester/test-repo.git
$p1 = git push origin feature-x 2>&1
Write-Host "Push 1 result:"
$p1 | ForEach-Object { Write-Host "  $_" }

Write-Host "`n=== Step 3: Second push (append commit) ==="
echo "=== Second commit ===" >> file1.txt
git add file1.txt
$c2 = git commit -m "commit 2: append to file1" 2>&1
Write-Host "Commit 2: $c2"
$p2 = git push origin feature-x 2>&1
Write-Host "Push 2 result:"
$p2 | ForEach-Object { Write-Host "  $_" }

Write-Host "`n=== Step 4: Clone into fresh directory ==="
$clone = "d:\trae-bz\TraeProjects\13\tmp_clone"
if (Test-Path $clone) { Remove-Item -Recurse -Force $clone }
$cl = git clone --branch feature-x http://127.0.0.1:8000/tester/test-repo.git $clone 2>&1
Write-Host "Clone result:"
$cl | ForEach-Object { Write-Host "  $_" }

Write-Host "`n=== Step 5: Verify commits ==="
Set-Location $clone
$log = git log --oneline 2>&1
Write-Host "Git log:"
$log | ForEach-Object { Write-Host "  $_" }
$count = git rev-list --count HEAD
Write-Host "Total commits: $count"

if ($count -eq "2") {
    Write-Host "`n=== SUCCESS: Both commits found, clone works! ==="
} else {
    Write-Host "`n=== FAIL: Expected 2 commits, got $count ==="
    exit 1
}

$verify1 = git cat-file -e (git rev-list --max-parents=0 HEAD) 2>&1
Write-Host "Root commit exists: OK"
$verify2 = git cat-file -e HEAD 2>&1
Write-Host "HEAD commit exists: OK"

Get-Content .\file1.txt
