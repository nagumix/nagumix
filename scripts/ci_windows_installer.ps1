[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Candidate,
      [Parameter(Mandatory=$true)][string]$PythonExecutable)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if ($env:GITLAB_CI -ne 'true' -or $env:OS -ne 'Windows_NT' -or
    $env:CI_PROJECT_PATH -ne 'nagumix/nagumix' -or $env:CI_COMMIT_REF_PROTECTED -ne 'true' -or
    $env:CI_JOB_ID -notmatch '^\d+$' -or $env:NAGUMIX_WINDOWS_PACKAGE -ne '1' -or
    $env:NAGUMIX_WINDOWS_INSTALLER -ne '1' -or $env:NAGUMIX_WIX_EULA_ACCEPTED -ne '1' -or
    $env:NAGUMIX_VC_ACQUISITION_APPROVED -ne '1' -or $env:CI_COMMIT_TAG -or
    $env:CI_COMMIT_BRANCH -in @('main','master') -or
    $env:CI_MERGE_REQUEST_SOURCE_BRANCH_NAME -in @('main','master') -or
    $env:CI_PIPELINE_SOURCE -notin @('push','web','merge_request_event')) {
    throw 'Installer requires an approved protected development CI context and explicit tool/prerequisite acceptance.'
}
if ($env:CI_PIPELINE_SOURCE -eq 'merge_request_event' -and (
    $env:CI_MERGE_REQUEST_SOURCE_PROJECT_ID -ne $env:CI_PROJECT_ID -or
    $env:CI_MERGE_REQUEST_TARGET_PROJECT_ID -ne $env:CI_PROJECT_ID)) {
    throw 'Installer excludes cross-project merge requests.'
}
& $PythonExecutable -c "import os; from scripts.prepare_release_inputs import require_committed_source; require_committed_source(os.environ['CI_COMMIT_SHA'])"
if ($LASTEXITCODE -ne 0) { throw 'Installer source eligibility failed.' }
$candidatePath = (Resolve-Path -LiteralPath $Candidate).Path
$allowed = Join-Path $root ("dist\ci\job-{0}\candidate\" -f $env:CI_JOB_ID)
if (-not $candidatePath.StartsWith($allowed, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Installer input is not this CI job candidate.'
}
$tools = Join-Path $root (".cache\package-{0}\installer-tools" -f $env:CI_JOB_ID)
if (Test-Path -LiteralPath $tools) { throw 'Installer tools directory already exists.' }
New-Item -ItemType Directory -Path $tools | Out-Null
$runtimeFile = Join-Path $tools 'vc_redist.x64.exe'
$oldPath = $env:PATH
$savedEnvironment = @{}
foreach ($name in @('DOTNET_ROOT','DOTNET_CLI_HOME','DOTNET_MULTILEVEL_LOOKUP','DOTNET_SKIP_FIRST_TIME_EXPERIENCE','DOTNET_CLI_TELEMETRY_OPTOUT','NUGET_PACKAGES')) {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

function Receive-MicrosoftFile([string]$Url, [string]$Destination) {
    # Inspect every redirect before following it; no third-party mirrors.
    Add-Type -AssemblyName System.Net.Http
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    $client = New-Object System.Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromMinutes(5)
    try {
        for ($hop = 0; $hop -lt 8; $hop++) {
            $uri = [Uri]$Url
            if ($uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.Host -notin @(
                'aka.ms','download.visualstudio.microsoft.com','download.microsoft.com','builds.dotnet.microsoft.com')) {
                throw 'Non-Microsoft or non-HTTPS acquisition redirect rejected.'
            }
            $response = $client.GetAsync($uri, [Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            try {
                if ([int]$response.StatusCode -in @(301,302,303,307,308)) {
                    $Url = (New-Object Uri($uri, $response.Headers.Location)).AbsoluteUri
                    continue
                }
                $response.EnsureSuccessStatusCode() | Out-Null
                $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
                $file = [IO.File]::Create($Destination)
                try { $stream.CopyTo($file) } finally { $file.Dispose(); $stream.Dispose() }
                return $uri.AbsoluteUri
            }
            finally { $response.Dispose() }
        }
        throw 'Too many Microsoft acquisition redirects.'
    }
    finally { $client.Dispose(); $handler.Dispose() }
}

try {
    $sdkUrl = 'https://builds.dotnet.microsoft.com/dotnet/Sdk/8.0.425/dotnet-sdk-8.0.425-win-x64.zip'
    $sdkHash = 'f0b6f15bf6f1a0507205c0cb102ab99e1dee875c4682c8ed94665be1d580186a06b21455e83b3a01a0ff7f4cd887b67420f2e2fe09ed985534a4cea488ae1af9'
    $sdkZip = Join-Path $tools 'dotnet-sdk.zip'
    $null = Receive-MicrosoftFile $sdkUrl $sdkZip
    if ((Get-FileHash -LiteralPath $sdkZip -Algorithm SHA512).Hash -ne $sdkHash) { throw '.NET SDK checksum mismatch.' }
    $env:DOTNET_ROOT = Join-Path $tools 'dotnet'
    Expand-Archive -LiteralPath $sdkZip -DestinationPath $env:DOTNET_ROOT
    $env:DOTNET_CLI_HOME = Join-Path $tools 'home'
    $env:DOTNET_MULTILEVEL_LOOKUP = '0'
    $env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE = '1'
    $env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
    $env:NUGET_PACKAGES = Join-Path $tools 'nuget-packages'
    $env:PATH = "$env:DOTNET_ROOT;$oldPath"
    $dotnet = Join-Path $env:DOTNET_ROOT 'dotnet.exe'
    if ((& $dotnet --version) -ne '8.0.425' -or $LASTEXITCODE -ne 0) { throw '.NET SDK pin mismatch.' }
    $nuget = Join-Path $tools 'nuget.config'
    '<configuration><packageSources><clear/><add key="nuget.org" value="https://api.nuget.org/v3/index.json"/></packageSources></configuration>' | Set-Content -LiteralPath $nuget -Encoding UTF8
    & $dotnet tool install wix --version 7.0.0 --tool-path (Join-Path $tools 'wix') --configfile $nuget
    if ($LASTEXITCODE -ne 0) { throw 'Pinned WiX installation failed.' }
    $wix = Join-Path $tools 'wix/wix.exe'
    $wixVersion = & $wix --version
    if ($LASTEXITCODE -ne 0 -or $wixVersion -notmatch '^7\.0\.0(\+|\s|$)') { throw 'WiX pin mismatch.' }
    # Local extension cache stays inside the isolated job tools directory.
    Push-Location -LiteralPath $tools
    try {
        foreach ($extension in @('WixToolset.Util.wixext','WixToolset.BootstrapperApplications.wixext')) {
            & $wix extension add "$extension/7.0.0" -acceptEula wix7
            if ($LASTEXITCODE -ne 0) { throw "Pinned WiX extension failed: $extension" }
        }
    } finally { Pop-Location }

    # Inspection only: never execute, embed, retain or mirror the redist in CI.
    $runtimeUrl = Receive-MicrosoftFile 'https://aka.ms/vc14/vc_redist.x64.exe' $runtimeFile
    $signature = Get-AuthenticodeSignature -LiteralPath $runtimeFile
    $info = (Get-Item -LiteralPath $runtimeFile).VersionInfo
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(^|,\s*)CN=Microsoft Corporation(,|$)' -or
        "$($info.ProductName) $($info.FileDescription)" -notmatch 'Visual C\+\+.*\(x64\)') {
        throw 'Microsoft x64 runtime signature or product identity rejected.'
    }
    $version = '{0}.{1}.{2}.{3}' -f $info.FileMajorPart,$info.FileMinorPart,$info.FileBuildPart,$info.FilePrivatePart
    $runtime = [ordered]@{url=$runtimeUrl; version=$version; size=(Get-Item -LiteralPath $runtimeFile).Length;
        sha512=(Get-FileHash -LiteralPath $runtimeFile -Algorithm SHA512).Hash.ToLowerInvariant();
        sha256=(Get-FileHash -LiteralPath $runtimeFile -Algorithm SHA256).Hash.ToLowerInvariant();
        signature_status='Valid'; publisher='Microsoft Corporation'; signer_thumbprint=$signature.SignerCertificate.Thumbprint}
    $runtimeMetadata = Join-Path $tools 'runtime.json'
    $runtime | ConvertTo-Json | Set-Content -LiteralPath $runtimeMetadata -Encoding UTF8
    $generated = Join-Path $tools 'generated'
    & $PythonExecutable (Join-Path $root 'scripts/windows_installer_inputs.py') $candidatePath --runtime $runtimeMetadata --output $generated
    if ($LASTEXITCODE -ne 0) { throw 'Installer inputs rejected.' }
    Remove-Item -LiteralPath $runtimeFile
    $source = Get-Content -LiteralPath (Join-Path $candidatePath 'SOURCE-MANIFEST.json') -Raw | ConvertFrom-Json
    $msi = Join-Path $candidatePath ("NaguMIX-{0}-windows-x64.msi" -f $source.version)
    $setup = Join-Path $candidatePath ("NaguMIX-{0}-windows-x64-setup.exe" -f $source.version)
    $defines = @('-d',"SourceRoot=$root",'-d',"GeneratedDirectory=$generated",'-d',"AppVersion=$($source.version)",'-d',"MsiPath=$msi")
    Push-Location -LiteralPath $tools
    try {
        & $wix build (Join-Path $root 'packaging/installer/Product.wxs') (Join-Path $generated 'Payload.wxs') @defines -arch x64 -pdbtype none -acceptEula wix7 -o $msi
        if ($LASTEXITCODE -ne 0) { throw 'MSI compilation failed.' }
        $decompiled = Join-Path $tools 'decompiled.wxs'
        & $wix msi decompile $msi -x (Join-Path $tools 'SourceDir') -o $decompiled -acceptEula wix7
        if ($LASTEXITCODE -ne 0) { throw 'MSI extraction verification failed.' }
        & $PythonExecutable (Join-Path $root 'scripts/windows_installer_inputs.py') $candidatePath --decompiled $decompiled
        if ($LASTEXITCODE -ne 0) { throw 'MSI does not contain exact accepted payload.' }
        # Only the pinned versions above exist in this job-local extension cache.
        & $wix build (Join-Path $root 'packaging/installer/Bundle.wxs') @defines -arch x64 -pdbtype none -acceptEula wix7 -ext WixToolset.Util.wixext -ext WixToolset.BootstrapperApplications.wixext -o $setup
        if ($LASTEXITCODE -ne 0) { throw 'Setup compilation failed.' }
        $bundleExtract = Join-Path $tools 'bundle-extracted'
        & $wix burn extract $setup -o $bundleExtract -oba (Join-Path $bundleExtract 'bootstrapper') -acceptEula wix7
        if ($LASTEXITCODE -ne 0) { throw 'Setup extraction verification failed.' }
        $embeddedMsi = @(Get-ChildItem -LiteralPath $bundleExtract -Recurse -File -Filter '*.msi')
        if ($embeddedMsi.Count -ne 1 -or
            (Get-FileHash -LiteralPath $embeddedMsi[0].FullName -Algorithm SHA256).Hash -ne
            (Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash) {
            throw 'Setup MSI differs from the verified installer.'
        }
        & $PythonExecutable (Join-Path $root 'scripts/verify_windows_payload.py') $bundleExtract (Join-Path $tools 'setup-payload-check.json')
        if ($LASTEXITCODE -ne 0 -or @(Get-ChildItem -LiteralPath $bundleExtract -Recurse -File -Filter 'vc_redist*').Count -ne 0) {
            throw 'Setup contains excluded runtime/codec payload.'
        }
    } finally { Pop-Location }
    Copy-Item -LiteralPath (Join-Path $generated 'INSTALLER-METADATA.json') -Destination $candidatePath
    & $PythonExecutable (Join-Path $root 'scripts/finalize_windows_package.py') $candidatePath --require-installer
    if ($LASTEXITCODE -ne 0) { throw 'Final installer/payload/source verification failed.' }
    $privateProof = Join-Path $root 'dist/ci/CI-PROVENANCE.json'
    $proof = Get-Content -LiteralPath $privateProof -Raw | ConvertFrom-Json
    $toolFiles = @()
    foreach ($toolRoot in @((Join-Path $tools 'wix'), (Join-Path $tools '.wix'))) {
        $toolFiles += @(Get-ChildItem -LiteralPath $toolRoot -Recurse -File |
            Where-Object { $_.Extension -in @('.dll','.exe','.nupkg') } |
            ForEach-Object { [ordered]@{path=$_.FullName.Substring($tools.Length + 1).Replace('\','/');
                sha256=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()} })
    }
    $proof | Add-Member -NotePropertyName installer_toolchain -NotePropertyValue ([ordered]@{
        dotnet_sdk='8.0.425'; sdk_sha512=$sdkHash; wix=$wixVersion;
        wix_sha256=(Get-FileHash -LiteralPath $wix -Algorithm SHA256).Hash;
        tool_files=$toolFiles;
        installer_metadata_sha256=(Get-FileHash -LiteralPath (Join-Path $candidatePath 'INSTALLER-METADATA.json') -Algorithm SHA256).Hash})
    $proof | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $privateProof -Encoding UTF8
}
finally {
    if (Test-Path -LiteralPath $runtimeFile) { Remove-Item -LiteralPath $runtimeFile }
    $env:PATH = $oldPath
    foreach ($name in $savedEnvironment.Keys) { [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process') }
}
