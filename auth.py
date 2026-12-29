"""Accounts, JWT issuing and permission checks."""
import sqlite3
from datetime import timedelta
from functools import wraps

import jwt
from flask import Blueprint, current_app, g, request
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, transaction
from .util import ApiError, bad, body, now, stamp, text

bp = Blueprint("auth", __name__)


def email_field(value, field):
    value = text(254)(value, field).lower()
    local, _, domain = value.partition("@")
    if not local or "." not in domain or "@" in domain or " " in value:
        raise bad("email is not valid")
    return value


def password_field(value, field):
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise bad("password must be 8 to 128 characters")
    return value


def current_user(optional=False):
    header = request.headers.get("Authorization", "")
    if not header and optional:
        return None
    unauthorized = ApiError(401, "unauthorized", "A valid Bearer token is required")
    if not header.startswith("Bearer "):
        raise unauthorized
    try:
        claims = jwt.decode(header[7:], current_app.config["SECRET_KEY"],
                            algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        raise unauthorized
    user = get_db().execute("SELECT * FROM users WHERE id=?", (claims["sub"],)).fetchone()
    if not user:
        raise unauthorized
    return user


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        g.user = current_user()
        return view(*args, **kwargs)
    return wrapper


def manages(user, club_id):
    if not user:
        return False
    return bool(user["is_admin"] or get_db().execute(
        "SELECT 1 FROM club_organizers WHERE club_id=? AND user_id=?",
        (club_id, user["id"])).fetchone())


def require_manager(club_id):
    if not manages(g.user, club_id):
        raise ApiError(403, "forbidden", "Only organizers of this club can do that")


def public_user(user):
    clubs = get_db().execute(
        "SELECT c.id, c.name FROM clubs c JOIN club_organizers o ON o.club_id=c.id "
        "WHERE o.user_id=?", (user["id"],))
    return {"id": user["id"], "email": user["email"], "name": user["name"],
            "reg_no": user["reg_no"], "is_admin": bool(user["is_admin"]),
            "organizes": [dict(c) for c in clubs]}


def create_user(email, name, password, reg_no=None, is_admin=False):
    password_hash = generate_password_hash(password)  # slow: keep it outside the lock
    try:
        with transaction() as db:
            cur = db.execute(
                "INSERT INTO users (email,name,reg_no,password_hash,is_admin,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (email, name, reg_no, password_hash, int(is_admin), stamp()))
    except sqlite3.IntegrityError:
        raise ApiError(409, "already_exists", "Email or registration number already in use")
    return cur.lastrowid


@bp.post("/auth/register")
def register():
    data = body({"email": email_field, "name": text(100), "password": password_field,
                 "reg_no": text(20)}, required=("email", "name", "password"))
    domains = current_app.config["ALLOWED_EMAIL_DOMAINS"]
    if domains and data["email"].split("@")[1] not in domains:
        raise bad(f"Sign up with a college email ({', '.join(domains)})")
    if "reg_no" in data:
        data["reg_no"] = data["reg_no"].upper()
    user_id = create_user(**data)
    user = get_db().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return public_user(user), 201


@bp.post("/auth/login")
def login():
    data = body({"email": email_field, "password": password_field}, required=("email", "password"))
    user = get_db().execute("SELECT * FROM users WHERE email=?", (data["email"],)).fetchone()
    if not user or not check_password_hash(user["password_hash"], data["password"]):
        raise ApiError(401, "bad_credentials", "Wrong email or password")
    expires = now() + timedelta(hours=current_app.config["TOKEN_TTL_HOURS"])
    token = jwt.encode({"sub": str(user["id"]), "exp": expires},
                       current_app.config["SECRET_KEY"], algorithm="HS256")
    return {"token": token, "user": public_user(user)}


@bp.get("/me")
@login_required
def me():
    return public_user(g.user)
