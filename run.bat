@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ========================================
echo  A股ETF 板块资金分析系统
echo ========================================
echo.

:: 检查虚拟环境
if exist venv\Scripts\python.exe (
    set PY=venv\Scripts\python.exe
) else (
    set PY=python
)

:: 安装依赖
echo [1/3] 检查依赖...
%PY% -m pip install -r requirements.txt -q

:: 运行测试
echo [2/3] 运行测试...
echo.
%PY% -m unittest discover tests -v
if %ERRORLEVEL% neq 0 (
    echo.
    echo 测试失败，请检查错误信息
    pause
    exit /b %ERRORLEVEL%
)

echo.
echo [3/3] 测试通过，启动主程序...
echo.
%PY% main.py

echo.
pause
