@echo off
cd /d "%~dp0"
echo Ensuring ONNX models are downloaded...
.venv\Scripts\python.exe setup_models.py
if errorlevel 1 (
    echo Failed to verify models. Aborting build.
    pause
    exit /b 1
)

echo Building single-folder Windows executable with PyInstaller...
.venv\Scripts\pyinstaller.exe --noconfirm --onedir --windowed --name "UtsavAttendance" main.py

echo Copying models folder into dist\UtsavAttendance\models...
xcopy /E /I /Y models "dist\UtsavAttendance\models"

echo Build complete! Run dist\UtsavAttendance\UtsavAttendance.exe
pause
