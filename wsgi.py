"""Production entry point. Example:  waitress-serve --listen=127.0.0.1:8000 wsgi:app
                                      gunicorn -w 3 -b 127.0.0.1:8000 wsgi:app   (Linux/macOS)"""
import os

# This file is only used to serve the live site, so insist on production safety (a real SECRET_KEY)
# even if a development .env was copied to the server.
os.environ.setdefault("FLASK_ENV", "production")

from app import create_app  # noqa: E402

app = create_app()
application = app  # the name Elastic Beanstalk looks for when there is no Procfile
