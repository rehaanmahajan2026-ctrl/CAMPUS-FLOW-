"""OpenAPI 3 document. A test fails if a route exists without an entry here."""
import re

S, I = {"type": "string"}, {"type": "integer"}
T = {"type": "string", "format": "date-time"}
EVENT = {"title": S, "description": S, "category": {"type": "string", "enum":
         ["workshop", "hackathon", "talk", "competition", "cultural", "other"]},
         "venue": S, "starts_at": T, "ends_at": T, "registration_deadline": T,
         "capacity": {"type": "integer", "nullable": True, "minimum": 1}}
PAGE = ["page", "page_size"]
ERROR = {"type": "object", "properties": {"error": {
    "type": "object", "properties": {"code": S, "message": S}}}}

# method, path, summary, auth (False/True), success status, body, required, query
ROUTES = [
    ("post", "/auth/register", "Create a student account", False, 201,
     {"email": S, "name": S, "password": S, "reg_no": S}, ["email", "name", "password"], []),
    ("post", "/auth/login", "Get a token", False, 200, {"email": S, "password": S}, ["email", "password"], []),
    ("get", "/me", "My profile and clubs I organize", True, 200, None, [], []),
    ("get", "/me/saved", "My saved events", True, 200, None, [], PAGE),
    ("get", "/me/registrations", "My registrations", True, 200, None, [], PAGE),
    ("get", "/me/updates", "Announcements for my events", True, 200, None, [], PAGE),
    ("get", "/clubs", "List clubs", False, 200, None, [], PAGE),
    ("post", "/clubs", "Create a club (admin)", True, 201, {"name": S, "description": S}, ["name"], []),
    ("post", "/clubs/{club_id}/organizers", "Appoint organizer (admin)", True, 204, {"email": S}, ["email"], []),
    ("delete", "/clubs/{club_id}/organizers/{user_id}", "Remove organizer (admin)", True, 204, None, [], []),
    ("get", "/clubs/{club_id}/events", "All club events incl. drafts", True, 200, None, [], PAGE),
    ("post", "/clubs/{club_id}/events", "Create a draft event", True, 201, EVENT,
     ["title", "category", "venue", "starts_at", "ends_at"], []),
    ("get", "/events", "Discover published events", False, 200, None, [],
     ["q", "category", "club_id", "from", "to", "include_past", *PAGE]),
    ("get", "/events/{event_id}", "Event details", False, 200, None, [], []),
    ("patch", "/events/{event_id}", "Edit an event", True, 200, EVENT, [], []),
    ("delete", "/events/{event_id}", "Delete a draft", True, 204, None, [], []),
    ("post", "/events/{event_id}/publish", "Publish a draft", True, 200, None, [], []),
    ("post", "/events/{event_id}/cancel", "Cancel an event", True, 200, {"reason": S}, ["reason"], []),
    ("put", "/events/{event_id}/save", "Save (idempotent)", True, 204, None, [], []),
    ("delete", "/events/{event_id}/save", "Unsave", True, 204, None, [], []),
    ("get", "/events/{event_id}/announcements", "Event announcements", False, 200, None, [], PAGE),
    ("post", "/events/{event_id}/announcements", "Post announcement", True, 201, {"message": S}, ["message"], []),
    ("post", "/events/{event_id}/registration", "Register or join waitlist", True, 201, None, [], []),
    ("delete", "/events/{event_id}/registration", "Withdraw", True, 204, None, [], []),
    ("get", "/events/{event_id}/registrations", "Participants and counts", True, 200, None, [], ["status", *PAGE]),
    ("get", "/events/{event_id}/registrations.csv", "Export CSV", True, 200, None, [], []),
    ("put", "/events/{event_id}/attendance/{user_id}", "Check a student in", True, 204, None, [], []),
]


def spec():
    paths = {}
    for method, path, summary, auth, status, fields, required, query in ROUTES:
        params = [{"name": n, "in": "path", "required": True, "schema": I}
                  for n in re.findall(r"{(\w+)}", path)]
        params += [{"name": n, "in": "query", "schema": S} for n in query]
        op = {"summary": summary, "parameters": params, "responses": {
            str(status): {"description": "Success"},
            "4XX": {"description": "Error", "content": {"application/json": {"schema": ERROR}}}}}
        if auth:
            op["security"] = [{"bearer": []}]
        if fields:
            schema = {"type": "object", "properties": fields, "additionalProperties": False}
            if required:
                schema["required"] = required
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": schema}}}
        paths.setdefault(path, {})[method] = op
    return {"openapi": "3.0.3", "info": {"title": "CampusFlow API", "version": "1.0.0"},
            "paths": paths, "components": {"securitySchemes": {
                "bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}}}
