$ErrorActionPreference = "Stop"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m PyInstaller --noconfirm --clean --windowed --name "ПТО-АССИСТЕНТ" --collect-all PySide6 main.py
Write-Host "Готово: dist\ПТО-АССИСТЕНТ\ПТО-АССИСТЕНТ.exe"
