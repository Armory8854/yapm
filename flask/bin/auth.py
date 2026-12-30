# Login for the one person who owns this server.
# The account is kept apart from the database, so rebuilding the database keeps the login.
# Apps log in with a key of their own, which only opens /api and files, not the other pages
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse
from flask import abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from .api import audioKey

MIN_PASSWORD_LENGTH = 10
FAILED_LOGIN_DELAY = 1
PUBLIC_PAGES = ["login", "setup"]
# The user types this code in an app. Only digits, because a phone can have nothing but number keys
CODE_LENGTH = 8
CODE_MINUTES = 10
# One attempt at a time, so guesses can't be sped up by sending many at once
login_lock = threading.Lock()
# Held while the apps change
apps_lock = threading.Lock()

def readAccount(auth_file):
    if not Path(auth_file).exists():
        return None
    # A damaged file should stop the app, not open the setup page to everyone
    with open(auth_file, 'r', encoding='utf-8') as f:
        account = json.load(f)
    if not all(account.get(key) for key in ("username", "password_hash", "secret_key")):
        raise ValueError(f"{auth_file} is damaged. Delete it to set a new password")
    return account

def writeAccount(auth_file, account):
    temp_file = auth_file + ".tmp"
    with open(os.open(temp_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as f:
        json.dump(account, f)
    os.replace(temp_file, auth_file)

def isPublicFile():
    filename = (request.view_args or {}).get('filename', '')
    return request.endpoint == 'static' and filename in ("styles.css", "national-park/national-park.css", "national-park/national-park-variable.woff2")

def hashKey(key):
    return hashlib.sha256(key.encode()).hexdigest()

def isForApps():
    return request.path.startswith("/api/")

## Returns a function that gives the apps and the code for a new one, for the settings page
def initAuth(app, auth_file):
    state = {"account": readAccount(auth_file), "code": None, "code_ends": 0}
    account = state["account"]
    app.secret_key = account["secret_key"] if account else secrets.token_hex(32)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    )
    if not account:
        print("NO LOGIN SET: open YAPM in a browser now to create one", flush=True)

    def logIn():
        session.clear()
        session["logged_in"] = True
        session.permanent = True

    def page(template, error=None, status=200):
        return render_template(template, error=error), status

    def currentCode():
        return state["code"] if time.time() < state["code_ends"] else None

    # Saves first, so that a full disk can't leave a removed app working after a restart
    def saveApps(apps):
        account = {**state["account"], "apps": apps}
        writeAccount(auth_file, account)
        state["account"] = account

    def listApps():
        return (state["account"] or {}).get("apps", [])

    # The app that sent this request, or None. The key is in a header, or for audio in the link
    def findApp():
        scheme, _, key = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "bearer" and key:
            key_hash = hashKey(key.strip())
            return next((device for device in listApps() if hmac.compare_digest(device["key_hash"], key_hash)), None)
        if request.endpoint == "api.audio":
            device = next((device for device in listApps() if device["id"] == request.args.get("device")), None)
            if device and hmac.compare_digest(audioKey(device["id"], request.view_args["episode_id"]).encode(), request.args.get("key", "").encode()):
                return device
        return None

    # Once a day is enough to show if an app is still in use
    def noteUsed(device):
        today = time.strftime("%Y-%m-%d")
        if device["last_used"] == today:
            return
        with apps_lock:
            saveApps([{**other, "last_used": today} if other["id"] == device["id"] else other for other in listApps()])

    # Runs before every request, including audio files, so new routes are protected by default
    @app.before_request
    def requireLogin():
        # Stops other websites from submitting forms to YAPM
        origin = request.headers.get("Origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlparse(origin).netloc != request.host:
            abort(403)
        if request.endpoint == "pair":
            return
        # An app can also open episodes and pictures, but never the other pages
        if isForApps() or (request.endpoint == "static" and not session.get("logged_in")):
            g.device = findApp()
            if g.device:
                noteUsed(g.device)
                return
            if isForApps():
                abort(401, "Add this app again in YAPM's settings")
        if session.get("logged_in") or request.endpoint in PUBLIC_PAGES or isPublicFile():
            return
        if request.is_json or request.method != "GET" or request.endpoint == "static":
            abort(401)
        return redirect(url_for("login" if state["account"] else "setup"))

    # Downloaded files come from strangers, so never let a browser guess their type
    @app.after_request
    def noSniff(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Apps can't do anything with an error page
    @app.errorhandler(HTTPException)
    def showError(error):
        return (jsonify(error=error.description), error.code) if isForApps() else error

    # Swaps the code from the settings page for a key that the app keeps
    @app.route("/api/v1/pair", methods=["POST"])
    def pair():
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400, "Send a JSON object")
        name = " ".join(str(body.get("name") or "").split())[:40] or "App"
        typed = "".join(str(body.get("code") or "").split())
        with login_lock:
            code = currentCode()
            if not code or not hmac.compare_digest(typed.encode(), code.encode()):
                time.sleep(FAILED_LOGIN_DELAY)
                abort(403, "Wrong code, or it is too old")
            key = secrets.token_urlsafe(32)
            device = {"id": "app-" + secrets.token_hex(6), "name": name, "key_hash": hashKey(key), "last_used": time.strftime("%Y-%m-%d")}
            with apps_lock:
                saveApps([*listApps(), device])
            # Works only once
            state["code"] = None
        return jsonify(key=key, id=device["id"], name=name)

    # An app that logs itself out
    @app.route("/api/v1/unpair", methods=["POST"])
    def unpair():
        with apps_lock:
            saveApps([device for device in listApps() if device["id"] != g.device["id"]])
        return jsonify(id=g.device["id"])

    @app.route("/app-code", methods=["POST"])
    def app_code():
        state["code"] = "".join(secrets.choice("0123456789") for _ in range(CODE_LENGTH))
        state["code_ends"] = time.time() + CODE_MINUTES * 60
        return redirect(url_for("settings") + "#apps")

    @app.route("/remove-app", methods=["POST"])
    def remove_app():
        with apps_lock:
            apps = listApps()
            left = [device for device in apps if device["id"] != request.form.get("app")]
            if len(left) < len(apps):
                saveApps(left)
        flash("App removed. It can't open YAPM anymore.")
        return redirect(url_for("settings") + "#apps")

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if state["account"]:
            return redirect(url_for("login"))
        if request.method == "GET":
            return page("setup.html")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not username:
            return page("setup.html", "Enter a username", 400)
        if len(password) < MIN_PASSWORD_LENGTH:
            return page("setup.html", f"Use at least {MIN_PASSWORD_LENGTH} characters", 400)
        if password != request.form.get("password-repeat"):
            return page("setup.html", "The passwords do not match", 400)
        with login_lock:
            # Someone else may have finished setup in the meantime
            if state["account"]:
                return redirect(url_for("login"))
            account = {
                "username": username,
                "password_hash": generate_password_hash(password),
                "secret_key": app.secret_key,
            }
            writeAccount(auth_file, account)
            state["account"] = account
        logIn()
        return redirect(url_for("index"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        account = state["account"]
        if not account:
            return redirect(url_for("setup"))
        if session.get("logged_in"):
            return redirect(url_for("index"))
        if request.method == "GET":
            return page("login.html")
        with login_lock:
            username_ok = hmac.compare_digest(request.form.get("username", "").strip().encode(), account["username"].encode())
            password_ok = check_password_hash(account["password_hash"], request.form.get("password", ""))
            if not (username_ok and password_ok):
                time.sleep(FAILED_LOGIN_DELAY)
                return page("login.html", "Wrong username or password", 401)
        logIn()
        return redirect(url_for("index"))

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("login"))

    def appLogins():
        return {"list": listApps(), "code": currentCode(), "minutes": CODE_MINUTES}
    return appLogins
