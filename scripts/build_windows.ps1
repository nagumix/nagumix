[CmdletBinding()]
param(
    [switch]$CI,
    [string]$UvExecutable = 'uv',
    [string]$PythonVersion = '3.12.10'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

if (-not [System.Runtime.InteropServices.RuntimeInformation]::IsOSPlatform(
        [System.Runtime.InteropServices.OSPlatform]::Windows)) {
    throw 'This build script requires Windows.'
}
if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'This build definition currently supports Windows x64 only.'
}

$previousEnvironment = $env:UV_PROJECT_ENVIRONMENT
$previousPath = $env:PATH
$previousBuildData = $env:NAGUMIX_BUILD_DATA
try {
    if ($CI) {
        if ($env:GITLAB_CI -ne 'true' -or $env:CI_JOB_ID -notmatch '^\d+$' -or
            $env:NAGUMIX_CI_COMMIT -ne $env:CI_COMMIT_SHA) { throw 'Invalid CI context.' }
        $attempt = Join-Path $root ("dist\ci\job-{0}" -f $env:CI_JOB_ID)
        if (Test-Path -LiteralPath $attempt) { throw 'CI attempt directory already exists.' }
        $env:UV_PROJECT_ENVIRONMENT = Join-Path $root (".cache\package-{0}\venv" -f $env:CI_JOB_ID)
        $env:NAGUMIX_BUILD_DATA = Join-Path $attempt 'work'
    }
    else { $env:UV_PROJECT_ENVIRONMENT = Join-Path $root '.venv-packaging' }
    & $UvExecutable sync --locked --group packaging --no-default-groups --no-install-project --python $PythonVersion
    if ($LASTEXITCODE -ne 0) { throw 'uv sync failed.' }

    $python = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts\python.exe'
    & $python -c "import sys,platform; assert sys.platform == 'win32' and platform.machine() == 'AMD64' and platform.python_version() == '$PythonVersion'"
    if ($LASTEXITCODE -ne 0) { throw 'Native x64 Python version mismatch.' }
    $version = & $python -c `
        "import pathlib,tomllib; print(tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8'))['project']['version'])"
    if ($LASTEXITCODE -ne 0 -or -not $version) { throw 'Version lookup failed.' }
    $tree = git write-tree
    if ($LASTEXITCODE -ne 0 -or -not $tree) { throw 'Candidate tree lookup failed.' }
    $candidateRoot = Join-Path 'dist\candidates' ("{0}-{1}" -f $version, $tree.Substring(0, 12))
    $inputArgs = @()
    if ($CI) {
        $candidateRoot = Join-Path $attempt ("candidate\{0}-{1}" -f $version, $tree.Substring(0, 12))
        $inputArgs = @('--ci-commit', $env:CI_COMMIT_SHA)
    }

    & $python 'scripts\prepare_release_inputs.py' $candidateRoot @inputArgs
    if ($LASTEXITCODE -ne 0) { throw 'Release input preparation failed.' }
    $sourceManifest = Join-Path $candidateRoot 'SOURCE-MANIFEST.json'

    $buildData = if ($CI) { $env:NAGUMIX_BUILD_DATA } else { Join-Path $root 'build\windows' }
    New-Item -ItemType Directory -Force -Path $buildData | Out-Null
    Copy-Item -LiteralPath $sourceManifest -Destination (Join-Path $buildData 'SOURCE-MANIFEST.json')

    & $python 'scripts\write_build_metadata.py' $sourceManifest
    if ($LASTEXITCODE -ne 0) { throw 'Build metadata generation failed.' }

    $env:PATH = "$env:WINDIR\System32;$env:WINDIR"
    & $python -m PyInstaller `
        --noconfirm --clean `
        --distpath $candidateRoot `
        --workpath (Join-Path $buildData 'pyinstaller') `
        'packaging\nagumix-windows.spec'
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    # Restore Git discovery for final committed-tree verification.
    $env:PATH = $previousPath

    $bundle = Join-Path $candidateRoot 'NaguMIX'
    $payloadReport = Join-Path $candidateRoot 'PAYLOAD-PROVENANCE.json'
    & $python 'scripts\verify_windows_payload.py' `
        $bundle $payloadReport
    if ($LASTEXITCODE -ne 0) { throw 'Windows payload verification failed.' }
    Copy-Item -LiteralPath $payloadReport -Destination (Join-Path $bundle '_internal\PAYLOAD-PROVENANCE.json')

    $zip = Join-Path $candidateRoot ("NaguMIX-{0}-windows-x64.zip" -f $version)
    Compress-Archive -LiteralPath $bundle -DestinationPath $zip -CompressionLevel Optimal
    Copy-Item -LiteralPath (Join-Path $buildData 'BUILD-METADATA.json') -Destination $candidateRoot
    if ($CI) {
        & $python 'scripts\finalize_windows_package.py' $candidateRoot
        if ($LASTEXITCODE -ne 0) { throw 'Final source/archive/checksum verification failed.' }
    }

    Get-Item -LiteralPath (Join-Path $bundle 'NaguMIX.exe'), $zip, `
            (Join-Path $candidateRoot ("NaguMIX-{0}-source.zip" -f $version)), `
            $sourceManifest, $payloadReport |
        Select-Object FullName, Length, @{Name='SHA256'; Expression={(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash}}
}
finally {
    $env:UV_PROJECT_ENVIRONMENT = $previousEnvironment
    $env:PATH = $previousPath
    $env:NAGUMIX_BUILD_DATA = $previousBuildData
}
