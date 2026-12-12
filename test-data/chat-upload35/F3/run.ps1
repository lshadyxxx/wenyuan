param(
    [string]$Python = 'backend/.venv/Scripts/python.exe',
    [string]$XlrdWheel = '',
    [switch]$Docker,
    [switch]$BuildImage
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
Set-Location $repo
$fixture = Join-Path $repo 'test-data/chat-upload35/F3'
$backend = Join-Path $repo 'backend'
$venv = Join-Path $fixture '.venv'
$wheelName = 'xlrd-2.0.2-py2.py3-none-any.whl'
$expected = 'ea762c3d29f4cca48d82df517b6d89fbce4db3107f9d78713e48cd321d5c9aa9'
function Assert-Exit([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed: exit $LASTEXITCODE" }
}
if (-not (Test-Path (Join-Path $venv 'Scripts/python.exe'))) {
    if (-not $XlrdWheel) { throw 'Pass -XlrdWheel with the vetted official 2.0.2 wheel; no shared install is performed.' }
    if ((Get-FileHash $XlrdWheel -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw 'xlrd wheel digest mismatch' }
    & $Python -m venv --system-site-packages $venv
    Assert-Exit 'Create ticket venv'
    Copy-Item $XlrdWheel (Join-Path $venv $wheelName)
    & (Join-Path $venv 'Scripts/python.exe') -m pip install --no-index --no-deps --ignore-installed (Join-Path $venv $wheelName)
    Assert-Exit 'Install isolated xlrd'
}
$env:PYTHONPATH = $backend + ';' + (Join-Path $venv 'Lib/site-packages')
$env:PYTHONDONTWRITEBYTECODE = '1'
& $Python -c "import app,xlrd; from pathlib import Path; print(app.__file__); assert Path(app.__file__).resolve()==Path('backend/app/__init__.py').resolve(); assert xlrd.__version__=='2.0.2'"
Assert-Exit 'Verify current application import'
& $Python -m pytest backend/tests/unit/chat_upload35/f3 backend/tests/api/chat_upload35/f3 backend/tests/unit/chat_upload35/p0_manifest backend/tests/unit/test_parsed_output.py backend/tests/unit/test_batch_resource_binding.py -q -p no:cacheprovider -W error --tb=short 2>&1 | Tee-Object (Join-Path $fixture 'evidence/pytest.log')
Assert-Exit 'F3 and provenance regression'
if ($BuildImage) {
    if (-not (Test-Path (Join-Path $venv $wheelName))) { throw 'Copy the verified xlrd wheel into F3/.venv before building the disposable image.' }
    if ((Get-FileHash (Join-Path $venv $wheelName) -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw 'xlrd wheel digest mismatch' }
    docker build -f (Join-Path $fixture 'Dockerfile.verify') -t chat35-f3-office-verify:local $fixture
    Assert-Exit 'Build ticket-only verification image'
}
if ($Docker) {
    docker run --rm --name chat35-f3-full --user 10001:10001 --network none --read-only --cap-drop ALL --security-opt no-new-privileges --memory 2g --cpus 2 --pids-limit 256 --tmpfs /tmp:rw,nosuid,size=512m --env HOME=/tmp --env F3_FULL_OFFICE=1 --mount "type=bind,source=$backend,target=/workspace,readonly" --mount "type=bind,source=$fixture,target=/evidence" --entrypoint /usr/local/bin/python chat35-f3-office-verify:local /evidence/run_app313.py 2>&1 | Tee-Object (Join-Path $fixture 'evidence/app313-full-run.log')
    Assert-Exit 'Actual ten-format application parsing and normalization'
    $engine = Join-Path $backend 'app/processing/engines/builtin/extended_office'
    $samples = Join-Path $fixture 'samples'
    docker run --rm --name chat35-f3-security --user 10001:10001 --network none --read-only --cap-drop ALL --security-opt no-new-privileges --memory 2g --cpus 2 --pids-limit 256 --tmpfs /tmp:rw,nosuid,size=512m --env HOME=/tmp --mount "type=bind,source=$engine,target=/f3,readonly" --mount "type=bind,source=$samples,target=/samples,readonly" --mount "type=bind,source=$fixture,target=/evidence" --entrypoint /usr/bin/python3 chat35-f3-office-verify:local /evidence/run_sandbox.py 2>&1 | Tee-Object (Join-Path $fixture 'evidence/sandbox-run.log')
    Assert-Exit 'Exact worker isolation and process cleanup'
}
