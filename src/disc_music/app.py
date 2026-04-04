import os
from flask import Flask
from flask_socketio import SocketIO
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"

app = Flask(
    __name__,
    static_folder=str(WEB_DIR / "static"),
    template_folder=str(WEB_DIR / "templates"),
)
app.config['SECRET_KEY'] = 'secret'
socketio = SocketIO(app, cors_allowed_origins="*")

from .routes import *

if __name__ == "__main__":  
    HOST = os.getenv("DISC_MUSIC_HOST", "127.0.0.1")
    PORT = int(os.getenv("DISC_MUSIC_PORT", "5000"))

    socketio.run(app, host=HOST, port=PORT, debug=False, use_reloader=False)
