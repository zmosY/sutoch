@echo off
setlocal
cd /d "%~dp0"
chcp 65001 > nul
set "PATH=%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin;%PATH%"
if not exist ".env" (
  echo Скопируйте .env.example в .env и замените пароль.
  goto fail
)
docker info >nul 2>nul
if errorlevel 1 (
  docker desktop start || goto fail
)
docker compose up -d --build --wait web || goto fail
for /f "tokens=2 delims=:" %%P in ('docker compose port web 8000') do (
  echo http://127.0.0.1:%%P/
  if /i not "%~1"=="--no-browser" start "" "http://127.0.0.1:%%P/"
)
exit /b 0
:fail
echo Проверьте Docker Desktop и сообщения выше.
pause
exit /b 1
