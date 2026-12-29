"""Discovery, saving, and the event lifecycle: draft -> published -> cancelled."""
from flask import Blueprint, g, request

from .auth import current_user, login_required, manages, require_manager
from .db import get_db, transaction
from .registrations import promote_waitlist
from .util import (ApiError, bad, body, paginate, parse_time, positive_int_or_null,
                   stamp, text)

bp = Blueprint("events", __name__)
CATEGORIES = ("workshop", "hackathon", "talk", "competition", "cultural", "other")

SELECT_EVENT = """
SELECT e.*, c.name AS club_name,
  (SELECT COUNT(*) FROM registrations r WHERE r.event_id=e.id AND r.status='confirmed') AS confirmed_count
FROM events e JOIN clubs c ON c.id=e.club_id
"""


def category_field(value, field):
    if value not in CATEGORIES:
        raise bad(f"category must be one of: {', '.join(CATEGORIES)}")
    return value


FIELDS = {"title": text(150), "description": text(5000, False), "category": category_field,
          "venue": text(200), "starts_at": parse_time, "ends_at": parse_time,
          "registration_deadline": parse_time, "capacity": positive_int_or_null}


def with_seats(event):
    event = dict(event)
    cap = event["capacity"]
    event["seats_left"] = None if cap is None else max(cap - event["confirmed_count"], 0)
    return event


def find_event(event_id, user=None):
    """Drafts are invisible (404, not 403) to anyone who does not manage them."""
    row = get_db().execute(SELECT_EVENT + " WHERE e.id=?", (event_id,)).fetchone()
    if not row or (row["status"] == "draft" and not manages(user, row["club_id"])):
        raise ApiError(404, "not_found", "Event not found")
    return row


def check_times(event):
    if event["ends_at"] <= event["starts_at"]:
        raise bad("ends_at must be after starts_at")
    if event["registration_deadline"] > event["starts_at"]:
        raise bad("registration_deadline cannot be after starts_at")


def announce(db, event_id, message):
    db.execute("INSERT INTO announcements (event_id, message, created_at) VALUES (?,?,?)",
               (event_id, message, stamp()))


@bp.get("/events")
def discover():
    args = request.args
    where, params = ["e.status='published'"], []
    if args.get("include_past") != "true":
        where.append("e.ends_at > ?")
        params.append(stamp())
    if args.get("category"):
        where.append("e.category = ?")
        params.append(category_field(args["category"], "category"))
    if args.get("club_id"):
        where.append("e.club_id = ?")
        params.append(args["club_id"])
    for name, op in (("from", ">="), ("to", "<=")):
        if args.get(name):
            where.append(f"e.starts_at {op} ?")
            params.append(parse_time(args[name], name))
    if args.get("q"):
        term = args["q"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(e.title LIKE ? ESCAPE '\\' OR e.description LIKE ? ESCAPE '\\')")
        params += [f"%{term}%"] * 2
    sql = f"{SELECT_EVENT} WHERE {' AND '.join(where)} ORDER BY e.starts_at, e.id"
    result = paginate(get_db(), sql, params)
    result["items"] = [with_seats(e) for e in result["items"]]
    return result


@bp.get("/events/<int:event_id>")
def get_event(event_id):
    return with_seats(find_event(event_id, current_user(optional=True)))


@bp.post("/clubs/<int:club_id>/events")
@login_required
def create_event(club_id):
    require_manager(club_id)
    data = body(FIELDS, required=("title", "category", "venue", "starts_at", "ends_at"))
    data.setdefault("registration_deadline", data["starts_at"])
    check_times(data)
    data.update(club_id=club_id, created_by=g.user["id"], created_at=stamp(), updated_at=stamp())
    with transaction() as db:
        if not db.execute("SELECT 1 FROM clubs WHERE id=?", (club_id,)).fetchone():
            raise ApiError(404, "not_found", "Club not found")
        # Column names come from the FIELDS whitelist above, never from raw input.
        cur = db.execute(f"INSERT INTO events ({','.join(data)}) VALUES "
                         f"({','.join('?' * len(data))})", list(data.values()))
    return with_seats(find_event(cur.lastrowid, g.user)), 201


@bp.patch("/events/<int:event_id>")
@login_required
def update_event(event_id):
    changes = body(FIELDS)
    with transaction() as db:
        old = find_event(event_id, g.user)
        require_manager(old["club_id"])
        if old["status"] == "cancelled" or old["ends_at"] <= stamp():
            raise ApiError(409, "not_editable", "Cancelled or finished events cannot be edited")
        # A deadline that was simply "when it starts" follows the event if it moves.
        if ("starts_at" in changes and "registration_deadline" not in changes
                and old["registration_deadline"] == old["starts_at"]):
            changes["registration_deadline"] = changes["starts_at"]
        new = {**dict(old), **changes}
        check_times(new)
        if old["status"] == "published" and "starts_at" in changes and new["starts_at"] <= stamp():
            raise bad("starts_at must be in the future")
        if new["capacity"] is not None and new["capacity"] < old["confirmed_count"]:
            raise ApiError(409, "capacity_too_low",
                           f"{old['confirmed_count']} students already have confirmed seats")
        if changes:
            changes["updated_at"] = stamp()
            db.execute(f"UPDATE events SET {','.join(f'{k}=?' for k in changes)} WHERE id=?",
                       [*changes.values(), event_id])
        moved = [k for k in ("venue", "starts_at", "ends_at") if new[k] != old[k]]
        if old["status"] == "published" and moved:
            announce(db, event_id, "Schedule update. " +
                     "; ".join(f"{k} is now {new[k]}" for k in moved))
        if "capacity" in changes:
            promote_waitlist(db, event_id)
    return with_seats(find_event(event_id, g.user))


@bp.post("/events/<int:event_id>/publish")
@login_required
def publish(event_id):
    with transaction() as db:
        event = find_event(event_id, g.user)
        require_manager(event["club_id"])
        if event["status"] != "draft":
            raise ApiError(409, "invalid_state", f"Event is already {event['status']}")
        if event["starts_at"] <= stamp():
            raise ApiError(409, "invalid_state", "Cannot publish an event that has already started")
        db.execute("UPDATE events SET status='published', updated_at=? WHERE id=?", (stamp(), event_id))
    return with_seats(find_event(event_id, g.user))


@bp.post("/events/<int:event_id>/cancel")
@login_required
def cancel_event(event_id):
    reason = body({"reason": text(500)}, required=("reason",))["reason"]
    with transaction() as db:
        event = find_event(event_id, g.user)
        require_manager(event["club_id"])
        if event["status"] != "published" or event["ends_at"] <= stamp():
            raise ApiError(409, "invalid_state", "Only upcoming or ongoing published events can be cancelled")
        db.execute("UPDATE events SET status='cancelled', updated_at=? WHERE id=?", (stamp(), event_id))
        announce(db, event_id, f"Event cancelled: {reason}")
    return with_seats(find_event(event_id, g.user))


@bp.delete("/events/<int:event_id>")
@login_required
def delete_draft(event_id):
    with transaction() as db:
        event = find_event(event_id, g.user)
        require_manager(event["club_id"])
        if event["status"] != "draft":
            raise ApiError(409, "invalid_state", "Only drafts can be deleted; cancel instead")
        db.execute("DELETE FROM events WHERE id=?", (event_id,))
    return "", 204


@bp.put("/events/<int:event_id>/save")
@login_required
def save(event_id):
    with transaction() as db:
        event = find_event(event_id, g.user)
        if event["status"] == "draft":
            raise ApiError(409, "invalid_state", "Drafts cannot be saved")
        db.execute("INSERT OR IGNORE INTO saved_events VALUES (?,?,?)", (g.user["id"], event_id, stamp()))
    return "", 204


@bp.delete("/events/<int:event_id>/save")
@login_required
def unsave(event_id):
    with transaction() as db:
        db.execute("DELETE FROM saved_events WHERE user_id=? AND event_id=?", (g.user["id"], event_id))
    return "", 204


@bp.get("/me/saved")
@login_required
def my_saved():
    result = paginate(get_db(), SELECT_EVENT + " JOIN saved_events s ON s.event_id=e.id "
                      "WHERE s.user_id=? ORDER BY e.starts_at, e.id", [g.user["id"]])
    result["items"] = [with_seats(e) for e in result["items"]]
    return result


@bp.get("/events/<int:event_id>/announcements")
def list_announcements(event_id):
    find_event(event_id, current_user(optional=True))
    return paginate(get_db(), "SELECT * FROM announcements WHERE event_id=? ORDER BY id DESC", [event_id])


@bp.post("/events/<int:event_id>/announcements")
@login_required
def post_announcement(event_id):
    message = body({"message": text(1000)}, required=("message",))["message"]
    with transaction() as db:
        event = find_event(event_id, g.user)
        require_manager(event["club_id"])
        if event["status"] != "published":
            raise ApiError(409, "invalid_state", "Announcements need a published event")
        announce(db, event_id, message)
    return {"event_id": event_id, "message": message}, 201


@bp.get("/me/updates")
@login_required
def my_updates():
    """One feed replacing the WhatsApp groups: news for saved or registered events."""
    return paginate(get_db(), """
        SELECT a.*, e.title AS event_title FROM announcements a JOIN events e ON e.id=a.event_id
        WHERE e.id IN (SELECT event_id FROM saved_events WHERE user_id=?
                       UNION SELECT event_id FROM registrations WHERE user_id=? AND status!='cancelled')
        ORDER BY a.id DESC""", [g.user["id"], g.user["id"]])
