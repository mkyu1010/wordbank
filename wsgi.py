"""WSGI entry point for Preview (python wsgi.py) and production (gunicorn wsgi:app)."""
import os

from app import app

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.getenv('PORT', '3000')), threaded=True, debug=False)
