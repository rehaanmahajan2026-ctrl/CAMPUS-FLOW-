"""Registration, waitlist, attendance and organizer participant views."""
import csv
import io
from datetime import datetime, timedelta

from flask import Blueprint, Response, g, request

from .auth import login_required, require_manager
from .db import get_db, transaction
from .util import ApiError, bad, now, paginate, stamp

bp = Blueprint("registrations", __name__)


def seat_count(db, event_id, status="confirmed"):
    return db.execute("SELECT COUNT(*) FROM registrations WHERE event_id=? AND status=?",
                      (event_id, status)).fetchone()[0]


def event_row(db, event_id):
    event = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not event or event["status"] == "draft":
        raise ApiError(404, "not_found", "Event not found")
    return event


def managed_event(event_id):
    event = get_db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not event:
        raise ApiError(404, "not_found", "Event not found")
    require_manager(event["club_id"])
    return event


def promote_waitlist(db, event_id):
    """Fill free seats in first-come order. Caller must hold the write transaction."""
    event = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if event["status"] != "published" or event["starts_at"] <= stamp():
        return
    limit = -1  # SQLite: no limit
    if event["capacity"] is not None:
        limit = max(event["capacity"] - seat_count(db, event_id), 0)
    db.execute("""UPDATE registrations SET status='confirmed' WHERE id IN (
                    SELECT id FROM registrations WHERE event_id=? AND status='waitlisted'
                    ORDER BY queued_at, id LIMIT ?)""", (event_id, limit))


def view(db, event_id, user_id):
    reg = dict(db.execute("SELECT * FROM registrations WHERE event_id=? AND user_id=?",
                          (event_id, user_id)).fetchone())
    reg["waitlist_position"] = None
    if reg["status"] == "waitlisted":
        reg["waitlist_position"] = 1 + db.execute(
            "SELECT COUNT(*) FROM registrations WHERE event_id=? AND status='waitlisted' "
            "AND (queued_at, id) < (?, ?)", (event_id, reg["queued_at"], reg["id"])).fetchone()[0]
    return reg


@bp.post("/events/<int:event_id>/registration")
@login_required
def register(event_id):
    user_id = g.user["id"]
    with transaction() as db:
        event = event_row(db, event_id)
        if event["status"] == "cancelled":
            raise ApiError(409, "event_cancelled", "This event was cancelled")
        if stamp() >= event["registration_deadline"]:
            raise ApiError(409, "registration_closed", "Registration has closed")
        old = db.execute("SELECT status FROM registrations WHERE event_id=? AND user_id=?",
                         (event_id, user_id)).fetchone()
        if old and old["status"] != "cancelled":
            raise ApiError(409, "already_registered", f"You are already {old['status']}")
        full = event["capacity"] is not None and seat_count(db, event_id) >= event["capacity"]
        db.execute("""INSERT INTO registrations (event_id,user_id,status,queued_at) VALUES (?,?,?,?)
                      ON CONFLICT(event_id,user_id) DO UPDATE SET status=excluded.status,
                      queued_at=excluded.queued_at, attended_at=NULL""",
                   (event_id, user_id, "waitlisted" if full else "confirmed", stamp()))
        result = view(db, event_id, user_id)
        # Warn about clashes, but let the student decide.
        result["clashes_with"] = [dict(r) for r in db.execute("""
            SELECT e.id, e.title FROM events e JOIN registrations r ON r.event_id=e.id
            WHERE r.user_id=? AND r.status='confirmed' AND e.status='published' AND e.id!=?
              AND e.starts_at < ? AND e.ends_at > ?""",
            (user_id, event_id, event["ends_at"], event["starts_at"]))]
    return result, 201


@bp.delete("/events/<int:event_id>/registration")
@login_required
def withdraw(event_id):
    with transaction() as db:
        event = event_row(db, event_id)
        if event["starts_at"] <= stamp():
            raise ApiError(409, "event_started", "You cannot withdraw after the event starts")
        cur = db.execute("UPDATE registrations SET status='cancelled' WHERE event_id=? AND user_id=? "
                         "AND status!='cancelled'", (event_id, g.user["id"]))
        if not cur.rowcount:
            raise ApiError(404, "not_found", "You are not registered")
        promote_waitlist(db, event_id)
    return "", 204


@bp.get("/me/registrations")
@login_required
def mine():
    result = paginate(get_db(), """
        SELECT r.event_id, e.title, e.venue, e.starts_at, e.status AS event_status
        FROM registrations r JOIN events e ON e.id=r.event_id
        WHERE r.user_id=? AND r.status!='cancelled' ORDER BY e.starts_at, e.id""", [g.user["id"]])
    for item in result["items"]:
        item.update(view(get_db(), item["event_id"], g.user["id"]))
    return result


PARTICIPANTS = """
SELECT u.id AS user_id, u.name, u.email, u.reg_no, r.status, r.queued_at, r.attended_at
FROM registrations r JOIN users u ON u.id=r.user_id WHERE r.event_id=?"""


@bp.get("/events/<int:event_id>/registrations")
@login_required
def participants(event_id):
    managed_event(event_id)
    db = get_db()
    sql, params = PARTICIPANTS, [event_id]
    status = request.args.get("status")
    if status:
        if status not in ("confirmed", "waitlisted", "cancelled"):
            raise bad("status must be confirmed, waitlisted or cancelled")
        sql += " AND r.status=?"
        params.append(status)
    result = paginate(db, sql + " ORDER BY r.queued_at, r.id", params)
    result["summary"] = {s: seat_count(db, event_id, s) for s in ("confirmed", "waitlisted", "cancelled")}
    result["summary"]["attended"] = db.execute(
        "SELECT COUNT(*) FROM registrations WHERE event_id=? AND attended_at IS NOT NULL",
        (event_id,)).fetchone()[0]
    return result


def csv_safe(value):
    """Stop spreadsheet apps from running user-supplied text as a formula."""
    value = "" if value is None else str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


@bp.get("/events/<int:event_id>/registrations.csv")
@login_required
def export(event_id):
    managed_event(event_id)
    columns = ["name", "email", "reg_no", "status", "queued_at", "attended_at"]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    for row in get_db().execute(PARTICIPANTS + " ORDER BY r.queued_at, r.id", (event_id,)):
        writer.writerow([csv_safe(row[c]) for c in columns])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=event-{event_id}.csv"})


@bp.put("/events/<int:event_id>/attendance/<int:user_id>")
@login_required
def check_in(event_id, user_id):
    with transaction() as db:
        event = managed_event(event_id)
        opens = datetime.fromisoformat(event["starts_at"].replace("Z", "+00:00")) - timedelta(hours=1)
        if event["status"] != "published" or now() < opens:
            raise ApiError(409, "check_in_closed", "Check-in opens 1 hour before a published event")
        cur = db.execute("UPDATE registrations SET attended_at=COALESCE(attended_at, ?) "
                         "WHERE event_id=? AND user_id=? AND status='confirmed'",
                         (stamp(), event_id, user_id))
        if not cur.rowcount:
            raise ApiError(404, "not_found", "No confirmed registration for this student")
    return "", 204
