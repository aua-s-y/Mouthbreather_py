# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files


mediapipe_datas = collect_data_files("mediapipe")

a = Analysis(
    ["mouthbreather_detector.py"],
    pathex=[],
    binaries=[],
    datas=mediapipe_datas,
    hiddenimports=[
        "winotify",
        "mediapipe.python.solutions.face_mesh",
        "mediapipe.python.solution_base",
        "mediapipe.python._framework_bindings",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "jax",
        "jaxlib",
        "matplotlib",
        "pandas",
        "scipy",
        "pytest",
    ],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MouthbreatherDetector",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
