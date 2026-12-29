"""Demo data: an admin, Aiden (organizer), Harshil (student) and two workshops."""
from datetime import timedelta

from campusflow import create_app
from campusflow.auth import create_user
from campusflow.db import get_db, transaction
from campusflow.util import now, stamp

PASSWORD = "demo-password"  # local demo only; never seed a public deployment

app = create_app()
with app.app_context():
    if get_db().execute("SELECT 1 FROM users").fetchone():
        raise SystemExit("Database already has users; not seeding.")
    create_user("admin@vit.ac.in", "Admin", PASSWORD, is_admin=True)
    aiden = create_user("aiden@vitstudent.ac.in", "Aiden", PASSWORD)
    create_user("harshil@vitstudent.ac.in", "Harshil", PASSWORD, "26BCE0001")
    with transaction() as db:
        club = db.execute("INSERT INTO clubs (name) VALUES ('Demo Coding Chapter')").lastrowid
        db.execute("INSERT INTO club_organizers VALUES (?,?)", (club, aiden))
        for days, title in ((5, "Intro to Git Workshop"), (7, "Backend APIs Workshop")):
            start = now() + timedelta(days=days)
            db.execute(
                "INSERT INTO events (club_id,title,category,venue,starts_at,ends_at,"
                "registration_deadline,capacity,status,created_by,created_at,updated_at) "
                "VALUES (?,?,'workshop','SJT 101',?,?,?,60,'published',?,?,?)",
                (club, title, stamp(start), stamp(start + timedelta(hours=2)), stamp(start),
                 aiden, stamp(), stamp()))
print(f"Seeded. All demo accounts use password: {PASSWORD}")
