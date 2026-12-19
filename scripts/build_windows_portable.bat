@echo off
chcp 65001 >nul
cd /d "%~dp0\.."
echo ================================================================
echo   打包 Windows 便携版文件夹 (同源双出：便携目录 + EXE 启动器)
echo ================================================================

if not exist "frontend\dist\index.html" (
    pushd frontend
    call npm install
    call npm run build
    popd
)

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    call .venv\Scripts\pip install -e ".[dev]"
)

.venv\Scripts\pyinstaller --noconfirm --clean ^
    --name "AigcFashionWorkbench" ^
    --add-data "frontend\dist;frontend\dist" ^
    --add-data "backend\pose_db;backend\pose_db" ^
    --add-data "backend\presets;backend\presets" ^
    --collect-submodules mcp ^
    --collect-submodules uvicorn ^
    backend\main.py

echo.
echo [完成] Windows 便携版已输出至: dist\AigcFashionWorkbench\
echo 拷走整个文件夹到 U 盘或任意 Windows 电脑，双击 AigcFashionWorkbench.exe 即可运行！
pause
