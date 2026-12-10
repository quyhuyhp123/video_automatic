@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Dang tao moi truong Python lan dau...
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
start "" http://localhost:8501
.venv\Scripts\python -m streamlit run app.py
