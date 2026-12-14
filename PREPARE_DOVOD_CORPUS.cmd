@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Сначала запустите START_DOVOD.cmd и дождитесь установки.
  pause
  exit /b 2
)
echo Загрузка пилотной библиотеки: максимум 40 сетевых запросов, до 2 актов на дело.
echo Для работы нужен локальный PARSER_API_KEY в .env. Тексты и ключи не публикуются.
choice /C YN /M "Продолжить загрузку"
if errorlevel 2 exit /b 0
".venv\Scripts\python.exe" scripts\build_case_corpus.py --pilot --out data\corpus\pilot.json
if errorlevel 1 (
  echo Загрузка завершилась частично. Отчет: data\corpus\pilot.json
  echo Ранее сохраненные акты остаются в библиотеке.
  pause
  exit /b 2
)
".venv\Scripts\python.exe" scripts\eval_pilot.py --acts data\corpus\pilot.json --out data\eval\pilot-acts.json
if errorlevel 1 (
  echo Оценка не выполнена. Проверьте отчет загрузки data\corpus\pilot.json.
  pause
  exit /b 2
)
echo Отчет оценки: data\eval\pilot-acts.json
pause
exit /b 0
