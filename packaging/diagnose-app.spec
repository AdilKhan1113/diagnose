# PyInstaller recipe for the desktop apps: dist/Diagnose.exe on Windows, dist/Diagnose.app on macOS.
#
#   (cd web && npm ci && npm run build)
#   uv run --extra desktop --with pyinstaller --with pillow pyinstaller --noconfirm packaging/diagnose-app.spec
#
# PyInstaller only builds for the system it runs on, so .github/workflows/desktop.yml builds each one on its
# own machine and then opens it with --self-test.
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "diagnose/__init__.py").read_text(encoding="utf-8")).group(1)
WEB = ROOT / "web/dist"
if not (WEB / "index.html").is_file():
    raise SystemExit("Build the web UI first: cd web && npm ci && npm run build")

a = Analysis(
    [str(ROOT / "packaging/diagnose_app_entry.py")],
    pathex=[str(ROOT)],
    datas=[
        (str(ROOT / "knowledge"), "diagnose/_data/knowledge"),
        (str(ROOT / "config"), "diagnose/_data/config"),
        (str(ROOT / "diagnose/scenarios"), "diagnose/scenarios"),
        (str(WEB), "diagnose/web_dist"),
    ],
    hiddenimports=[m for m in collect_submodules("diagnose") if not m.endswith("__main__")],
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
icon = str(ROOT / "packaging/icon.png")

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Diagnose", console=False, icon=icon)
    app = BUNDLE(
        COLLECT(exe, a.binaries, a.datas, name="Diagnose"),
        name="Diagnose.app",
        icon=icon,
        bundle_identifier="io.github.adilkhan1113.diagnose",
        version=VERSION,
        info_plist={
            "NSHighResolutionCapable": True,
            # The window shows a page served by the app itself on 127.0.0.1.
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            "NSLocalNetworkUsageDescription": "Diagnose pings your router to check that it answers.",
        },
    )
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="Diagnose", console=False, icon=icon)
