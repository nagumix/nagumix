# Shared by native GUI tests and packaging. Read the pin even with UV_NO_CONFIG.
function Get-NaguMixPythonRequest {
    $pin = (Get-Content -LiteralPath (Join-Path $PSScriptRoot '../.python-version') -Raw).Trim()
    if ($pin -notmatch '^3\.12\.(0|[1-9][0-9]*)$') { throw 'Expected a stable Python 3.12.x pin.' }
    return "cpython-$pin-windows-x86_64-none"
}

function Install-NaguMixCiPython([string]$UvExecutable) {
    if (-not $env:UV_PYTHON_INSTALL_DIR) { throw 'Missing job-local Python directory.' }
    $request = Get-NaguMixPythonRequest
    $env:UV_PYTHON_INSTALL_REGISTRY = '0'
    $env:UV_PYTHON_DOWNLOADS = 'manual'
    try {
        & $UvExecutable python install --no-bin --no-registry $request | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Pinned managed Python installation failed.' }
    }
    finally { $env:UV_PYTHON_DOWNLOADS = 'never' }
    $python = & $UvExecutable python find --managed-python --system $request
    if ($LASTEXITCODE -ne 0 -or -not $python) { throw 'Pinned Python lookup failed.' }
    & $python ./scripts/check_python.py | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Managed Python mismatch.' }
    return $python
}
