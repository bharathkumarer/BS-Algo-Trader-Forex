# -*- mode: python ; coding: utf-8 -*-
"""
BS Algo Trader — PyInstaller spec file
Build with:  pyinstaller BS_Algo.spec --noconfirm
"""

import os

block_cipher = None

a = Analysis(
    ['bs_algo/main.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('bs_algo/web/templates', 'bs_algo/web/templates'),
        ('bs_algo/web/static', 'bs_algo/web/static'),
        ('config/settings.json', 'config'),
        ('config/indices.json', 'config'),
    ],
    hiddenimports=[
        # Uvicorn internals
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.http.h11_impl',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.protocols.websockets.wsproto_impl',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'uvicorn.lifespan.off',
        # Data / indicator libraries
        'pandas_ta',
        'mibian',
        # Async / web
        'engineio.async_drivers.threading',
        'jinja2',
        'aiofiles',
        'multipart',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BS_Algo',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='BS_Algo',
)
