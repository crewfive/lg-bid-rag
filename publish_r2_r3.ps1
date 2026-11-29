param(
    [Parameter(Mandatory=$true)][string]$ReportDir,
    [switch]$CheckOnly
)
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
Set-Location $PSScriptRoot

function Invoke-Git {
    param([string[]]$GitArgs)
    & git @GitArgs
    if ($LASTEXITCODE -ne 0) { throw "Git 명령 실패: $($GitArgs[0]). 오류를 확인하세요." }
}

$statusPath = Join-Path $ReportDir "status.json"
$inventoryPath = Join-Path $ReportDir "upload_inventory.json"
$status = Get-Content -LiteralPath $statusPath -Raw -Encoding UTF8 | ConvertFrom-Json
$inventory = Get-Content -LiteralPath $inventoryPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($status.state -ne "completed") { throw "검증이 완료된 결과 폴더가 아닙니다." }
if (-not ($status.PSObject.Properties.Name -contains "publish_ready") -or -not $status.publish_ready -or $status.mode -ne "live_defaults") { throw "새 색인의 실제 기본 호출 검사가 완료된 폴더가 필요합니다." }

$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$gitRoot = (& git rev-parse --show-toplevel)
if ($LASTEXITCODE -ne 0) { throw "Git 저장소에서 실행하세요." }
if ((Resolve-Path -LiteralPath $gitRoot).Path -ne $root) { throw "저장소 루트에서 실행하세요." }

$origin = (& git remote get-url origin)
if ($LASTEXITCODE -ne 0) { throw "origin 설정이 없습니다." }
if ($origin -notmatch '^(https://github\.com/crewfive/lg-bid-rag(?:\.git)?|git@github\.com:crewfive/lg-bid-rag(?:\.git)?)$') {
    throw "예상한 crewfive/lg-bid-rag 저장소가 아닙니다. 원격 주소를 확인하세요."
}
& git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { throw "이미 staged 파일이 있습니다. 기존 작업을 정리한 뒤 실행하세요." }

$paths = @()
foreach ($item in $inventory.files) {
    $relative = [string]$item.path
    if ([IO.Path]::IsPathRooted($relative) -or $relative -match '(^|[/\\])\.\.([/\\]|$)' -or $relative -match '(^|[/\\])(\.env[^/\\]*|\.git|chroma|W_env[^/\\]*|__pycache__)([/\\]|$)') {
        throw "업로드 허용 범위 밖의 경로입니다."
    }
    if ([IO.Path]::GetExtension($relative) -notin @('.py','.ps1','.md','.json','.csv')) { throw "업로드 형식 확인 필요: $relative" }
    if ([IO.Path]::GetExtension($relative) -eq ".csv" -and $relative -notlike "r2_r3_review_bundle/*") { throw "CSV 허용 범위 밖: $relative" }
    $file = Join-Path $root $relative
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "파일 누락: $relative" }
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($hash -ne $item.sha256) { throw "검증 이후 파일이 변경됐습니다: $relative. 마무리 스크립트를 다시 실행하세요." }
    $text = Get-Content -LiteralPath $file -Raw -Encoding UTF8
    if ($text -match 'sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}') {
        throw "키 형태의 문자열이 있습니다: $relative. 내용을 공개하지 말고 확인하세요."
    }
    $paths += $relative
}
if ($paths.Count -eq 0) { throw "업로드 대상이 없습니다." }
if ($CheckOnly) {
    $paths | ForEach-Object { Write-Host $_ }
    Write-Host "업로드 대상과 해시 확인 완료. 브랜치 생성/커밋/업로드는 하지 않았습니다."
    exit 0
}
$branch = "r2-r3-final-" + (Get-Date -Format "yyyyMMdd-HHmmss")
Invoke-Git -GitArgs @('switch','-c',$branch)
Invoke-Git -GitArgs (@('add','--') + $paths)
& git diff --cached --quiet
if ($LASTEXITCODE -eq 0) {
    @{ github_uploaded = $false; github_status = "no_changes"; branch = $branch } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ReportDir "publish_receipt.json") -Encoding UTF8
    Write-Host "커밋할 변경이 없습니다. 새 브랜치: $branch"
    exit 0
}
Invoke-Git -GitArgs @('commit','-m','feat: finalize R2 R3 retrieval evaluation and integration contract')
Invoke-Git -GitArgs @('push','-u','origin',$branch)
$localCommit = (& git rev-parse HEAD).Trim()
$remoteLine = & git ls-remote origin "refs/heads/$branch"
if ($LASTEXITCODE -ne 0 -or -not $remoteLine) { throw "원격 업로드 확인 실패" }
$remoteCommit = (($remoteLine -split '\s+')[0]).Trim()
if ($localCommit -ne $remoteCommit) { throw "로컬·원격 커밋이 다릅니다." }
Write-Host "업로드 및 커밋 일치 확인 완료: $branch"
Write-Host "main에는 병합하지 않았습니다. PR 검토: https://github.com/crewfive/lg-bid-rag/compare/main...$branch"

@{ github_uploaded = $true; github_status = "verified"; branch = $branch; commit = $localCommit } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ReportDir "publish_receipt.json") -Encoding UTF8
