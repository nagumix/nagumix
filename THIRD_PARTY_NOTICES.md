# Third-party notices

NaguMIX's license does not replace dependency licenses. The offline copies
below were taken from distributions matching the locked Windows Python 3.12
environment on 2026-09-29.

| Component | Version | Bundled notice copy | SHA-256 of inspected installed notice |
| --- | --- | --- | --- |
| Pillow | 12.3.0 | `assets/legal/third-party/Pillow-12.3.0-LICENSE.txt` | `4F7866A74802C6326F81FAFF59A56546B6AEC2B10B91973E0E9308DE95E79857` |
| wxPython | 4.3.1 | `assets/legal/third-party/wxPython-4.3.1-LICENSE.txt` | `0D5CCA7FB8EE32D9313E3B1660A009846CAAEF4FE166E493C7CA4DFD95A0AB5C` |

The Windows packaging definition also collects the build interpreter's Python
license, PyInstaller's `COPYING.txt` (including its bootloader exception), and
the PyInstaller hooks contribution license into the frozen legal-resource tree.
Their exact files and versions come from the locked build environment and must
be inventoried for every candidate.

The default Windows package does not include pillow-heif, libheif, libde265,
x265, or their MinGW runtime closure. Source environments retain lazy support
for a compatible HEIF decoder independently provided by the user; its notices
and legal requirements are not notices for the default NaguMIX payload.

Before publishing a package, inventory the actual platform artifact, retain all
applicable notices, and provide any required corresponding source, build,
installation, and relinking material. The Windows payload verifier rejects
Microsoft runtime DLLs and the optional HEVC/HEIF native closure. See
`docs/LEGAL_AND_RELEASE.md`.
