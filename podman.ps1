# Podman management script for YAPM on Windows. Keep it matching podman.sh (Linux)
param(
    [switch]$Start,
    [switch]$Build,
    [switch]$Stop,
    [switch]$FullRebuild,
    [switch]$DeleteAll,
    [switch]$JustNtfy,
    [switch]$Logs,
    [switch]$Help
)

### YAPM
$YapmPort = 8000
$YapmName = "podman_yapm"
$YapmImage = "localhost/yapm:latest"
# Everything YAPM saves is in this folder. Change it to move to another drive
$YapmPath = "$HOME\yapm"
$DataPath = "$YapmPath\data"         # database, login and subscriptions.opml
$PodcastPath = "$YapmPath\podcasts"  # episodes
$ImagePath = "$YapmPath\image"       # cover art

### ntfy.sh
$NtfyPort = 8001
$NtfyName = "podman_ntfy"
$NtfyImage = "docker.io/binwiederhier/ntfy:v2.5.0"
$NtfyPath = "$HOME\podman\ntfy"

function Show-Usage {
    Write-Host @"
Podman management script for YAPM. Flags you can pass below are:

-Start:       Start the containers (recreates them if they already exist)
-Stop:        Stop and remove the containers
-Build:       Build the image. Do this after changing code or API keys
-FullRebuild: Stop everything, delete the images, build again and start
-DeleteAll:   Stop everything and delete the images
-JustNtfy:    Only start ntfy
-Logs:        Follow the YAPM output (Ctrl+C to stop following)
-Help:        Display this text

Nothing here deletes your files. They are all in: $YapmPath
If the database is lost, YAPM rebuilds it from data\subscriptions.opml
and the podcasts folder the next time it starts.
"@
}

function Assert-Podman([string]$Action) {
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Failed to $Action. If podman could not connect, run: podman machine start" -ForegroundColor Red
        exit 1
    }
}

function Build-Yapm {
    podman build -t $YapmImage $PSScriptRoot
    Assert-Podman "build YAPM"
}

function Start-Yapm {
    New-Item -ItemType Directory -Force $DataPath, $PodcastPath, $ImagePath | Out-Null
    podman run --replace --detach --restart on-failure --name $YapmName `
        -p "${YapmPort}:8000" `
        --volume "${DataPath}:/app/data" `
        --volume "${PodcastPath}:/app/static/podcasts" `
        --volume "${ImagePath}:/app/static/image" `
        $YapmImage
    Assert-Podman "start YAPM"
    Write-Host "YAPM: http://127.0.0.1:$YapmPort"
    Write-Host "Files: $YapmPath"
}

function Start-Ntfy {
    New-Item -ItemType Directory -Force "$NtfyPath\data" | Out-Null
    podman run --replace --detach --restart on-failure --name $NtfyName `
        -p "${NtfyPort}:80" `
        --volume "$NtfyPath\data:/var/cache/ntfy" `
        $NtfyImage serve
    Assert-Podman "start ntfy"
    Write-Host "ntfy: http://127.0.0.1:$NtfyPort (in YAPM settings use http://host.containers.internal:$NtfyPort)"
}

function Stop-All {
    podman rm --force --ignore --time 10 $YapmName $NtfyName
    Assert-Podman "stop the containers"
}

function Remove-Images {
    podman rmi --ignore $YapmImage $NtfyImage
    Assert-Podman "delete the images"
}

if ($Help -or $PSBoundParameters.Count -eq 0) { Show-Usage; exit }

if ($Stop) { Stop-All }
if ($DeleteAll) { Stop-All; Remove-Images }
if ($FullRebuild) { Stop-All; Remove-Images }
if ($Build -or $FullRebuild) { Build-Yapm }
if ($Start -or $FullRebuild) { Start-Yapm; Start-Ntfy }
elseif ($JustNtfy) { Start-Ntfy }
if ($Logs) { podman logs --follow $YapmName }
