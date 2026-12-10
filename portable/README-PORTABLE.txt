AIO Hub - portable edition
==========================
Everything lives in this folder: the AI runtime, the models, your chat history, memory, skills and settings.
Nothing is installed on the PC you plug into.

START
  Windows 10/11 : double-click AIO-Start.bat   (stop: AIO-Stop.bat)
  Linux         : ./aio-start.sh                (stop: ./aio-stop.sh)
  macOS         : double-click AIO-Start.command
Your browser opens http://127.0.0.1:8090/ . First answer after start is slow while the model loads.

FOLDERS
  app\        the program (safe to replace when you update)
  runtime\    Python (Windows), Ollama (llama.cpp), Node.js + OpenClaw
  models\     model files (~5 GB per 8B model)
  data\       config, API keys (data\config\api.env), history, memory, skills, workspace, logs

API MODELS (optional)
  Edit data\config\api.env: set AIO_API_BASE_URL, AIO_API_KEY, AIO_API_MODEL (any OpenAI-compatible host).
  Mode "hybrid" (default) = local first, API when local fails or for long reasoning jobs.
  Never share this file - it holds your key.

NOTES
  * Format the USB drive as exFAT or NTFS (FAT32 can't hold files over 4 GB).
  * USB 3.x drive recommended: loading an 8B model from a slow stick takes minutes.
  * The tools engine only works inside data\workspace.
  * A Windows-built drive runs on Windows PCs; run the Linux/macOS installer into the same folder to add those runtimes.
