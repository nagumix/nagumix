# Native Windows shell runner entry point (PowerShell 5.1 or newer).
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$exitCode = 1
New-Item -ItemType Directory -Force -Path 'dist/ci' | Out-Null
Start-Transcript -Path 'dist/ci/packaging.log' -Force
try {
    if ($env:GITLAB_CI -ne 'true' -or $env:OS -ne 'Windows_NT' -or
        $env:CI_COMMIT_REF_PROTECTED -ne 'true' -or $env:CI_PROJECT_PATH -ne 'nagumix/nagumix' -or
        $env:NAGUMIX_WINDOWS_PACKAGE -ne '1' -or $env:CI_JOB_ID -notmatch '^\d+$') {
        throw 'Packaging requires an explicitly requested, protected project CI job on Windows.'
    }
    if ($env:CI_PIPELINE_SOURCE -notin @('push', 'web', 'merge_request_event') -or $env:CI_COMMIT_TAG) {
        throw 'Ineligible pipeline source.'
    }
    if (-not (Test-Path -LiteralPath "$env:SystemRoot/System32/MSVCP140.dll")) {
        throw 'Install the Microsoft Visual C++ v14 x64 runtime on the runner before packaging.'
    }
    if ($env:UV_VERSION -ne '0.12.6') { throw 'Unexpected uv version pin.' }
    if ($env:NAGUMIX_WINDOWS_INSTALLER -eq '1' -and (
        $env:NAGUMIX_WIX_EULA_ACCEPTED -ne '1' -or $env:NAGUMIX_VC_ACQUISITION_APPROVED -ne '1')) {
        throw 'Installer requires explicit WiX terms acceptance and Microsoft acquisition approval before building.'
    }
    $tools = Join-Path (Get-Location) (".cache/package-{0}/tools" -f $env:CI_JOB_ID)
    if (Test-Path -LiteralPath $tools) { throw 'Tools directory already exists for this job.' }
    New-Item -ItemType Directory -Path $tools | Out-Null
    $env:UV_UNMANAGED_INSTALL = $tools
    $installer = Join-Path $tools 'install.ps1'
    Invoke-WebRequest -UseBasicParsing -Uri "https://astral.sh/uv/$env:UV_VERSION/install.ps1" -OutFile $installer
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installer
    if ($LASTEXITCODE -ne 0) { throw 'uv installation failed.' }
    $uv = Join-Path $tools 'uv.exe'
    $uvVersion = & $uv --version
    if ($LASTEXITCODE -ne 0 -or $uvVersion -notmatch '^uv 0\.12\.6(\s|$)') { throw 'uv pin mismatch.' }
    $env:UV_CACHE_DIR = Join-Path $tools '../downloads'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $tools '../python'
    $env:UV_PYTHON_BIN_DIR = Join-Path $tools '../bin'
    $env:UV_PYTHON_INSTALL_REGISTRY = '0'
    $env:UV_PYTHON_DOWNLOADS = 'automatic'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:UV_NO_BUILD = '1'
    $env:UV_NO_CONFIG = '1'
    $env:NAGUMIX_CI_COMMIT = $env:CI_COMMIT_SHA
    & $uv python install 'cpython-3.12.10-windows-x86_64-none'
    if ($LASTEXITCODE -ne 0) { throw 'Pinned managed Python installation failed.' }
    $python = & $uv python find 'cpython-3.12.10-windows-x86_64-none'
    if ($LASTEXITCODE -ne 0) { throw 'Pinned Python lookup failed.' }
    & $python -c "import os; from scripts.prepare_release_inputs import require_committed_source; require_committed_source(os.environ['CI_COMMIT_SHA'])"
    if ($LASTEXITCODE -ne 0) { throw 'CI source eligibility failed.' }
    # This record is private CI evidence, never copied into the distributable zip.
    $privateProof = [ordered]@{
        source_commit = $env:CI_COMMIT_SHA
        source_tree = (git rev-parse 'HEAD^{tree}')
        project_id = $env:CI_PROJECT_ID
        pipeline_id = $env:CI_PIPELINE_ID
        pipeline_url = $env:CI_PIPELINE_URL
        job_id = $env:CI_JOB_ID
        job_url = $env:CI_JOB_URL
        runner_id = $env:CI_RUNNER_ID
        runner_version = $env:CI_RUNNER_VERSION
        runner_arch = $env:CI_RUNNER_EXECUTABLE_ARCH
        powershell = $PSVersionTable.PSVersion.ToString()
        uv = $uvVersion
        uv_sha256 = (Get-FileHash -LiteralPath $uv -Algorithm SHA256).Hash
        retained_days = 30
        acceptance = 'pending; build success alone is not acceptance'
    }
    $privateProof | ConvertTo-Json | Set-Content -LiteralPath 'dist/ci/CI-PROVENANCE.json' -Encoding UTF8
    & ./scripts/build_windows.ps1 -CI -UvExecutable $uv -PythonVersion '3.12.10'
    if ($env:NAGUMIX_WINDOWS_INSTALLER -eq '1') {
        $candidateParent = Join-Path 'dist/ci' ("job-{0}/candidate" -f $env:CI_JOB_ID)
        $candidates = @(Get-ChildItem -LiteralPath $candidateParent -Directory)
        if ($candidates.Count -ne 1) { throw 'Expected one accepted CI payload.' }
        $packagingPython = Join-Path $tools '../venv/Scripts/python.exe'
        & ./scripts/ci_windows_installer.ps1 -Candidate $candidates[0].FullName -PythonExecutable $packagingPython
    }
    $exitCode = 0
}
catch {
    Write-Output $_.Exception.Message
}
finally { Stop-Transcript }
exit $exitCode
