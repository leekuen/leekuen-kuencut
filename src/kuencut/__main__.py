import sys

from kuencut import startup_error

# 先設好日誌再載入其他元件：元件壞掉（例：numpy 載入失敗）時才記得下來、跳得出提示框（LK-11）
startup_error.setup_logging()
try:
    from kuencut.app import main
except Exception as exc:
    startup_error.report(exc, startup_error.STAGE_IMPORT)
    sys.exit(1)

sys.exit(main())
