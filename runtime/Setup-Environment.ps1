param([switch]$DependenciesOnly)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
Set-Location -LiteralPath $PSScriptRoot

function Find-Python {
    # 基础 Python 只从「系统级」位置查找。
    # 注意：.venv\Scripts\python.exe 不能作为候选——它是「被重建」的对象。
    # 整包拷到别的电脑后，其 pyvenv.cfg 仍指向旧机器的 Python，运行会抛
    # "did not find executable at ..."，在 $ErrorActionPreference='Stop' 下直接终止脚本。
    $paths = @()
    if ($env:LOCALAPPDATA) {
        $paths += @(Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $probePreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        $discovered = & py -3 -c 'import sys; print(sys.executable)' 2>$null
        $probeExit = $LASTEXITCODE
        $ErrorActionPreference = $probePreference
        if ($probeExit -eq 0 -and $discovered) { $paths += @($discovered | Select-Object -First 1) }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $command = (Get-Command python).Source
        if ($command -notmatch 'WindowsApps') { $paths += $command }
    }
    foreach ($candidate in $paths) {
        if (-not $candidate -or -not (Test-Path -LiteralPath $candidate)) { continue }
        $ok = $false
        $probePreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            & $candidate -c 'import sys, venv; assert sys.version_info >= (3, 8)' 2>$null
            $ok = ($LASTEXITCODE -eq 0)
        } catch {
            $ok = $false
        } finally {
            $ErrorActionPreference = $probePreference
        }
        if ($ok) { return $candidate }
    }
    return $null
}

function Get-Winget {
    # 先从 PATH 找；winget 常驻 WindowsApps 但当前会话 PATH 可能未刷新，补查一次。
    $cmd = Get-Command winget -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    if ($env:LOCALAPPDATA) {
        $local = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\winget.exe'
        if (Test-Path -LiteralPath $local) { return $local }
    }
    return $null
}

function Install-Winget {
    # 没有 winget 时先装它（Microsoft 官方 aka.ms/getwinget 获取 App Installer），
    # 用它再来装 Python。失败则打开商店页面让用户手动安装，不静默卡死。
    Write-Host '未找到 winget，正在尝试自动安装 Windows 包管理器（需要联网）……'
    $bundle = Join-Path $env:TEMP 'Microsoft.DesktopAppInstaller_8wekyb3d8bbwe.msixbundle'
    try {
        Invoke-WebRequest -UseBasicParsing -Uri 'https://aka.ms/getwinget' -OutFile $bundle
        Add-AppxPackage -Path $bundle
        Write-Host 'winget（应用安装程序）安装成功。'
    } catch {
        Write-Host '自动安装 winget 失败，正在打开 Microsoft Store 的「应用安装程序」页面。' -ForegroundColor Yellow
        Write-Host '请在商店中点击“安装/获取”，完成后重新双击本入口。' -ForegroundColor Yellow
        try { Start-Process 'ms-windows-store://pdp/?productid=9NBLGGH4NNS1' } catch { }
        throw 'winget 未安装成功，已停止。'
    } finally {
        if (Test-Path -LiteralPath $bundle) { Remove-Item -LiteralPath $bundle -Force -ErrorAction SilentlyContinue }
    }
    # 刷新当前会话 PATH 后再定位 winget
    if ($env:LOCALAPPDATA) {
        $env:Path = (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps') + ';' + $env:Path
    }
    $w = Get-Winget
    if (-not $w) { throw 'winget 安装后仍未能定位，请重新打开安装入口。' }
    return $w
}

function Install-PythonViaWinget {
    param([string]$WingetPath)
    Write-Host '正在通过 winget 安装 Python 3.13（需要联网）……'
    & $WingetPath install --id Python.Python.3.13 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw 'Python 安装未成功，已停止。' }
}

# ===== 主流程（按需获取 Python）=====
# 决策：
#   1) 有 Python（无论有没有 winget） -> 直接安装依赖；
#   2) 没 Python、有 winget           -> 用 winget 装 Python -> 安装依赖；
#   3) 没 Python、也没 winget         -> 先装 winget -> 装 Python -> 安装依赖。
$basePython = Find-Python
if (-not $basePython) {
    $winget = Get-Winget
    if (-not $winget) {
        $winget = Install-Winget
    }
    Install-PythonViaWinget -WingetPath $winget
    $basePython = Find-Python
    if (-not $basePython) { throw '未定位到新安装的 Python，请重新打开安装入口。' }
}

$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$venvOk = $false
if (Test-Path -LiteralPath $venvPython) {
    $probePreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $venvPython -c 'import sys' 2>$null
        $venvOk = ($LASTEXITCODE -eq 0)
    } catch {
        $venvOk = $false
    } finally {
        $ErrorActionPreference = $probePreference
    }
}
if (-not $venvOk) {
    # 整个文件夹被拷到别的电脑后，旧 .venv 指向的路径已失效，必须重建
    if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.venv')) {
        Write-Host '检测到失效的 Python 环境（可能整包拷贝过），正在重建……'
        Remove-Item -LiteralPath (Join-Path $PSScriptRoot '.venv') -Recurse -Force
    }
    Write-Host '正在准备独立 Python 环境……'
    & $basePython -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw '创建 Python 环境失败。' }
}
Write-Host '正在从随包文件安装 Python 依赖……'
& $venvPython -m pip install --no-index --find-links (Join-Path $PSScriptRoot 'dependencies') -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，已停止。' }
& $venvPython -B (Join-Path $PSScriptRoot 'unlock.py') check
if ($LASTEXITCODE -ne 0) { throw '解锁资料自检失败。' }
if (-not $DependenciesOnly) {
    $driverPath = Join-Path $PSScriptRoot 'drivers\Qualcomm_QDLoader_Setup.exe'
    $info = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'drivers\installer-info.json') -Raw | ConvertFrom-Json
    if ((Get-FileHash -LiteralPath $driverPath -Algorithm SHA256).Hash -ne $info.sha256) { throw '高通驱动文件校验失败。' }
    Write-Host '即将打开高通驱动安装程序。请允许管理员提示，并按向导完成安装。'
    $process = Start-Process -FilePath $driverPath -Verb RunAs -Wait -PassThru
    if ($process.ExitCode -notin @(0, 1641, 3010)) { throw "驱动安装程序退出码：$($process.ExitCode)。请检查安装向导结果。" }
    Write-Host '驱动安装程序已结束；若向导要求重启电脑，请先重启。'
}
Write-Host '依赖已准备好。手机开机连电脑后，双击“一键解锁.cmd”即可（脚本会自动重启进 9008）。' -ForegroundColor Green
