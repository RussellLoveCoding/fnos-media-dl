$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$fnpack = Get-Command fnpack -ErrorAction SilentlyContinue
if (-not $fnpack) {
    $local = Get-ChildItem -Path $RootDir -Filter "fnpack*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($local) { $fnpackPath = $local.FullName }
    else {
        Write-Host "未找到 fnpack，请从 https://static2.fnnas.com/fnpack/ 下载 fnpack-1.2.3-windows-amd64.exe 放到仓库根目录或加入 PATH。" -ForegroundColor Yellow
        exit 1
    }
} else {
    $fnpackPath = $fnpack.Source
}

$verLine = Select-String -Path "fnos\manifest" -Pattern '^version\s*=\s*(\S+)'
$ver = $verLine.Matches[0].Groups[1].Value

New-Item -ItemType Directory -Force -Path "dist" | Out-Null
Push-Location "fnos"
& $fnpackPath build
Pop-Location

Move-Item -Force "fnos\media-dl.fpk" "dist\media-dl-$ver.fpk"
(Get-FileHash "dist\media-dl-$ver.fpk" -Algorithm SHA256).Hash.ToLower() + "  media-dl-$ver.fpk" | Set-Content "dist\media-dl-$ver.fpk.sha256" -Encoding ASCII
Write-Host "构建完成: dist\media-dl-$ver.fpk" -ForegroundColor Green
