import os
import time
import secrets
import requests
from urllib.parse import urlencode
from flask import Flask, render_template, request, redirect, url_for, session, jsonify, Response
from dotenv import load_dotenv

# --- CONFIG ---
load_dotenv()  # Reads .env on your PC; on Northflank the variables come from the service settings
BOT_API_URL = (os.getenv("BOT_API_URL") or "").rstrip("/")
WEB_API_KEY = os.getenv("WEB_API_KEY")
FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY")
DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET")
OAUTH_REDIRECT_URI = os.getenv("OAUTH_REDIRECT_URI")  # e.g. https://p02--sword-web--xxxx.code.run/callback

missing = [name for name, value in [
    ("BOT_API_URL", BOT_API_URL), ("WEB_API_KEY", WEB_API_KEY), ("FLASK_SECRET_KEY", FLASK_SECRET_KEY),
    ("DISCORD_CLIENT_ID", DISCORD_CLIENT_ID), ("DISCORD_CLIENT_SECRET", DISCORD_CLIENT_SECRET),
    ("OAUTH_REDIRECT_URI", OAUTH_REDIRECT_URI),
] if not value]
if missing:
    raise ValueError(f"Missing environment variables: {', '.join(missing)}")

DISCORD_API = "https://discord.com/api"
ROLE_RECHECK_SECONDS = 300  # every 5 minutes we ask the bot again if you're still in the server / an officer
# ----------------------

app = Flask(__name__)
app.secret_key = FLASK_SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=OAUTH_REDIRECT_URI.startswith("https://"),
    MAX_CONTENT_LENGTH=8 * 1024 * 1024,  # guide images
)


def call_bot(method, path, body=None, user=None, params=None, raw=False):
    """Sends a request to the Sword bot's API. The secret key and the user's identity are added here,
    on the server, so the browser can never fake them."""
    headers = {"Authorization": f"Bearer {WEB_API_KEY}"}
    if user:
        headers["X-User-Id"] = user["id"]
        headers["X-User-Role"] = "officer" if user["officer"] else "member"
    try:
        resp = requests.request(method, f"{BOT_API_URL}{path}", headers=headers, json=body, params=params, timeout=15)
    except requests.RequestException:
        if raw:
            return None
        return {"message": "Couldn't reach the bot. Is it running?"}, 502
    if raw:
        return resp
    try:
        data = resp.json()
    except ValueError:
        data = {}
    return data, resp.status_code


def ask_bot_who(user_id):
    data, status = call_bot("GET", "/api/whoami", params={"user_id": user_id})
    return data if status == 200 else None


def current_user():
    """The logged-in person, re-checked with the bot every few minutes (role changes, leaving the server)."""
    user = session.get("user")
    if not user:
        return None
    if time.time() - user.get("checked_at", 0) > ROLE_RECHECK_SECONDS:
        who = ask_bot_who(user["id"])
        if who is None:
            return user  # bot unreachable: keep the session, the API calls will show the error
        if not who.get("in_guild"):
            session.clear()
            return None
        user.update(officer=who["is_officer"], name=who["display_name"], avatar=who["avatar"], checked_at=time.time())
        session["user"] = user
    return user


# --- LOGIN WITH DISCORD ---

@app.route("/login")
def login():
    return render_template("login.html", error=request.args.get("error"))


@app.route("/login/discord")
def login_discord():
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    query = urlencode({
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": OAUTH_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify",
        "state": state,
        "prompt": "none",
    })
    return redirect(f"https://discord.com/oauth2/authorize?{query}")


@app.route("/callback")
def callback():
    if request.args.get("error"):
        return redirect(url_for("login", error="You cancelled the Discord login."))
    if not request.args.get("state") or request.args.get("state") != session.pop("oauth_state", None):
        return redirect(url_for("login", error="The login link expired. Please try again."))

    try:
        token = requests.post(
            f"{DISCORD_API}/oauth2/token",
            data={"grant_type": "authorization_code", "code": request.args.get("code"), "redirect_uri": OAUTH_REDIRECT_URI},
            auth=(DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET),
            timeout=15,
        ).json()
        me = requests.get(f"{DISCORD_API}/users/@me",
                          headers={"Authorization": f"Bearer {token['access_token']}"}, timeout=15).json()
        user_id = me["id"]
    except (requests.RequestException, KeyError, ValueError):
        return redirect(url_for("login", error="Discord didn't accept the login. Please try again."))

    who = ask_bot_who(user_id)
    if who is None:
        return redirect(url_for("login", error="Couldn't reach the bot. Try again in a minute."))
    if not who.get("in_guild"):
        return redirect(url_for("login", error="You need to be a member of the Revolution server to log in."))

    session.clear()
    session["user"] = {
        "id": user_id,
        "name": who["display_name"],
        "avatar": who["avatar"],
        "officer": who["is_officer"],
        "checked_at": time.time(),
    }
    return redirect(url_for("index"))


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def index():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    return render_template("index.html", user=user)


# --- API FOR THE PAGE ---
# The page's JavaScript calls /api/... here, and we forward it to the bot with the key and the user's identity.
# The bot decides what each person is allowed to do.

@app.before_request
def protect_api():
    if (request.path.startswith("/api/") or request.path.startswith("/guide-image/")) and not current_user():
        return jsonify({"message": "Your session has expired. Please log in again."}), 401


@app.route("/api/<path:path>", methods=["GET", "POST", "PUT"])
def forward_to_bot(path):
    body = request.get_json(silent=True) if request.method != "GET" else None
    data, status = call_bot(request.method, f"/api/{path}", body, user=current_user())
    return jsonify(data), status


@app.route("/guide-image/<guide_id>")
def guide_image(guide_id):
    resp = call_bot("GET", f"/api/guides/image/{guide_id}", user=current_user(), raw=True)
    if resp is None or resp.status_code != 200:
        return Response(status=404)
    return Response(resp.content, mimetype=resp.headers.get("Content-Type", "application/octet-stream"),
                    headers={"Cache-Control": "private, max-age=86400"})


if __name__ == "__main__":
    app.run(debug=True, port=8000)  # Only for testing on your PC
