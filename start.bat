@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

rem Окружение уже создано — проверяем, что оно рабочее, и запускаем.
rem Папка .venv, скопированная с другого компьютера, не работает: она привязана
rem к Python по старому пути. Такое окружение удаляем и создаём заново.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys" >nul 2>&1
    if not errorlevel 1 goto run
    echo Окружение .venv создано для другого Python — пересоздаю...
    rmdir /s /q ".venv"
)

rem ---------- поиск Python ----------
set "PY="

rem 1. Путь, сохранённый при прошлом запуске (файл python_path.txt).
if exist "python_path.txt" (
    set /p PY=<"python_path.txt"
)
if defined PY (
    if exist "%PY%" goto found
    set "PY="
)

rem 2. Лаунчер py, который ставится вместе с Python с python.org.
py -3 --version >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)"') do set "PY=%%P"
)
if defined PY goto found

rem 3. python из PATH (заглушка Microsoft Store не подойдёт — проверяем, что он настоящий).
python -c "import sys" >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)"') do set "PY=%%P"
)
if defined PY goto found

rem 4. Стандартные папки установки.
for /d %%D in ("%LocalAppData%\Programs\Python\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if defined PY goto found
for /d %%D in ("%ProgramFiles%\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if defined PY goto found
for /d %%D in ("C:\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if defined PY goto found

rem 5. Не нашли — спрашиваем путь.
echo Python не найден автоматически.
echo Укажите полный путь к python.exe, например:
echo   C:\Users\%USERNAME%\AppData\Local\Programs\Python\Python312\python.exe
echo (можно перетащить файл python.exe мышкой в это окно и нажать Enter)
:ask
set "PY="
set /p PY=Путь:
set "PY=%PY:"=%"
if not exist "%PY%" (
    echo Файл не найден: %PY%
    goto ask
)

:found
"%PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo Нужен Python 3.10 или новее. Найден:
    "%PY%" --version
    pause
    exit /b 1
)
> "python_path.txt" echo %PY%
echo Использую Python: %PY%

echo Создаю виртуальное окружение...
"%PY%" -m venv .venv
if errorlevel 1 (
    echo Не удалось создать окружение .venv
    pause
    exit /b 1
)
echo Устанавливаю зависимости...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Не удалось установить зависимости. Проверьте подключение к интернету.
    rmdir /s /q .venv
    pause
    exit /b 1
)

:run
rem Доустанавливаем зависимости, если в requirements.txt появились новые (быстро, если всё уже есть).
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
".venv\Scripts\python.exe" run.py %*
pause
