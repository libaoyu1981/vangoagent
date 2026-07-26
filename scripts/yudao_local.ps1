param(
  [ValidateSet('status', 'patch', 'build', 'up', 'down', 'sync-from-platform')]
  [string]$Action = 'status',

  [string]$SourceDir = 'D:\vango\vangoplatform\ruoyi-vue-pro'
)

$ErrorActionPreference = 'Stop'

function Get-RepoRoot {
  return (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}

function Get-YudaoSource {
  return Join-Path (Get-RepoRoot) 'yudao\ruoyi-vue-pro'
}

function Assert-YudaoSource {
  $source = Get-YudaoSource
  if (-not (Test-Path -LiteralPath (Join-Path $source 'pom.xml'))) {
    throw "Embedded yudao source not found: $source"
  }
  return $source
}

function Get-YudaoJavaRoot([string]$Source) {
  $candidate = Join-Path $Source 'yudao-module-system\src\main\java'
  if (Test-Path -LiteralPath $candidate) {
    return $candidate
  }
  throw "Cannot find yudao-module-system Java source root under $Source"
}

function Apply-AgentOverlay {
  $root = Get-RepoRoot
  $source = Assert-YudaoSource
  $javaRoot = Get-YudaoJavaRoot $source
  $overlayJava = Join-Path $root 'deploy\yudao\overlay\java'
  Write-Host "[yudao] Apply Agent overlay: $overlayJava -> $javaRoot"
  Copy-Item -LiteralPath (Join-Path $overlayJava 'cn') -Destination $javaRoot -Recurse -Force
}

function Sync-FromPlatform {
  $root = Get-RepoRoot
  $target = Get-YudaoSource
  if (-not (Test-Path -LiteralPath (Join-Path $SourceDir 'pom.xml'))) {
    throw "SourceDir is not a ruoyi-vue-pro backend source: $SourceDir"
  }
  New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
  Write-Host "[yudao] Sync $SourceDir -> $target"
  robocopy $SourceDir $target /MIR /XD .git .idea .vscode target node_modules logs /XF *.log *.tmp *.bak
  if ($LASTEXITCODE -gt 7) {
    throw "robocopy failed with exit code $LASTEXITCODE"
  }
  Apply-AgentOverlay
  Write-Host "[yudao] Synced embedded yudao source under $target"
}

function Invoke-Compose([string[]]$Arguments) {
  $root = Get-RepoRoot
  $compose = Join-Path $root 'deploy\yudao\docker-compose.yml'
  Write-Host "[yudao] docker compose $($Arguments -join ' ')"
  & docker compose -f $compose @Arguments
  if ($LASTEXITCODE -ne 0) {
    throw "docker compose failed with exit code $LASTEXITCODE"
  }
}

switch ($Action) {
  'status' {
    $source = Assert-YudaoSource
    Write-Host "[yudao] Embedded source: $source"
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) {
      Write-Host "[yudao] Docker daemon is not running; compose status skipped."
    }
    else {
      Invoke-Compose @('ps')
    }
  }
  'patch' {
    Apply-AgentOverlay
  }
  'build' {
    Apply-AgentOverlay
    Invoke-Compose @('build', 'server')
  }
  'up' {
    Apply-AgentOverlay
    Invoke-Compose @('up', '-d', '--build')
    Write-Host '[yudao] API: http://127.0.0.1:48081/admin-api'
  }
  'down' {
    Invoke-Compose @('down')
  }
  'sync-from-platform' {
    Sync-FromPlatform
  }
}
