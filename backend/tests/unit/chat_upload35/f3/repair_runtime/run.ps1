param(
    [ValidateSet(10001, 11035)][int]$Uid = 10001,
    [string]$Image = 'wenyuan-api:latest'
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../../../../../..')).Path
$appSource = Join-Path $repo 'backend/app'
$samples = Join-Path $repo 'test-data/chat-upload35/F3/samples'
foreach ($required in @((Join-Path $appSource 'processing/engines/builtin/extended_office/uno_worker.py'), (Join-Path $samples 'minimal.doc'))) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Missing expected runtime input: $required" }
}
$containerName = 'chat35-f3-r1-verify-' + $Uid
# No cpus/memory/tmpfs tuning: exercise production default resource behavior.
# Only the approved container task ceiling and isolated UID are explicit.
docker run --rm --name $containerName --user ($Uid.ToString() + ':' + $Uid.ToString()) --network none --pids-limit 128 --env PYTHONDONTWRITEBYTECODE=1 --env F3_REPAIR_RUNTIME=1 --mount "type=bind,source=$appSource,target=/app/app,readonly" --mount "type=bind,source=$samples,target=/samples,readonly" --mount "type=bind,source=$PSScriptRoot,target=/repair,readonly" --entrypoint /usr/local/bin/python $Image -m unittest discover -s /repair -v
if ($LASTEXITCODE -ne 0) { throw "F3-R1 production runtime checks failed: $LASTEXITCODE" }
