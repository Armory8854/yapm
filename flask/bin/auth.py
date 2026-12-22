# Login for the one person who owns this server.
# The account is kept apart from the database, so rebuilding the database keeps the login
import hmac
import json
import os
import secrets
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse
from flask import abort, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

MIN_PASSWORD_LENGTH = 10
FAILED_LOGIN_DELAY = 1
PUBLIC_PAGES = ["login", "setup"]
# One attempt at a time, so guesses can't be sped up by sending many at once
login_lock = threading.Lock()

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

def initAuth(app, auth_file):
    state = {"account": readAccount(auth_file)}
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
        return render_template(template, css_url=url_for('static', filename='styles.css'), error=error), status

    # Runs before every request, including audio files, so new routes are protected by default
    @app.before_request
    def requireLogin():
        # Stops other websites from submitting forms to YAPM
        origin = request.headers.get("Origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlparse(origin).netloc != request.host:
            abort(403)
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
