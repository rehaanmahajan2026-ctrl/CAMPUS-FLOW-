"""Clubs. Only platform admins create clubs and appoint organizers."""
import sqlite3

from flask import Blueprint, g

from .auth import email_field, login_required, require_manager
from .db import get_db, transaction
from .util import ApiError, body, paginate, text

bp = Blueprint("clubs", __name__)


def require_admin():
    if not g.user["is_admin"]:
        raise ApiError(403, "forbidden", "Admin only")


def find_club(club_id):
    club = get_db().execute("SELECT * FROM clubs WHERE id=?", (club_id,)).fetchone()
    if not club:
        raise ApiError(404, "not_found", "Club not found")
    return club


@bp.get("/clubs")
def list_clubs():
    return paginate(get_db(), "SELECT * FROM clubs ORDER BY name", [])


@bp.post("/clubs")
@login_required
def create_club():
    require_admin()
    data = body({"name": text(100), "description": text(1000, False)}, required=("name",))
    try:
        with transaction() as db:
            cur = db.execute("INSERT INTO clubs (name, description) VALUES (?,?)",
                             (data["name"], data.get("description", "")))
    except sqlite3.IntegrityError:
        raise ApiError(409, "already_exists", "A club with this name exists")
    return dict(find_club(cur.lastrowid)), 201


@bp.post("/clubs/<int:club_id>/organizers")
@login_required
def add_organizer(club_id):
    require_admin()
    find_club(club_id)
    email = body({"email": email_field}, required=("email",))["email"]
    with transaction() as db:
        user = db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
        if not user:
            raise ApiError(404, "not_found", "That person has not signed up yet")
        db.execute("INSERT OR IGNORE INTO club_organizers VALUES (?,?)", (club_id, user["id"]))
    return "", 204


@bp.delete("/clubs/<int:club_id>/organizers/<int:user_id>")
@login_required
def remove_organizer(club_id, user_id):
    require_admin()
    with transaction() as db:
        db.execute("DELETE FROM club_organizers WHERE club_id=? AND user_id=?", (club_id, user_id))
    return "", 204


@bp.get("/clubs/<int:club_id>/events")
@login_required
def club_events(club_id):
    """Organizer dashboard: every event, drafts included, with live counts."""
    find_club(club_id)
    require_manager(club_id)
    return paginate(get_db(), """
        SELECT e.*,
          (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id AND r.status='confirmed') AS confirmed_count,
          (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id AND r.status='waitlisted') AS waitlisted_count
        FROM events e WHERE club_id=? ORDER BY starts_at DESC, id""", [club_id])
