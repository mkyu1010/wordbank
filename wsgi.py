"""Deployment wrapper for WordBank v0.1.

The original application files (app.py, database.py, algorithms/, templates/,
static/, data/) are used exactly as provided and are not modified here.
This wrapper only:
  * imports the existing Flask app,
  * keeps the session cookie usable inside the cross-site Manus Preview iframe
    and on the published HTTPS site (SameSite=None; Secure),
  * serves the platform route manifest at /manus-routes.json,
  * starts the app on 0.0.0.0:$PORT for preview/production.
"""
import os

from flask import jsonify, request

from app import app

app.config.update(SESSION_COOKIE_SAMESITE="None", SESSION_COOKIE_SECURE=True)

ROUTE_MANIFEST = {
    "routes": [
        {"path": "/auth", "title": "로그인 / 회원가입"},
        {"path": "/", "title": "홈"},
        {"path": "/learn", "title": "학습"},
        {"path": "/diagnosis", "title": "진단"},
    ]
}


def _route_manifest():
    if request.path == "/manus-routes.json":
        return jsonify(ROUTE_MANIFEST)
    return None


# Run before app.py's guard() so the manifest is reachable without login.
app.before_request_funcs.setdefault(None, []).insert(0, _route_manifest)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "3000")), debug=False)
