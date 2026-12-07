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

python -c "import importlib.util as u,sys; sys.exit(any(u.find_spec(m) is None for m in ('webview','numpy','faster_whisper','opencc','jieba')))" >nul 2>nul
if errorlevel 1 (
  echo 正在安裝 kuencut 需要的元件，第一次會比較久……
  python -m pip install --user "pywebview>=5" numpy "faster-whisper>=1.0" opencc jieba
  if errorlevel 1 (
    echo 安裝失敗，請把上面的訊息截圖傳給協助你的人。
    pause
    exit /b 1
  )
)

rem 元件「在」不代表「打得開」（例：numpy 的 DLL 壞掉、相依元件缺了）：實際載入一次轉逐字稿的工具（LK-12）
rem 壞了先讓 pip 照 faster-whisper 的需求補齊缺的元件（已經裝好的不升級），還是壞的再照原版本重裝那一個；最多試 5 輪
set "TRIES=0"
:check_whisper
set "BROKEN="
for /f "delims=" %%p in ('python -m kuencut.whisper_import 2^>nul') do set "BROKEN=%%p"
if not defined BROKEN goto whisper_ok
set /a TRIES+=1
if %TRIES% GTR 5 goto whisper_fail
echo 元件 %BROKEN% 打不開，正在修復（第 %TRIES% 輪）……
if %TRIES%==1 (
  python -m pip install --user "faster-whisper>=1.0" opencc
) else (
  python -m pip install --user --force-reinstall --no-deps "%BROKEN%"
)
goto check_whisper
:whisper_fail
echo 修了 5 輪，元件 %BROKEN% 還是打不開。請把這個視窗截圖傳給協助你的人。
pause
exit /b 1
:whisper_ok

rem 字幕逐字對時用的第二個模型；裝不起來也能用，只是字幕時間比較不準
python -c "import importlib.util,sys; sys.exit(importlib.util.find_spec('sherpa_onnx') is None)" >nul 2>nul
if errorlevel 1 python -m pip install --user sherpa-onnx >nul 2>nul

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo 找不到 ffmpeg：匯入素材和剪輯會用到它。請先安裝 ffmpeg（例如在命令提示字元輸入 winget install ffmpeg），再雙擊一次這個檔案。
  pause
  exit /b 1
)

start "" pythonw -m kuencut
