@echo off
chcp 65001 >nul
cd /d "%~dp0"
title AIGC服饰电商 · 多商品演示工作台 (API + 局域网MCP)

set WORKBENCH_HOST=0.0.0.0
if "%WORKBENCH_PORT%"=="" set WORKBENCH_PORT=8765

if not exist "frontend\dist\index.html" (
    echo [1/3] 首次运行：正在编译前端工作台页面...
    pushd frontend
    call npm install
    call npm run build
    popd
)

echo [提示] 如需局域网其它电脑访问本机 8765 端口，请确保 Windows 防火墙允许 TCP %WORKBENCH_PORT% 入站：
echo   管理员命令: netsh advfirewall firewall add rule name="AIGC-Fashion-Workbench-LAN" dir=in action=allow protocol=TCP localport=%WORKBENCH_PORT%
echo.

where uv >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    echo [2/3] 使用 uv 启动本地服务与局域网 MCP Server...
    start "" http://127.0.0.1:%WORKBENCH_PORT%
    uv run --python 3.12 python -m backend.main
    goto :eof
)

if not exist ".venv\Scripts\python.exe" (
    echo [2/3] 正在创建 Python 虚拟环境并安装依赖...
    python -m venv .venv
    call .venv\Scripts\pip install -e .
)

echo [3/3] 启动工作台与局域网 MCP 服务...
start "" http://127.0.0.1:%WORKBENCH_PORT%
.venv\Scripts\python.exe -m backend.main
pause
