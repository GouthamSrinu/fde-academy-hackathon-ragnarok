"""LaneSure claims assistant: run with `python app/app.py` from the repository folder.

Serves POST /ask (hackathon/API.md), POST /transcribe (voice), GET /health, GET /docs and the chat/voice page at /.
Keys go in app/.env (copy app/.env.example). The code lives in app/lanesure/.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lanesure import config  # noqa: E402  (loads app/.env)
from lanesure.server import api, start_background_load  # noqa: E402

app = api

if __name__ == "__main__":
    import uvicorn
    start_background_load()
    uvicorn.run(api, host="0.0.0.0", port=config.PORT)
