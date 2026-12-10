@echo off
rem Запуск сайта двойным щелчком. Нужен Python 3.10+ (https://www.python.org/downloads/, галочка "Add Python to PATH").
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python не найден. Установите Python 3.10 или новее и отметьте "Add Python to PATH".
  pause
  exit /b 1
)

python -c "import fastapi, uvicorn" >nul 2>nul
if errorlevel 1 (
  echo Устанавливаю зависимости, один раз...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Не удалось установить зависимости. Проверьте интернет и повторите.
    pause
    exit /b 1
  )
)

echo.
echo Сайт: http://127.0.0.1:8000   Остановить: закройте это окно или нажмите Ctrl+C.
echo.
start "" "http://127.0.0.1:8000"
python app.py
pause
