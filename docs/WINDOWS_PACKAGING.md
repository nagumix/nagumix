# Windows executable and installer builds

The maintained package is an unsigned Windows x64 one-folder application. It is
tested on Windows 11 with CPython 3.12 as the build interpreter. The output
directory is a unit: copy or extract the complete `NaguMIX` folder and start
`NaguMIX.exe`; do not copy the executable by itself.

## Locked diagnostic build

Install uv 0.13.15 and the current Microsoft Visual C++ v14 Redistributable (x64),
then run from the repository root in PowerShell:

```powershell
.\scripts\build_windows.ps1
```

Local builds are diagnostic evidence only. Distributable binaries must come
from the native CI packaging job described below.

The script uses the project lock and the `packaging` dependency group in a
separate ignored `.venv-packaging` environment. It reads the canonical version
from `pyproject.toml`, writes source/input-hash records into the package, and
creates a complete-folder zip and a deterministic staged-source archive. Each
candidate is isolated under `dist\candidates\VERSION-TREE` so an older local
candidate is not overwritten. The pinned recipe is repeatable; byte-identical
PyInstaller output is not claimed.

The source archive and `SOURCE-MANIFEST.json` represent the exact staged Git
tree, including staged changes that do not yet have a commit. The build stops if
tracked working-tree changes are not staged. The manifest records the intended
immutable version tag URL but marks it unverified until that tag actually exists.
An uncommitted local candidate is therefore review evidence, not a final public
source mapping.

## CI packaging

`windows-package` reuses the same build script with `-CI`. It uses a fresh Git
checkout, uv 0.13.15, the exact managed Windows x64 CPython patch in
[`.python-version`](../.python-version) and the locked packaging dependencies.
The job checks the base interpreter and the synchronized environment before
packaging. Its tools, Python, environment and outputs are isolated per job ID;
an existing attempt directory causes failure. It shares serialization with the
Windows GUI job but does not require that optional test job to run.

The job is absent unless `NAGUMIX_WINDOWS_PACKAGE=1` is supplied to an eligible
push, manually created branch pipeline, or same-project merge request pipeline
on a protected development ref. Main/master, tags, schedules and forks are excluded. The selected runner
must be a trusted native Windows x64 shell runner with Git, PowerShell 5.1 or
newer, network access to the pinned tools/wheels and the installed VC runtime.
Runner access and protected-ref eligibility must be verified before use.

When included, packaging is manual with `allow_failure: false`: the explicitly
requested pipeline waits for it and fails if packaging fails. Ordinary pipelines
without the opt-in variable are unaffected. There is no publication action.

Before packaging, HEAD must equal the CI commit and its tree must equal the
index and tracked worktree, with no unexpected untracked source. The source zip
contains the committed tracked tree. Final verification compares every source
archive entry with its manifest and every binary zip entry with the complete
folder. Successful jobs retain both zips, optional MSI/setup, manifests and build,
payload and installer metadata, SHA256SUMS.txt and diagnostic log for 30 days.
The unpacked application folder is verified during the build and omitted from
the upload to avoid duplicating the portable zip; extract that zip to obtain it.
Failed jobs have no candidate artifact; their job trace remains the failure diagnostic.
No environment, cache or checkout is retained as an artifact.

Distributable metadata records the source tree, input hashes and tool versions;
job identity is retained separately in CI-PROVENANCE.json for maintainer review.
Build success leaves acceptance pending and the intended public tag mapping
unverified. Verify downloaded hashes before package acceptance, and preserve
approved artifact bytes before the CI retention deadline.

## Optional native Windows installer

The same job can also produce an unsigned MSI and Burn setup executable using
WiX Toolset 7.0.0, `WixToolset.Util.wixext` 7.0.0 and
`WixToolset.BootstrapperApplications.wixext` 7.0.0. The job downloads the pinned
.NET SDK 8.0.425 Windows x64 zip, verifies its upstream SHA-512, and installs the
versioned WiX tools into its isolated tools directory. Standard Burn UI is native
code; users do not need .NET for setup. There is no local installer build entry
point. Tool versions and hashes are retained in CI provenance.

In addition to `NAGUMIX_WINDOWS_PACKAGE=1`, this route requires
`NAGUMIX_WINDOWS_INSTALLER=1`, `NAGUMIX_WIX_EULA_ACCEPTED=1` and
`NAGUMIX_VC_ACQUISITION_APPROVED=1`. WiX use requires review of its
[EULA and maintenance-fee terms](https://docs.firegiant.com/wix/osmf/); setting
the acceptance flag is an explicit acceptance, not a default. The acquisition
flag enables CI inspection of Microsoft's runtime package, never its execution.
The existing protected-ref, project and manual-job restrictions still apply.

CI resolves `https://aka.ms/vc14/vc_redist.x64.exe` through an HTTPS Microsoft
host allowlist. It checks valid Authenticode signing by Microsoft Corporation,
x64 Visual C++ product identity, exact version, size, SHA-256 and SHA-512. The
download is removed before installer compilation and on failure; it is never
embedded, mirrored, executed or retained as an artifact. Setup uses the resolved
Microsoft URL with the recorded size and SHA-512 so a changed download fails
verification. Rebuilding a candidate is required to select different bytes.

The exact inspected runtime becomes a conservative minimum, at least the MSVC
14.51 family observed in the locked native inputs. CI checks the actual emitted
PE linker families against that baseline and records them. This is not a claim
to have found the earliest compatible runtime. The exact four-part minimum and
runtime identity are recorded in `INSTALLER-METADATA.json`; they are established
by the approved CI acquisition, not guessed from this document.

Burn reads the 64-bit HKLM `SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64`
registration and compares numeric Installed/Major/Minor/Bld/Rbld values. Missing,
outdated or x86-only runtime registrations require the prerequisite step; the
same or newer v14 x64 runtime skips it. Setup defaults to `NoElevate=1`: it never
requests administrator permission and stops before application installation if
the prerequisite is missing. Ask an administrator to install the signed runtime
separately, then retry. A standard Windows account can install NaguMIX once the
required shared runtime is present; this package does not provide a runtime-free
installation route.

To explicitly permit the prerequisite step, start interactive setup with
`NoElevate=0`. This permits the Microsoft download and its full interactive
installer with `/install /norestart`; it does not change NaguMIX's per-user scope.
The conventional welcome/help text explains the policy; its override is a CLI
option, not an additional GUI checkbox. Cancellation, denied
elevation and unexpected exit codes stop setup. Codes 3010 and 1641 retain
restart-required semantics; setup does not launch NaguMIX automatically. Offline
users can install the signed x64 runtime obtained directly from Microsoft on a
connected device and rerun setup. Silent/passive setup with a missing runtime
fails with that instruction instead of installing a privileged dependency
silently. A damaged registered runtime can fail the subsequent MSI checks and
requires Microsoft runtime repair before retrying.

The MSI uses native Windows Installer servicing, upgrades and uninstall. It
requires the x64 registration plus numeric minimum-version checks of System32
`msvcp140.dll`, `vcruntime140.dll` and `vcruntime140_1.dll` before installation.
It installs under `%LOCALAPPDATA%\Programs\NaguMIX` for the current user, adds a
personal Start Menu shortcut using the existing icon and `nagumix.canvas`
AppUserModelID, and leaves
the desktop shortcut off. `DesktopShortcut=1` on setup, or `DESKTOPSHORTCUT=1` on
the MSI, opts into that shortcut. The conventional Burn theme uses the existing
NaguMIX logo and explanatory English text. No file associations, autostart,
updater, telemetry or PATH changes are added. Uninstall removes owned application
files and shortcuts while retaining user settings/data and the shared runtime.
Files use stable component identities and HKCU registry key paths; uninstall
removes only empty binary directories, keeping settings in the separate
`%LOCALAPPDATA%\NaguMIX` directory. Repair, upgrade and uninstall retain the
per-user scope. All-users installation is currently disabled, including direct
MSI `ALLUSERS` overrides. A previous all-users installation must be removed
explicitly before installing this version; setup does not migrate or uninstall it.
Separate per-user upgrade identities prevent automatic cross-scope servicing.

For unattended installation with an existing runtime:

```powershell
.\NaguMIX-0.5.0-windows-x64-setup.exe /install /quiet /norestart NoElevate=1 /log setup.log
```

Use `/repair` or `/uninstall` with the same policy for maintenance. Interactive
`NoElevate=0` is an explicit permission choice for the shared prerequisite only.
Do not run setup as another administrator to install into a different account's
profile. A future all-users option requires its own scope and servicing validation.

Installer source is generated from every file in the accepted CI bundle
manifest. CI decompiles/extracts the MSI, checks its per-user scope and HKCU
writes, and compares the exact file set and hashes. It extracts the setup and
compares its embedded MSI with the verified MSI,
and reruns the exclusion checks. The original portable folder/zip is unchanged.
The MSI, setup, installer metadata and final hashes join the same candidate
artifact; source tree/archive mapping is shared across all formats.

### Future WinGet distribution

The native MSI route is intended for WinGet's `wix` installer type and user
scope. A future manifest must use the actual CI MSI ProductCode, published URL,
SHA-256 and a dependency on `Microsoft.VCRedist.2015+.x64` with `MinimumVersion`
set to the recorded runtime baseline. WinGet can arrange that prerequisite
through its own dependency and agreement flow before invoking the MSI silently.
Its Microsoft download remains separate from NaguMIX's payload. Neither a WinGet
manifest nor WinGet installation has been validated or published yet. Dependency
resolution, package agreements and exact MSI identity must be tested with the
real CI artifact before submission.

## Runtime data and prerequisites

Frozen builds store settings and diagnostics under
`%LOCALAPPDATA%\NaguMIX` as `nagumix_settings.ini` and `nagumix.log`. Source
runs retain the historical current-directory INI behavior. The application
does not write settings into its bundle or change the process working directory.

The portable build is unsigned and does not add shortcuts, file associations,
an update service, or system-wide files. The optional installer adds only its
owned files, servicing registration and shortcuts described above. Windows may
show an unrecognized-app warning. The package requires the current Microsoft
Visual C++ v14 Redistributable (x64) to be installed. It does not bundle
`MSVCP140.dll`, `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll`, UCRT, or API-set
forwarders. The optional installer detects this prerequisite and, only with
explicit `NoElevate=0` in interactive setup, retrieves it directly from Microsoft
with user consent; NaguMIX does not redistribute it.

The default Windows package also omits pillow-heif and its libheif/libde265/x265
and MinGW closure. HEIC/HEIF remains a lazily detected source-environment
capability when the user has independently supplied a compatible decoder.
`PAYLOAD-PROVENANCE.json` verifies that the excluded Microsoft and HEVC native
files are absent from the final folder. No FFmpeg or HEIC download/integration
is added by setup. Installing Microsoft Store HEIF/HEVC extensions does not by
itself enable this application's Pillow decoder path.

## Verification boundary

### Existing-runtime installer servicing in CI

The optional manual `windows-installer-acceptance` job tests an existing CI
artifact without rebuilding it. It requires PowerShell 7.4 or newer, a
non-elevated native Windows x64 runner, no existing NaguMIX installation or process,
and the candidate's minimum x64 runtime registration and DLL versions. It does
not elevate itself, install/remove the shared runtime or reboot the host.

Supply these pipeline variables for an explicitly selected artifact:

| Variable | Value |
| --- | --- |
| `NAGUMIX_WINDOWS_ACCEPTANCE` | `1` to expose the manual job |
| `NAGUMIX_WINDOWS_ACCEPTANCE_APPROVED` | `1` to permit install/repair/uninstall on the runner |
| `NAGUMIX_ACCEPTANCE_PACKAGE_JOB` | Exact successful packaging job ID in this project |
| `NAGUMIX_ACCEPTANCE_ARCHIVE_SHA256` | Independently verified SHA-256 of that job's complete artifact zip |
| `NAGUMIX_ACCEPTANCE_SOURCE_COMMIT` | Candidate's full source commit |
| `NAGUMIX_ACCEPTANCE_SOURCE_TREE` | Candidate's full source tree |

Keep the packaging opt-in unset for acceptance alone. The job downloads the exact
job archive using its ephemeral job token, verifies the archive, provenance and
package checksums, and requires metadata declaring fixed per-user scope and the
default no-elevation policy. Older machine-scope artifacts are rejected. It then
invokes setup with `/install`, `/repair` and `/uninstall`, each with
`/quiet /norestart NoElevate=1` and a retained log. It verifies Burn's installed-runtime
skip, installed payload hashes, personal Start Menu target/AppUserModelID, HKCU
registration, absence of machine-scope paths/registry and default-off
desktop shortcut. The installed executable's existing diagnostic mode decodes a
two-pixel BMP from an unrelated directory and checks pixels and required resources.
Before repair it removes one hash-verified installed PNG resource; the ordinary
repair must restore the complete accepted payload. No user image is removed.

Settings files and runtime registration/DLL hashes must survive servicing,
along with the test image. If no settings file exists, the job temporarily creates
an identified sentinel at the actual settings path; it removes only its unchanged
sentinel afterward. Existing settings are never overwritten. Ordinary servicing
registration/cache side effects belong to the installer; the runner is not a
disposable clean-host substitute. Failed checks attempt ordinary uninstall;
an installer timeout leaves recovery instructions in the report instead of
starting a second installer concurrently. Reboot-required exit codes fail the job.

Only `report.json`, installer logs and decoder evidence are uploaded, including
on failure, with 30-day retention. No new packages or compiler tools are produced.
This check does not observe GUI painting, branding, taskbar/fullscreen, missing-runtime
consent or cancellation, or prove Python absence. Those acceptance gates require
separate observation on a suitable host.

### Remaining acceptance

Every candidate needs inspection of PyInstaller warnings and the actual payload,
plus a proportionate packaged smoke from an unrelated directory and a copied
path containing spaces. Release preparation should cover required resources and
notices, representative PNG/GIF/AVIF decoding, explicit HEIC/HEIF-unavailable
behavior, startup and normal close,
and the interactive behaviors named by that candidate's acceptance plan. Inspect
one small export when export is in scope and confirm there are no writes to the
bundle or source; broader format, DPI and platform matrices require a concrete
release reason.

A build on a development machine is not a clean-machine or missing-runtime test.
It does not establish Windows ARM64, macOS, Linux, installer, signing, hosted CI,
release, codec-patent, or redistribution clearance. The generated source archive
and manifest are candidate evidence; a future distributed binary must keep
matching application source durably available.

Installer source checks do not prove WiX compilation or native setup behavior.
Hosted generation and a controlled clean Windows test remain required: missing
runtime consent/acquisition, installed/newer-runtime skip, startup/taskbar/exit,
and normal uninstall preserving settings and the shared runtime. Reboot/offline
behavior and WinGet compatibility remain unverified until exercised with exact
checksum-verified CI bytes. The intended public source tag remains unverified.
