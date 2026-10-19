#requires -Version 7.4
# Accept existing CI bytes only; no compiler, Python bootstrap or runtime installation.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$output = Join-Path (Get-Location) 'dist/acceptance'
New-Item -ItemType Directory -Force -Path $output | Out-Null
$report = [ordered]@{
    status = 'failed'
    acceptance_source = $env:CI_COMMIT_SHA
    pipeline_id = $env:CI_PIPELINE_ID
    job_id = $env:CI_JOB_ID
    runner_id = $env:CI_RUNNER_ID
    checks = @()
    operations = @()
    limitations = @('existing-runtime host; Python absence untested',
        'no visible installer, consent/cancellation, taskbar/fullscreen or image-paint observation',
        'no upgrade, offline, reboot or WinGet acceptance')
}
$setup = $null
$installationAttempted = $false
$installerRunning = $false
$createdSettings = $false
$createdSettingsDirectory = $false
$exitCode = 1

function Assert-Hash($Path, $Expected) {
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Expected) {
        throw "SHA256 mismatch: $Path"
    }
}

function Get-RuntimeState {
    $registration = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64'
    $files = [ordered]@{}
    foreach ($name in @('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')) {
        $path = Join-Path "$env:SystemRoot/System32" $name
        $version = [Diagnostics.FileVersionInfo]::GetVersionInfo($path)
        $files[$name] = [ordered]@{
            version = '{0}.{1}.{2}.{3}' -f $version.FileMajorPart, $version.FileMinorPart, $version.FileBuildPart, $version.FilePrivatePart
            sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        }
    }
    return [ordered]@{
        installed = $registration.Installed
        version = '{0}.{1}.{2}.{3}' -f $registration.Major, $registration.Minor, $registration.Bld, $registration.Rbld
        files = $files
    }
}

function Get-SettingsState {
    $state = [ordered]@{}
    if (Test-Path -LiteralPath $settingsDirectory) {
        foreach ($file in Get-ChildItem -LiteralPath $settingsDirectory -File -Recurse | Sort-Object FullName) {
            $state[$file.FullName] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
        }
    }
    return ($state | ConvertTo-Json -Compress)
}

function Invoke-Setup($Action, $LogName = $Action) {
    $log = Join-Path $output "$LogName.log"
    $process = Start-Process -FilePath $setup -ArgumentList "/$Action /quiet /norestart NoElevate=1 /log `"$log`"" -PassThru -WindowStyle Hidden
    $script:installerRunning = $true
    if (-not $process.WaitForExit(180000)) {
        throw "Setup $Action exceeded three minutes; no concurrent cleanup will be attempted."
    }
    $script:installerRunning = $false
    $process.Refresh()
    $report.operations += [ordered]@{ action = $Action; log = "$LogName.log"; exit_code = $process.ExitCode }
    if ($process.ExitCode -ne 0) {
        throw "Setup $Action returned $($process.ExitCode); no reboot is permitted."
    }
}

function Assert-InstalledPayload {
    $expected = @($manifest.PSObject.Properties)
    $actual = @(Get-ChildItem -LiteralPath $installDirectory -File -Recurse)
    if ($actual.Count -ne $expected.Count) { throw 'Installed payload file-count mismatch.' }
    foreach ($entry in $expected) {
        if ($entry.Name -notmatch '^NaguMIX/[^:]+' -or $entry.Name -match '(^|/)\.\.(/|$)') {
            throw 'Unsafe bundle manifest path.'
        }
        Assert-Hash (Join-Path $installDirectory $entry.Name.Substring(8)) $entry.Value
    }
}

try {
    if ($env:GITLAB_CI -ne 'true' -or $env:OS -ne 'Windows_NT' -or
        $env:CI_PROJECT_PATH -ne 'nagumix/nagumix' -or $env:CI_COMMIT_REF_PROTECTED -ne 'true' -or
        $env:NAGUMIX_WINDOWS_ACCEPTANCE -ne '1' -or $env:NAGUMIX_WINDOWS_ACCEPTANCE_APPROVED -ne '1' -or
        $env:CI_JOB_ID -notmatch '^\d+$' -or $env:NAGUMIX_ACCEPTANCE_PACKAGE_JOB -notmatch '^\d+$' -or
        $env:NAGUMIX_ACCEPTANCE_ARCHIVE_SHA256 -notmatch '^[0-9a-f]{64}$' -or
        $env:NAGUMIX_ACCEPTANCE_SOURCE_COMMIT -notmatch '^[0-9a-f]{40}$' -or
        $env:NAGUMIX_ACCEPTANCE_SOURCE_TREE -notmatch '^[0-9a-f]{40}$') {
        throw 'Explicit protected Windows CI acceptance and exact candidate identity are required.'
    }
    if ($env:CI_PIPELINE_SOURCE -notin @('push', 'web', 'merge_request_event') -or $env:CI_COMMIT_TAG -or
        $env:CI_COMMIT_BRANCH -in @('main', 'master') -or $env:CI_MERGE_REQUEST_SOURCE_BRANCH_NAME -in @('main', 'master') -or
        ($env:CI_PIPELINE_SOURCE -eq 'merge_request_event' -and
            ($env:CI_MERGE_REQUEST_SOURCE_PROJECT_ID -ne $env:CI_PROJECT_ID -or $env:CI_MERGE_REQUEST_TARGET_PROJECT_ID -ne $env:CI_PROJECT_ID))) {
        throw 'Ineligible acceptance source.'
    }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $admin = ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    $report.host = [ordered]@{ account = $identity.Name; elevated = $admin
        session_id = (Get-Process -Id $PID).SessionId; powershell = $PSVersionTable.PSVersion.ToString()
        architecture = [Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() }
    if ($admin -or -not [Environment]::Is64BitProcess -or $report.host.architecture -ne 'X64') {
        throw 'A non-elevated native x64 runner is required to prove per-user servicing; no host configuration will be attempted.'
    }
    $work = Join-Path $output ("job-{0}" -f $env:CI_JOB_ID)
    if (Test-Path -LiteralPath $work) { throw 'Acceptance work directory already exists.' }
    New-Item -ItemType Directory -Path $work | Out-Null
    $archive = Join-Path $work 'candidate.zip'
    # Header authentication keeps the token out of URLs, reports and process arguments.
    try {
        Invoke-WebRequest -Uri "$env:CI_API_V4_URL/projects/$env:CI_PROJECT_ID/jobs/$env:NAGUMIX_ACCEPTANCE_PACKAGE_JOB/artifacts" `
            -Headers @{ 'JOB-TOKEN' = $env:CI_JOB_TOKEN } -OutFile $archive -TimeoutSec 180
    }
    catch { throw 'Candidate artifact download failed; no host installation occurred.' }
    Assert-Hash $archive $env:NAGUMIX_ACCEPTANCE_ARCHIVE_SHA256
    $unpacked = Join-Path $work 'artifact'
    Expand-Archive -LiteralPath $archive -DestinationPath $unpacked
    $proof = Get-Content -Raw -LiteralPath (Join-Path $unpacked 'dist/ci/CI-PROVENANCE.json') | ConvertFrom-Json
    if ($proof.source_commit -ne $env:NAGUMIX_ACCEPTANCE_SOURCE_COMMIT -or
        $proof.source_tree -ne $env:NAGUMIX_ACCEPTANCE_SOURCE_TREE -or $proof.project_id -ne $env:CI_PROJECT_ID -or
        $proof.job_id -ne $env:NAGUMIX_ACCEPTANCE_PACKAGE_JOB) { throw 'Candidate CI provenance mismatch.' }
    $report.candidate = $proof
    $report.archive_sha256 = $env:NAGUMIX_ACCEPTANCE_ARCHIVE_SHA256
    $candidates = @(Get-ChildItem -LiteralPath (Join-Path $unpacked "dist/ci/job-$($proof.job_id)/candidate") -Directory)
    if ($candidates.Count -ne 1) { throw 'Expected one candidate.' }
    $candidate = $candidates[0].FullName
    foreach ($line in Get-Content -LiteralPath (Join-Path $candidate 'SHA256SUMS.txt')) {
        if ($line -notmatch '^([0-9a-f]{64})  ([^/\\:]+)$') { throw 'Invalid checksum entry.' }
        Assert-Hash (Join-Path $candidate $Matches[2]) $Matches[1]
    }
    $metadata = Get-Content -Raw -LiteralPath (Join-Path $candidate 'INSTALLER-METADATA.json') | ConvertFrom-Json
    if ($metadata.installation_scope -ne 'perUser' -or $metadata.default_no_elevate -ne $true -or
        $metadata.all_users_enabled -ne $false -or $metadata.install_directory -ne '%LOCALAPPDATA%\Programs\NaguMIX') {
        throw 'Candidate does not declare the per-user/no-elevation contract; older machine-scope artifacts cannot be used.'
    }
    $report.installation_scope = $metadata.installation_scope
    $report.no_elevate = $true
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $candidate 'BUNDLE-MANIFEST.json') | ConvertFrom-Json
    $runtimeBefore = Get-RuntimeState
    $report.runtime_before = $runtimeBefore
    $minimum = [version]$metadata.runtime.version
    if ($runtimeBefore.installed -ne 1 -or ([version]$runtimeBefore.version).Major -ne 14 -or
        [version]$runtimeBefore.version -lt $minimum) { throw 'Installed runtime registration is below the candidate minimum.' }
    foreach ($file in $runtimeBefore.files.Values) {
        if ([version]$file.version -lt $minimum) { throw 'Installed runtime DLL is below the candidate minimum.' }
    }
    $installDirectory = Join-Path $env:LOCALAPPDATA 'Programs/NaguMIX'
    $startShortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'NaguMIX.lnk'
    $machinePaths = @((Join-Path $env:ProgramFiles 'NaguMIX'),
        (Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'NaguMIX.lnk'))
    $desktopShortcuts = @((Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'NaguMIX.lnk'),
        (Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'NaguMIX.lnk'))
    foreach ($path in @($installDirectory, $startShortcut) + $desktopShortcuts + $machinePaths) {
        if (Test-Path -LiteralPath $path) { throw "Existing NaguMIX path must be reviewed first: $path" }
    }
    foreach ($root in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall')) {
        foreach ($key in Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue) {
            if ((Get-ItemProperty -LiteralPath $key.PSPath).DisplayName -eq 'NaguMIX') { throw 'Existing NaguMIX servicing registration.' }
        }
    }
    if (Get-Process -Name NaguMIX -ErrorAction SilentlyContinue) { throw 'NaguMIX is already running.' }
    $settingsDirectory = Join-Path $env:LOCALAPPDATA 'NaguMIX'
    $settingsFile = Join-Path $settingsDirectory 'nagumix_settings.ini'
    if (-not (Test-Path -LiteralPath $settingsFile)) {
        $createdSettingsDirectory = -not (Test-Path -LiteralPath $settingsDirectory)
        New-Item -ItemType Directory -Force -Path $settingsDirectory | Out-Null
        Set-Content -LiteralPath $settingsFile -Value "# installer acceptance sentinel $env:CI_JOB_ID" -Encoding UTF8
        $createdSettings = $true
        $sentinelHash = (Get-FileHash -LiteralPath $settingsFile -Algorithm SHA256).Hash
    }
    $settingsBefore = Get-SettingsState
    $setups = @(Get-ChildItem -LiteralPath $candidate -Filter '*-setup.exe' -File)
    if ($setups.Count -ne 1) { throw 'Expected one setup executable.' }
    $setup = $setups[0].FullName
    $installationAttempted = $true
    Invoke-Setup 'install'
    $installLog = Get-Content -Raw -LiteralPath (Join-Path $output 'install.log')
    if ($installLog -notmatch 'Detected package: MicrosoftVCRuntimeX64, state: Present' -or
        $installLog -notmatch 'Planned package: MicrosoftVCRuntimeX64,[^\r\n]*execute: None') {
        throw 'Burn did not confirm the installed-runtime skip.'
    }
    Assert-InstalledPayload
    if ((Get-ItemProperty -LiteralPath 'HKCU:\Software\NaguMIX\Installer').StartShortcut -ne 1) {
        throw 'Per-user shortcut registration absent.'
    }
    foreach ($path in $machinePaths) {
        if (Test-Path -LiteralPath $path) { throw "Machine-scope path created: $path" }
    }
    if (Test-Path -LiteralPath 'HKLM:\Software\NaguMIX\Installer') { throw 'Machine-scope installer registry key created.' }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($startShortcut)
    if ($shortcut.TargetPath -ne (Join-Path $installDirectory 'NaguMIX.exe')) { throw 'Start Menu target mismatch.' }
    $shellApplication = New-Object -ComObject Shell.Application
    $shortcutItem = $shellApplication.Namespace((Split-Path -Parent $startShortcut)).ParseName('NaguMIX.lnk')
    if ($shortcutItem.ExtendedProperty('System.AppUserModel.ID') -ne 'nagumix.canvas') { throw 'Shortcut AppUserModelID mismatch.' }
    foreach ($path in $desktopShortcuts) {
        if (Test-Path -LiteralPath $path) { throw 'Desktop shortcut default was not off.' }
    }
    $report.checks += 'non-elevated per-user install; payload hashes; user Start Menu target/AppID; desktop shortcut default off; runtime skipped'
    # Exercise actual repair: removing one owned resource must be repaired even
    # though profile components use registry key paths rather than file key paths.
    $repairEntry = @($manifest.PSObject.Properties | Where-Object { $_.Name -match '/assets/.*\.png$' } | Select-Object -First 1)
    if ($repairEntry.Count -ne 1) { throw 'No owned image resource available for repair check.' }
    $repairPath = Join-Path $installDirectory $repairEntry[0].Name.Substring(8)
    Assert-Hash $repairPath $repairEntry[0].Value
    Remove-Item -LiteralPath $repairPath
    Invoke-Setup 'repair'
    Assert-InstalledPayload
    # Two BMP pixels (red, green), using the existing diagnostic entry point without GUI claims.
    $image = Join-Path $work 'two pixels.bmp'
    [IO.File]::WriteAllBytes($image, [Convert]::FromBase64String('Qk0+AAAAAAAAADYAAAAoAAAAAgAAAAEAAAABABgAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAD/AP8AAAA='))
    $imageHash = (Get-FileHash -LiteralPath $image -Algorithm SHA256).Hash
    $decoder = Join-Path $output 'decoder.json'
    $process = Start-Process -FilePath (Join-Path $installDirectory 'NaguMIX.exe') `
        -ArgumentList "--package-diagnostics `"$decoder`" `"$image`"" -WorkingDirectory $work -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(60000)) { $process.Kill(); throw 'Packaged decoder timed out.' }
    $process.Refresh()
    if ($process.ExitCode -ne 0) { throw 'Packaged decoder failed.' }
    $decoded = Get-Content -Raw -LiteralPath $decoder | ConvertFrom-Json
    $expectedPixels = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([byte[]](255, 0, 0, 255, 0, 255, 0, 255))).ToLowerInvariant()
    if ($decoded.images.Count -ne 1 -or ($decoded.images[0].size -join ',') -ne '2,1' -or
        $decoded.images[0].rgba_sha256 -ne $expectedPixels -or @($decoded.resources.PSObject.Properties | Where-Object { -not $_.Value }).Count) {
        throw 'Packaged pixel/resource diagnostic mismatch.'
    }
    Assert-InstalledPayload
    $report.checks += 'repair payload hashes; installed decoder pixel/resource check from unrelated directory'
    Invoke-Setup 'uninstall'
    $installationAttempted = $false
    if (Test-Path -LiteralPath $startShortcut) { throw 'Start Menu shortcut retained after uninstall.' }
    if (Test-Path -LiteralPath 'HKCU:\Software\NaguMIX\Installer') {
        throw 'Per-user installer registry retained after uninstall.'
    }
    if (Test-Path -LiteralPath $installDirectory) {
        if (@(Get-ChildItem -LiteralPath $installDirectory -Force).Count) { throw 'Installed files retained after uninstall.' }
    }
    Assert-Hash $image $imageHash
    if ((Get-SettingsState) -ne $settingsBefore) { throw 'User settings changed.' }
    $runtimeAfter = Get-RuntimeState
    $report.runtime_after = $runtimeAfter
    if (($runtimeBefore | ConvertTo-Json -Depth 5 -Compress) -ne ($runtimeAfter | ConvertTo-Json -Depth 5 -Compress)) {
        throw 'Shared runtime registration or DLL bytes changed.'
    }
    $report.checks += 'uninstall files/shortcut removal; settings/image/shared-runtime preservation'
    $report.status = 'passed bounded existing-runtime servicing; visual and clean-host acceptance pending'
    $exitCode = 0
}
catch { $report.error = $_.Exception.Message; Write-Output $report.error }
finally {
    if ($installationAttempted -and -not $installerRunning -and $setup) {
        try { Invoke-Setup 'uninstall' 'failure-cleanup'; $report.failure_cleanup = 'uninstall returned zero' }
        catch { $report.failure_cleanup = $_.Exception.Message }
    }
    if ($installerRunning) { $report.failure_cleanup = 'Installer still running; manual host recovery required before another job.' }
    if ($createdSettings) {
        try {
            Assert-Hash $settingsFile $sentinelHash
            Remove-Item -LiteralPath $settingsFile
            if ($createdSettingsDirectory -and @(Get-ChildItem -LiteralPath $settingsDirectory -Force).Count -eq 0) {
                Remove-Item -LiteralPath $settingsDirectory
            }
        }
        catch { $report.sentinel_cleanup = $_.Exception.Message; $exitCode = 1 }
    }
    $report | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Join-Path $output 'report.json') -Encoding UTF8
}
exit $exitCode
