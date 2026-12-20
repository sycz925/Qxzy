# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec（onedir 产物，启动无需每次解压到临时目录）：
#   resources/python/.venv/bin/python -m PyInstaller --noconfirm --clean \
#     --distpath resources/python-dist --workpath tmp/pyinstaller-build python/backend.spec
#   产物 resources/python-dist/backend/backend(.exe) → electron-builder extraResources → Resources/python-bin/

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

# akshare 使用 importlib.resources 读取包内数据文件（如 akshare.data），静态分析收集不到，需显式收集
akshare_data_files = collect_data_files('akshare')
akshare_submodules = collect_submodules('akshare')

a = Analysis(
    ['backend.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('requirements.txt', '.'),
    ] + akshare_data_files,
    hiddenimports=[
        'pytdx',
        'akshare',
        'baostock',
        'yfinance',
        'pandas',
        'numpy',
        'requests',
        'pydantic',
        'pydantic_settings',
        'python_dateutil',
        'cachetools',
        'pypinyin',
        'tqdm',
        'bs4',
        'PIL.Image',
        'sqlite3',
        'json',
        'threading',
        'datetime',
        'logging',
        # 六步更新编排层子包（PyInstaller 静态分析需显式声明，否则子模块不被收集）
        'orchestrators',
        'orchestrators.base',
        'orchestrators.one_click_orchestrator',
        'orchestrators.daily_recalc_orchestrator',
        'orchestrators.monthly_recalc_orchestrator',
        # factories 工厂子包（sync_pe / precompute_base_data 等）
        'factories',
        'factories.base',
        'factories.index_factory',
        'factories.market_aggregator',
        'factories.sector_factory',
        'factories.stock_factory',
    ] + akshare_submodules,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib',
        'IPython',
        'jupyter',
        'notebook',
        'pytest',
        'sphinx',
        'tkinter',
        'cv2',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# onedir：EXE 不内嵌 binaries/datas（exclude_binaries=True），由 COLLECT 统一输出到 backend/ 目录
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='backend',
)
