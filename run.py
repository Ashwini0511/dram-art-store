"""Local development server:  python run.py   (debug mode follows FLASK_DEBUG, default on)."""
import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "1") == "1")
