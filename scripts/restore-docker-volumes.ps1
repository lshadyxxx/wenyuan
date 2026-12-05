# Restores a trusted, quiesced four-volume backup into a new set of local Docker volumes.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$BackupDirectory,

    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9][a-z0-9_-]*$')]
    [string]$VolumePrefix
)

$ErrorActionPreference = 'Stop'
$backup = (Resolve-Path -LiteralPath $BackupDirectory).Path
$manifest = Get-Content -LiteralPath (Join-Path $backup 'manifest.json') -Raw | ConvertFrom-Json
$services = 'postgres', 'redis', 'minio', 'milvus'
if ($manifest.format -ne 1 -or @($manifest.volumes).Count -ne $services.Count) {
    throw 'Expected a version 1 backup with four volumes.'
}

$knownVolumes = @(docker volume ls --format '{{.Name}}')
if ($LASTEXITCODE -ne 0) { throw 'Could not list Docker volumes.' }
foreach ($service in $services) {
    $name = "${VolumePrefix}_${service}_data"
    if ($knownVolumes -ccontains $name) { throw "Volume already exists: $name. Choose a new prefix." }

    $archive = "$service.tar.gz"
    $entry = @($manifest.volumes | Where-Object service -CEQ $service)
    if ($entry.Count -ne 1 -or $entry[0].file -cne $archive) { throw "Invalid manifest entry for $service." }
    $file = Get-Item -LiteralPath (Join-Path $backup $archive)
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
    if ($file.PSIsContainer -or $file.Length -ne $entry[0].bytes -or $hash -ne $entry[0].sha256) {
        throw "Backup archive did not match its manifest: $archive"
    }
}

$restoreId = [guid]::NewGuid().ToString('N')
$created = [System.Collections.Generic.List[string]]::new()
try {
    foreach ($service in $services) {
        $name = "${VolumePrefix}_${service}_data"
        docker volume create --label "wenyuan.restore=$restoreId" $name | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not create volume: $name" }
        $owner = docker volume inspect --format '{{index .Labels "wenyuan.restore"}}' $name
        if ($LASTEXITCODE -ne 0 -or $owner -cne $restoreId) { throw "Another process owns volume: $name" }
        $created.Add($name)

        docker run --rm --network none `
            --mount "type=bind,source=$backup,target=/backup,readonly" `
            --mount "type=volume,source=$name,target=/restore,volume-nocopy" `
            --entrypoint /bin/sh postgres:17 -ec `
            'test -z "$(ls -A /restore)" && tar --numeric-owner -xzf "/backup/$1.tar.gz" -C /restore' sh $service
        if ($LASTEXITCODE -ne 0) { throw "Could not restore volume: $name" }
    }
} catch {
    foreach ($name in $created) {
        $owner = docker volume inspect --format '{{index .Labels "wenyuan.restore"}}' $name
        if ($LASTEXITCODE -eq 0 -and $owner -ceq $restoreId) { docker volume rm $name | Out-Null }
    }
    throw
}

'DATA_VOLUMES_EXTERNAL=true'
foreach ($service in $services) {
    "{0}_DATA_VOLUME={1}_{2}_data" -f $service.ToUpperInvariant(), $VolumePrefix, $service
}
