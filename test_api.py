import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import patch

from campusflow import create_app, util
from campusflow.auth import create_user
from campusflow.db import get_db, migrate
from campusflow.openapi import spec

PASSWORD = "test-password"


def later(**delta):
    return util.stamp(util.now() + timedelta(**delta))


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "test.db")
        self.app = create_app({"DATABASE_PATH": self.path, "SECRET_KEY": "k" * 32, "TESTING": True})
        self.client = self.app.test_client()
        with self.app.app_context():
            create_user("admin@vit.ac.in", "Admin", PASSWORD, is_admin=True)
        self.admin = self.login("admin@vit.ac.in")
        self.aiden = self.student("aiden")
        self.harshil = self.student("harshil")
        self.club = self.call("post", "/clubs", self.admin, 201, {"name": "Coding Chapter"})["id"]
        self.call("post", f"/clubs/{self.club}/organizers", self.admin, 204,
                  {"email": "aiden@vitstudent.ac.in"})

    def call(self, method, url, token=None, status=200, json=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        res = getattr(self.client, method)(url, headers=headers, json=json)
        self.assertEqual(res.status_code, status, f"{method} {url}: {res.get_data(as_text=True)}")
        return res.get_json() if res.is_json else res.get_data(as_text=True)

    def login(self, email):
        return self.call("post", "/auth/login", json={"email": email, "password": PASSWORD})["token"]

    def student(self, name):
        email = f"{name}@vitstudent.ac.in"
        self.call("post", "/auth/register", status=201,
                  json={"email": email, "name": name, "password": PASSWORD})
        return self.login(email)

    def draft(self, **extra):
        data = {"title": "API Workshop", "category": "workshop", "venue": "SJT 101",
                "starts_at": later(days=3), "ends_at": later(days=3, hours=2), **extra}
        return self.call("post", f"/clubs/{self.club}/events", self.aiden, 201, data)["id"]

    def event(self, **extra):
        event_id = self.draft(**extra)
        self.call("post", f"/events/{event_id}/publish", self.aiden)
        return event_id

    def reg(self, event_id, token, status=201):
        return self.call("post", f"/events/{event_id}/registration", token, status)

    def test_harshil_and_aiden_journey(self):
        event_id = self.draft()
        self.assertEqual(self.call("get", "/events")["total"], 0)
        self.call("get", f"/events/{event_id}", self.harshil, 404)
        self.reg(event_id, self.harshil, 404)
        self.call("post", f"/events/{event_id}/publish", self.aiden)
        self.assertEqual(self.call("get", "/events?category=workshop&q=api")["total"], 1)
        for _ in range(2):  # saving twice is harmless
            self.call("put", f"/events/{event_id}/save", self.harshil, 204)
        self.assertEqual(self.call("get", "/me/saved", self.harshil)["total"], 1)
        self.assertEqual(self.reg(event_id, self.harshil)["status"], "confirmed")
        self.reg(event_id, self.harshil, 409)
        seen = self.call("get", f"/events/{event_id}/registrations", self.aiden)
        self.assertEqual(seen["summary"]["confirmed"], 1)
        self.assertEqual(seen["items"][0]["name"], "harshil")
        self.call("patch", f"/events/{event_id}", self.aiden, json={"venue": "Anna Auditorium"})
        updates = self.call("get", "/me/updates", self.harshil)["items"]
        self.assertIn("Anna Auditorium", updates[0]["message"])

    def test_waitlist_promotion_and_capacity(self):
        event_id = self.event(capacity=1)
        second, third = self.student("second"), self.student("third")
        self.reg(event_id, self.harshil)
        self.assertEqual(self.reg(event_id, second)["waitlist_position"], 1)
        self.assertEqual(self.reg(event_id, third)["waitlist_position"], 2)
        self.call("delete", f"/events/{event_id}/registration", self.harshil, 204)
        mine = self.call("get", "/me/registrations", second)["items"][0]
        self.assertEqual(mine["status"], "confirmed")
        self.assertEqual(self.reg(event_id, self.harshil)["waitlist_position"], 2)
        self.call("patch", f"/events/{event_id}", self.aiden, json={"capacity": 3})
        counts = self.call("get", f"/events/{event_id}/registrations", self.aiden)["summary"]
        self.assertEqual((counts["confirmed"], counts["waitlisted"]), (3, 0))
        self.call("patch", f"/events/{event_id}", self.aiden, 409, {"capacity": 2})

    def test_concurrent_registrations_never_oversell(self):
        event_id = self.event(capacity=3)
        tokens = [self.student(f"s{i}") for i in range(12)]
        barrier, codes = Barrier(len(tokens)), []

        def attempt(token):
            barrier.wait()
            res = self.app.test_client().post(f"/events/{event_id}/registration",
                                              headers={"Authorization": f"Bearer {token}"})
            codes.append(res.status_code)

        threads = [Thread(target=attempt, args=(t,)) for t in tokens]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(codes, [201] * 12)
        counts = self.call("get", f"/events/{event_id}/registrations", self.aiden)["summary"]
        self.assertEqual((counts["confirmed"], counts["waitlisted"]), (3, 9))

    def test_permissions(self):
        event_id = self.event()
        self.call("get", f"/events/{event_id}/registrations", self.harshil, 403)
        self.call("get", f"/events/{event_id}/registrations.csv", self.harshil, 403)
        self.call("patch", f"/events/{event_id}", self.harshil, 403, {"title": "x"})
        self.call("post", "/clubs", self.aiden, 403, {"name": "Other"})
        self.call("post", f"/events/{event_id}/registration", None, 401)
        self.call("get", "/me", "not-a-token", 401)
        other = self.call("post", "/clubs", self.admin, 201, {"name": "Other"})["id"]
        self.call("get", f"/clubs/{other}/events", self.aiden, 403)

    def test_input_validation(self):
        base = {"email": "x@vitstudent.ac.in", "name": "x", "password": PASSWORD}
        for change in ({"email": "x@gmail.com"}, {"password": "short"}, {"is_admin": True}):
            self.call("post", "/auth/register", status=400, json={**base, **change})
        self.call("post", "/auth/register", status=409,
                  json={**base, "email": "HARSHIL@vitstudent.ac.in"})
        url = f"/clubs/{self.club}/events"
        good = {"title": "t", "category": "talk", "venue": "v",
                "starts_at": later(days=2), "ends_at": later(days=2, hours=1)}
        for change in ({"ends_at": later(days=1)}, {"starts_at": "2027-01-01T10:00:00"},
                       {"capacity": 0}, {"capacity": True}, {"title": "  "},
                       {"registration_deadline": later(days=4)}):
            self.call("post", url, self.aiden, 400, {**good, **change})
        self.call("get", "/events?page_size=1000", status=400)

    def test_deadline_cancellation_and_clash(self):
        first = self.event()
        second = self.event(title="Overlapping talk")
        closed = self.event(registration_deadline=later(minutes=-1))
        self.reg(closed, self.harshil, 409)
        self.reg(first, self.harshil)
        self.assertEqual(self.reg(second, self.harshil)["clashes_with"][0]["id"], first)
        self.call("delete", f"/events/{first}", self.aiden, 409)
        self.call("post", f"/events/{first}/cancel", self.aiden, json={"reason": "Rain"})
        self.reg(first, self.student("late"), 409)
        self.assertEqual(self.call("get", "/me/updates", self.harshil)["total"], 1)
        self.assertEqual(self.call("get", "/events")["total"], 2)

    def test_default_deadline_follows_postponed_event(self):
        event_id = self.event()
        changed = self.call("patch", f"/events/{event_id}", self.aiden,
                            json={"starts_at": later(days=5), "ends_at": later(days=5, hours=2)})
        self.assertEqual(changed["registration_deadline"], changed["starts_at"])

    def test_attendance_and_safe_csv(self):
        event_id = self.event()
        sneaky = self.student("=1+1")
        self.reg(event_id, sneaky)
        user = self.call("get", "/me", sneaky)["id"]
        url = f"/events/{event_id}/attendance/{user}"
        self.call("put", url, self.aiden, 409)  # too early
        with patch("campusflow.registrations.now", lambda: util.now() + timedelta(days=3)):
            self.call("put", url, self.aiden, 204)
        counts = self.call("get", f"/events/{event_id}/registrations", self.aiden)["summary"]
        self.assertEqual(counts["attended"], 1)
        csv_text = self.call("get", f"/events/{event_id}/registrations.csv", self.aiden)
        self.assertIn("'=1+1", csv_text)

    def test_docs_match_routes_and_migrations_rerun(self):
        documented = {(m.upper(), p) for p, ops in spec()["paths"].items() for m in ops}
        actual = {(m, re.sub(r"<(?:int:)?(\w+)>", r"{\1}", r.rule))
                  for r in self.app.url_map.iter_rules()
                  if r.endpoint not in ("static", "spec", "docs") and r.rule != "/health"
                  for m in r.methods - {"HEAD", "OPTIONS"}}
        self.assertEqual(documented, actual)
        migrate(self.path)


if __name__ == "__main__":
    unittest.main()
