"""Start the shop system:  python run.py

Open http://localhost:5000 on this computer, or http://<this-computer's-IP>:5000
from other devices on the shop Wi-Fi.
"""
import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    try:
        from waitress import serve  # production-grade server if installed
        print(f"Serving on http://0.0.0.0:{port}")
        serve(app, host="0.0.0.0", port=port)
    except ImportError:
        app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
