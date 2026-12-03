@echo off
rem 雙擊這個檔案就會打開 kuencut 視窗。
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"

where python >nul 2>nul
if errorlevel 1 (
  echo 找不到 Python。請先安裝 Python 3.11 以上版本，再雙擊一次這個檔案。
  pause
  exit /b 1
)

python -c "import importlib.util,sys; sys.exit(importlib.util.find_spec('webview') is None)" >nul 2>nul
if errorlevel 1 (
  echo 第一次使用，正在安裝 kuencut 需要的元件……
  python -m pip install --user "pywebview>=5"
  if errorlevel 1 (
    echo 安裝失敗，請把上面的訊息截圖傳給協助你的人。
    pause
    exit /b 1
  )
)

start "" pythonw -m kuencut
