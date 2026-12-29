# CampusFlow API

Backend for campus events at VIT: students discover, save and register; organizers publish,
manage registrations and check people in, without group-chat posters or spreadsheets.

## Stack
- **Python 3.12 + Flask**: small and readable, little framework magic to explain.
- **SQLite** (stdlib, WAL mode): no database server; transactions make seat allocation safe.
- **PyJWT + Werkzeug**: stateless auth and salted password hashing.
- **unittest**: no extra test dependency.

## Run locally
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
python seed.py                      # optional demo data
flask --app campusflow run          # http://127.0.0.1:5000
```
Without seed data, create the first admin with `flask --app campusflow create-admin you@vit.ac.in`.
Migrations in `migrations/` are applied automatically at startup.

- Swagger UI: `/docs` (loads its assets from a CDN). Raw spec: `/openapi.json`.
- Tests: `python -m unittest -v`
- Docker: `docker build -t campusflow . && docker run -p 8000:8000 -e SECRET_KEY=... -v cfdata:/data campusflow`

## Environment variables
| Name | Required | Default | Meaning |
|---|---|---|---|
| `SECRET_KEY` | yes | none | JWT signing key, at least 32 characters |
| `DATABASE_PATH` | no | `campusflow.db` | SQLite file |
| `ALLOWED_EMAIL_DOMAINS` | no | `vitstudent.ac.in,vit.ac.in` | Sign-up domains; empty allows any |
| `TOKEN_TTL_HOURS` | no | `24` | Token lifetime |

`.env.example` lists them; the app reads the process environment (export them yourself).

## Try the story
Demo password for all seeded accounts: `demo-password` (local use only).
```bash
B=http://127.0.0.1:5000
TOKEN=$(curl -s $B/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"harshil@vitstudent.ac.in","password":"demo-password"}' \
  | python -c "import sys,json; print(json.load(sys.stdin)['token'])")
curl "$B/events?category=workshop"
curl -X PUT  $B/events/1/save -H "Authorization: Bearer $TOKEN"
curl -X POST $B/events/1/registration -H "Authorization: Bearer $TOKEN"
```
Log in as `aiden@vitstudent.ac.in` and call `GET /events/1/registrations` to see Harshil.

## Deployment
Not deployed. Any host that runs the Dockerfile works, but it needs a **persistent volume**
at `/data`, or the database is lost on redeploy. Create the admin with the CLI inside the
container. Do not run `seed.py` on a public instance.
