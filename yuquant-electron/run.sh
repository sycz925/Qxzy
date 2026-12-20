#!/usr/bin/env bash
# 应用一键脚本集（显示名见 shared/app-brand.json）
# 用法: ./run.sh <命令>
set -e

cd "$(dirname "$0")"

ELECTRON="./node_modules/.bin/electron"
PYTHON_VENV="resources/python/.venv/bin/python"

usage() {
  local app_name
  app_name="$(node -p "require('./shared/app-brand.json').name" 2>/dev/null || printf '应用')"
  cat <<EOF
${app_name} 一键脚本

用法: ./run.sh <命令>

命令:
  dev        开发模式（启动 Vite 热更新 + Electron）
  build      完整构建（类型检查 + 前端打包 + 主进程编译）
  run        构建后运行 Electron（直接加载 dist，无需 Vite）
  test       全部测试（IPC 契约 + IPC 安全策略 + 后端 + PyTdX/日历/Schema + 设置页 + ETF列表语义 + ETF筛选真实库 + ETF预警真实库 + 任务中心 + 行情数据RPC真实库对拍 + 列表页后端 + 首页日历复盘后端 + 股票预警引擎 + 市场监控/分析后端 + 自选股关注列表 + 强势股票 + 数据恢复状态检测 + 一键更新同步链路回归 + 批量预取加速 + 策略回测 + 产业地图 + 六步更新管线 + 乐咕乐股 Token/PE + Python桥接 + ETF 因子数据级对拍 + 数据维护对拍 + 渲染纯逻辑，共 973 项）
  package    一键打包成桌面安装包（macOS dmg / Windows nsis / Linux AppImage；自动复用已下载的 Electron 缓存）
  clean      清理构建产物
  doctor     环境自检（Node/Electron/Python/依赖完整性）
  gui-smoke  GUI 冒烟测试（仅本地有 GUI 时执行，沙箱会 SIGTRAP）
  migrate    从 YuQuant(MongoDB) 迁移 ETF 历史数据到本地 SQLite（不含今天）
  help       显示本帮助

示例:
  ./run.sh test       # 先跑测试确认功能正确
  ./run.sh run        # 启动桌面应用
  ./run.sh package    # 打包安装包
EOF
}

cmd_doctor() {
  echo "=== 环境自检 ==="
  echo -n "Node:     "; node -v
  echo -n "npm:      "; npm -v
  echo -n "Python:   "; python3 --version
  if [ -x "$PYTHON_VENV" ]; then
    echo -n "venv:     "; "$PYTHON_VENV" --version
  else
    echo "venv:     ❌ 缺失（运行 npm run setup:python 创建）"
  fi
  if [ -f node_modules/electron/path.txt ]; then
    echo "Electron: ✅ $(cat node_modules/electron/path.txt)"
    # ad-hoc 签名检查（macOS 未签名会 SIGTRAP）
    if [ "$(uname)" = "Darwin" ]; then
      codesign --verify node_modules/electron/dist/Electron.app >/dev/null 2>&1 || \
        echo "⚠️  Electron.app 未签名：如启动报 SIGTRAP，执行 codesign --force --deep --sign - node_modules/electron/dist/Electron.app"
    fi
  else
    echo "Electron: ❌ 未安装（npm install 时忘了下载二进制，见 README）"
  fi
  echo -n "依赖:     "; [ -d node_modules ] && echo "✅ node_modules 存在" || echo "❌ 缺失（npm install）"
}

cmd_build() {
  echo "=== 完整构建 ==="
  npm run build
  echo "✅ 构建完成: dist/ + dist-electron/"
}

cmd_test() {
  echo "=== 自动化测试（沙箱内可全部运行）==="
  echo
  echo "--- IPC 契约一致性 ---"
  python3 tests/test_ipc_contract.py || return 1
  echo
  echo "--- IPC 安全策略（Python 方法/事件频道/外链协议/资源路径/对话框选项白名单）---"
  node tests/test_ipc_policy.cjs || return 1
  echo
  echo "--- Python 镜像逐字节校验 ---"
  bash scripts/check-python-mirror.sh || return 1
  echo
  echo "--- 前端导入边界与绕过检查 ---"
  node scripts/check-frontend-boundaries.mjs || return 1
  echo
  echo "--- 后端集成（JSON-RPC + SQLite + ETF）---"
  python3 tests/test_backend.py || return 1
  echo
  echo "--- pytdx 数据源契约（签名/前复权/服务器回退）---"
  "$PYTHON_VENV" tests/test_pytdx_source.py || return 1
  "$PYTHON_VENV" tests/test_holidays.py || return 1
  "$PYTHON_VENV" tests/test_schema_fidelity.py || return 1
  echo
  echo "--- 设置页后端（语录/配置/实体/通达信）---"
  "$PYTHON_VENV" tests/test_settings.py || return 1
  echo
  echo "--- ETF 列表语义（上游 get_etf_list 对拍）---"
  "$PYTHON_VENV" tests/test_etf_list.py || return 1
  echo
  echo "--- ETF 列表筛选真实库端到端（应用库存在时）---"
  "$PYTHON_VENV" tests/test_etf_list_livedb.py || return 1
  echo
  echo "--- ETF 预警记录真实库端到端（应用库存在时）---"
  "$PYTHON_VENV" tests/test_etf_alert.py || return 1
  echo
  echo "--- 全局任务中心（task_manager 语义 + 状态流转）---"
  "$PYTHON_VENV" tests/test_task_center.py || return 1
  echo
  echo "--- 行情数据 RPC 后端真实库对拍（stock/index/sector/RPS/snapshot/宽基，应用库只读）---"
  "$PYTHON_VENV" tests/test_market_data.py || return 1
  echo
  echo "--- 列表页后端（股票/板块/强势板块/板块成分股/板块详情，固定夹具库）---"
  "$PYTHON_VENV" tests/test_list_pages.py || return 1
  echo
  echo "--- 首页日历复盘后端（交易日/周月缓存/周状态/AI分析/快照清理/任务/规则纯函数，固定夹具库）---"
  "$PYTHON_VENV" tests/test_calendar_data.py || return 1
  echo
  echo "--- 股票预警引擎（扫描/分类/复核/回补幂等，固定夹具库）---"
  "$PYTHON_VENV" tests/test_stock_alert.py || return 1
  echo
  echo "--- 市场监控/分析后端（纯函数/适配/RPC 参数透传，固定夹具库）---"
  "$PYTHON_VENV" tests/test_market_review.py || return 1
  echo
  echo "--- 乐咕乐股 Token / 指数 PE_TTM 新方案（优先级/脱敏/校验/口径/upsert 不清空，mock 不联网）---"
  "$PYTHON_VENV" tests/test_legulegu_token.py || return 1
  echo
  echo "--- 自选股关注列表（解析/搜索/RPS红/状态/排序/标记/预警分类，固定夹具库）---"
  "$PYTHON_VENV" tests/test_watchlist.py || return 1
  echo
  echo "--- 强势股票（快照/回退/幂等/清理，固定夹具库）---"
  "$PYTHON_VENV" tests/test_strong_stock.py || return 1
  echo
  echo "--- 数据恢复状态检测（缺失交易日/锁定/覆盖度，固定夹具库）---"
  "$PYTHON_VENV" tests/test_data_recovery.py || return 1
  echo
  echo "--- 一键更新同步链路回归（market归一化/pytdx初始化/MA落库/预计算水位/$unset幂等，固定夹具库）---"
  "$PYTHON_VENV" tests/test_one_click_sync.py || return 1
  echo
  echo "--- 批量预取加速（方案A：等价性/回退/隔离，固定 mock 数据源）---"
  "$PYTHON_VENV" tests/test_batch_prefetch.py || return 1
  echo
  echo "--- 策略回测（链式顺延/漏斗/回撤/轮动/重命名，纯函数）---"
  "$PYTHON_VENV" tests/test_strategy_service.py || return 1
  echo
  echo "--- 产业地图（导入/归一化/代码匹配/RPS回填/交集/两线红，固定夹具库）---"
  "$PYTHON_VENV" tests/test_industry_map.py || return 1
  echo
  echo "--- 六步更新管线（步骤定义/计算/强势预警/多日顺序/耗时统计/漂移检查，固定夹具库）---"
  "$PYTHON_VENV" tests/test_update_pipeline.py || return 1
  echo
  echo "--- ETF 因子数据级对拍（上游代码口径，需 YuQuant venv）---"
  YUQ_VENV="/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python"
  if [ -x "$YUQ_VENV" ]; then
    "$YUQ_VENV" tests/test_etf_factor_parity.py || return 1
    echo
    echo "--- 数据维护模块对拍（诊断纯逻辑，需 YuQuant venv）---"
    "$YUQ_VENV" tests/test_data_maintenance.py || return 1
  else
    echo "⚠️  上游 venv 不存在，跳过 ETF 因子 / 数据维护对拍（可单独用 YuQuant venv 运行）"
  fi
  echo
  echo
  echo "--- Electron ↔ Python 子进程桥接（ready/自愈/settings RPC）---"
  node tests/test_python_bridge.cjs || return 1
  echo
  echo "--- 渲染层纯逻辑（SQL/CSV/显示）---"
  node tests/test_etf_logic.cjs
}

cmd_run() {
  if [ ! -f dist/index.html ] || [ ! -f dist-electron/main.cjs ]; then
    echo "构建产物缺失，先执行 build..."
    cmd_build
  fi
  node scripts/patch-dev-electron-name.cjs 2>/dev/null || true
  echo "=== 启动 Electron ==="
  "$ELECTRON" .
}

cmd_dev() {
  echo "=== 开发模式（Vite 热更新）==="
  node scripts/patch-dev-electron-name.cjs 2>/dev/null || true
  npm run build:electron
  # 后台启动 Vite
  npm run dev &
  VITE_PID=$!
  sleep 3
  VITE_DEV_SERVER=1 "$ELECTRON" .
  kill $VITE_PID 2>/dev/null || true
}

cmd_package() {
  echo "=== 一键打包 ==="
  # 预热 electron-builder 的 Electron 下载缓存：
  # electron-builder 用 Go 下载器把 100MB 拆成 8 个并发 Range 请求，国内网络常被限流/重置而卡在 retrying。
  # 若用户已手动下载过对应版本的 zip（~/Downloads），直接放进缓存即可跳过下载。
  local ELECTRON_VER ELECTRON_ARCH ELECTRON_ZIP
  ELECTRON_VER="$(node -p "require('electron/package.json').version" 2>/dev/null || true)"
  if [ -n "$ELECTRON_VER" ]; then
    ELECTRON_ARCH="$(node -p "process.arch === 'arm64' ? 'arm64' : 'x64'")"
    ELECTRON_ZIP="electron-v${ELECTRON_VER}-darwin-${ELECTRON_ARCH}.zip"
    local CACHE_DIR="${HOME}/Library/Caches/electron"
    if [ ! -f "${CACHE_DIR}/${ELECTRON_ZIP}" ]; then
      for candidate in "${HOME}/Downloads/${ELECTRON_ZIP}" "${HOME}/下载/${ELECTRON_ZIP}"; do
        if [ -f "$candidate" ]; then
          mkdir -p "$CACHE_DIR"
          cp "$candidate" "${CACHE_DIR}/${ELECTRON_ZIP}"
          echo "--- 已预热 Electron 下载缓存: ${candidate} -> ${CACHE_DIR}/${ELECTRON_ZIP} ---"
          break
        fi
      done
    fi
    if [ ! -f "${CACHE_DIR}/${ELECTRON_ZIP}" ]; then
      echo "⚠️ 未找到 ${ELECTRON_ZIP} 缓存，electron-builder 将自行下载；若卡在 retrying，请手动下载该文件到 ${CACHE_DIR}/ 后重试。"
    fi
  fi
  echo "--- 1/2 构建 Python 后端（PyInstaller onedir）---"
  local PYI_PY="$PYTHON_VENV"
  if [ ! -x "$PYI_PY" ]; then
    echo "❌ 未找到 Python venv: $PYI_PY"
    return 1
  fi
  if ! "$PYI_PY" -m PyInstaller --version >/dev/null 2>&1; then
    echo "❌ PyInstaller 未安装：请执行 $PYI_PY -m pip install -r python/requirements.lock"
    return 1
  fi
  rm -rf resources/python-dist/backend
  "$PYI_PY" -m PyInstaller --noconfirm --clean \
    --distpath resources/python-dist \
    --workpath tmp/pyinstaller-build \
    python/backend.spec || return 1
  if [ ! -x "resources/python-dist/backend/backend" ] && [ ! -f "resources/python-dist/backend/backend.exe" ]; then
    echo "❌ PyInstaller 产物缺失: resources/python-dist/backend/backend"
    return 1
  fi
  echo "--- 2/2 构建 Electron 安装包 ---"
  npm run electron:build
  echo "✅ 安装包输出目录: dist-electron/"
}

cmd_clean() {
  echo "=== 清理构建产物 ==="
  rm -rf dist dist-electron python/build python/dist resources/python-dist tmp/pyinstaller-build
  echo "✅ 已清理"
}

cmd_gui_smoke() {
  echo "=== GUI 冒烟测试（仅本地有 GUI 环境执行）==="
  node tests/gui-smoke.cjs
}

cmd_migrate() {
  echo "=== 从 YuQuant (MongoDB) 迁移全量数据到本地 SQLite ==="
  echo "不迁移今天的数据，留给你测试实时同步。"
  echo
  # 优先用 YuQuant 自己的 venv（含 pymongo），避免污染桌面端 venv
  YUQ_VENV="/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python"
  if [ -x "$YUQ_VENV" ]; then
    PY="$YUQ_VENV"
  else
    PY="$PYTHON_VENV"
  fi
  # 默认目标必须与 electron/main.ts 的 getDbPath() 对齐：
  #   dev 模式 app.getPath('userData') = ~/Library/Application Support/yuquant-electron
  #   （package.json name = yuquant-electron；打包后 productName 显示为“启行智研”，数据目录沿用旧名 "YuQuant"）
  DEST="${2:-$HOME/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db}"
  mkdir -p "$(dirname "$DEST")"
  if [ ! -f "$DEST" ]; then
    echo "目标库不存在，创建空库；迁移脚本会调用 init_db() 建全 30 张表..."
    : > "$DEST"
  fi
  "$PY" tests/migrate_from_yuquant.py --db "$DEST"
}

case "${1:-help}" in
  dev)      cmd_dev ;;
  build)    cmd_build ;;
  run)      cmd_run ;;
  test)     cmd_test ;;
  package)  cmd_package ;;
  clean)    cmd_clean ;;
  doctor)   cmd_doctor ;;
  gui-smoke) cmd_gui_smoke ;;
  migrate)  cmd_migrate ;;
  help|*)   usage ;;
esac
