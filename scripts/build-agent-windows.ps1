param(
    [string]$Python,
    [string]$InnoCompiler,
    [string]$PyInstallerModulePath
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$toolsRoot = Join-Path $project '.local/agent-build-tools'
$buildId = [guid]::NewGuid().ToString('N')
$stage = Join-Path $project ".local/windows-agent-build/$buildId"
$outputDir = Join-Path $project 'dist/windows'
New-Item -ItemType Directory -Path $toolsRoot,$stage,$outputDir -Force | Out-Null

if (!$InnoCompiler) {
    $InnoCompiler = Join-Path $toolsRoot 'inno/ISCC.exe'
    if (!(Test-Path -LiteralPath $InnoCompiler)) {
        $compilerCommand = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        if ($compilerCommand) { $InnoCompiler = $compilerCommand.Source }
        else { $InnoCompiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe' }
    }
}
$compilerPath = (Resolve-Path -LiteralPath $InnoCompiler).Path
$entry = Join-Path $project 'virtualdevice/agent/desktop.py'
$installerRecipe = Join-Path $project 'deploy/windows/agent.iss'
$requirements = Join-Path $project 'deploy/windows/build-requirements.txt'
$noticeScript = Join-Path $project 'deploy/windows/package_notices.py'

$originalPythonPath = $env:PYTHONPATH
$originalTclLibrary = $env:TCL_LIBRARY
$originalTkLibrary = $env:TK_LIBRARY
Push-Location -LiteralPath $project
try {
    $env:PYTHONPATH = $null
    $env:TCL_LIBRARY = $null
    $env:TK_LIBRARY = $null
    if (!$Python) {
        $uv = (Get-Command uv.exe).Source
        $runtimeUrl = 'https://www.python.org/ftp/python/3.14.10/python-3.14.10-amd64.zip'
        $runtimeHash = 'CC28026A650970CC1570BB127312F1F9634EB67ABFE157AE6CA1ACBBC627D091'
        $runtimeZip = Join-Path $toolsRoot 'python-3.14.10-amd64.zip'
        if (!(Test-Path -LiteralPath $runtimeZip)) {
            $download = Join-Path $stage 'python-3.14.10-amd64.zip'
            Invoke-WebRequest -Uri $runtimeUrl -OutFile $download
            if ((Get-FileHash -LiteralPath $download).Hash -ne $runtimeHash) {
                throw 'Official Windows Python runtime did not match the release manifest.'
            }
            Copy-Item -LiteralPath $download -Destination $runtimeZip
        }
        if ((Get-FileHash -LiteralPath $runtimeZip).Hash -ne $runtimeHash) {
            throw "Cached Windows Python runtime did not match the release manifest. Refresh $runtimeZip."
        }
        $runtimeDir = Join-Path $stage 'python'
        Expand-Archive -LiteralPath $runtimeZip -DestinationPath $runtimeDir
        $environment = Join-Path $stage 'venv'
        & $uv venv --python (Join-Path $runtimeDir 'python.exe') $environment
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the isolated Agent build environment.' }
        $Python = Join-Path $environment 'Scripts/python.exe'
        & $uv pip install --python $Python --only-binary ':all:' --constraint requirements.lock -r $requirements
        if ($LASTEXITCODE -ne 0) { throw 'Could not install the locked Windows Agent build dependencies.' }
    }
    $pythonPath = (Resolve-Path -LiteralPath $Python).Path
    if ($PyInstallerModulePath) {
        $env:PYTHONPATH = (Resolve-Path -LiteralPath $PyInstallerModulePath).Path
    }
    & $pythonPath -c "import platform, sys, tkinter; assert sys.platform == 'win32' and platform.machine() == 'AMD64' and sys.version_info[:3] == (3, 14, 10); tkinter.Tcl()"
    if ($LASTEXITCODE -ne 0) { throw 'Build with the official CPython 3.14.10 Windows x64 runtime, including Tcl/Tk.' }

    $version = & $pythonPath -c "from virtualdevice import __version__; print(__version__)"
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') {
        throw 'Could not read a valid Windows package version.'
    }

    $bundleRoot = Join-Path $stage 'bundle'
    $pyInstallerArgs = @(
        '-m', 'PyInstaller', '--noconfirm', '--onedir', '--console', '--hide-console', 'hide-early', '--noupx',
        '--name', 'VirtualDevice-Agent', '--paths', $project,
        '--workpath', (Join-Path $stage 'work'), '--distpath', $bundleRoot, '--specpath', $stage,
        '--exclude-module', 'esptool', '--exclude-module', 'virtualdevice.agent.probe',
        '--exclude-module', 'virtualdevice.agent.esp32_session',
        '--exclude-module', 'setuptools', '--exclude-module', '_distutils_hack', '--exclude-module', 'packaging',
        '--collect-binaries', 'libusb_package', $entry
    )
    & $pythonPath @pyInstallerArgs
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller exited with $LASTEXITCODE." }

    $agentBundle = Join-Path $bundleRoot 'VirtualDevice-Agent'
    $desktopExe = Join-Path $agentBundle 'VirtualDevice-Agent.exe'
    # Win10 and later ship the UCRT and API sets. Use the operating system's servicing copies.
    $internal = Join-Path $agentBundle '_internal'
    Get-ChildItem -LiteralPath $internal -File | Where-Object {
        $_.Name -like 'api-ms-win-*.dll' -or $_.Name -eq 'ucrtbase.dll'
    } | ForEach-Object { Remove-Item -LiteralPath $_.FullName }

    & $pythonPath $noticeScript $agentBundle (Split-Path -Parent $compilerPath) `
        (Join-Path $toolsRoot 'license-inputs') (Join-Path $stage 'work/VirtualDevice-Agent')
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify and stage third-party licenses and corresponding source.' }

    $builtVersion = & $desktopExe --version
    if ($LASTEXITCODE -ne 0 -or $builtVersion -ne $version) { throw 'Frozen Agent failed to start.' }

    $installerTemp = Join-Path $stage 'installer'
    New-Item -ItemType Directory -Path $installerTemp -Force | Out-Null
    & $compilerPath /Qp "/DAgentBundle=$agentBundle" "/DAgentVersion=$version" "/DInstallerOutput=$installerTemp" $installerRecipe
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup compiler exited with $LASTEXITCODE." }

    $filename = 'VirtualDevice-Agent-Setup.exe'
    $stagedInstaller = Join-Path $installerTemp $filename
    $installer = Join-Path $outputDir $filename
    & $pythonPath -c "import os, sys; os.replace(sys.argv[1], sys.argv[2])" $stagedInstaller $installer
    if ($LASTEXITCODE -ne 0) { throw 'Could not publish the completed installer to dist/windows.' }

    Get-FileHash -Algorithm SHA256 -LiteralPath $installer
} finally {
    $env:PYTHONPATH = $originalPythonPath
    $env:TCL_LIBRARY = $originalTclLibrary
    $env:TK_LIBRARY = $originalTkLibrary
    Pop-Location
}
