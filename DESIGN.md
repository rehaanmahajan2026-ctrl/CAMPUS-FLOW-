# Design

## Problems and answers
| Problem | Answer |
|---|---|
| Announcements scattered across WhatsApp | One searchable event list, plus `/me/updates` for saved and registered events |
| Venue or time changes get missed | Editing a published event posts an announcement automatically |
| Spreadsheets drift out of date | Live counts, participant list, check-in, CSV export |
| Popular workshops overfill | Capacity enforced in a write transaction, FIFO waitlist with auto-promotion |
| Half-written events leak | Drafts are invisible to non-organizers |
| Students double-book | Registration response lists `clashes_with` |
| Organizer leaves or is busy | A club can have several organizers |

## Architecture
One Flask app, one SQLite file. Modules: `auth`, `clubs`, `events`, `registrations`
(blueprints), `db` (connections, transactions, migrations), `util` (validation, errors),
`openapi`. Handlers use SQL directly; an ORM or service layer would add little at this size.

## Database
```
users ──< club_organizers >── clubs ──< events ──< announcements
users ──< saved_events >── events
users ──< registrations >── events     (unique per user and event)
```
- `events.status`: `draft -> published -> cancelled`. Drafts may be deleted; published events
  are cancelled, so registrants keep the history. "Finished" is derived from `ends_at`.
- `registrations.status`: `confirmed | waitlisted | cancelled`. Re-registering reuses the row
  and joins the back of the queue. `attended_at` records check-in.
- Times are fixed-width UTC strings, so string order is time order. Input needs an offset.
- Seat counts are computed, not stored, so they cannot drift.
- Foreign keys, `CHECK` and `UNIQUE` constraints back up the application checks.

## API
Full schemas are at `/openapi.json`.
- **Account:** `POST /auth/register`, `POST /auth/login`, `GET /me`
- **Student:** `GET /events`, `GET /events/{id}`, `PUT|DELETE .../save`,
  `POST|DELETE .../registration`, `GET /me/saved|registrations|updates`
- **Organizer:** `GET|POST /clubs/{id}/events`, `PATCH|DELETE /events/{id}`,
  `POST .../publish|cancel|announcements`, `GET .../registrations[.csv]`,
  `PUT .../attendance/{user_id}`
- **Admin:** `POST /clubs`, `POST|DELETE /clubs/{id}/organizers`

Errors are `{"error":{"code","message"}}`. Lists are paginated with `page` and `page_size`.

## Key decisions
1. **Organizer is a per-club role given by an admin.** Self-service would let anyone publish
   as any chapter.
2. **`BEGIN IMMEDIATE` around check-then-write.** The last seat cannot be sold twice, even
   across processes. Tested with 12 simultaneous requests for 3 seats.
3. **SQLite.** Enough for one campus and trivial to run. It allows one writer at a time and
   one host. Move to PostgreSQL (`SELECT ... FOR UPDATE` on the event row) to scale out.
4. **Waitlist instead of rejection**, so withdrawn seats are reused without manual work.
5. **Clashes warn, not block.** The student decides.
6. **CSV cells are escaped** against spreadsheet formula injection.

## Assumptions
- Free events, individual registration (no teams or payments).
- One college; sign-up limited to VIT domains.
- Capacity cannot drop below confirmed seats. No withdrawal after an event starts.
- Check-in opens one hour before start.

## Known limitations and next steps
- **Email is not verified**, so the domain check does not prove identity. An admin should
  confirm the person before appointing them. Verification is the first thing to add.
- No login rate limiting, password reset or token revocation.
- Updates are pulled; no email or push. Promotion from the waitlist sends no notice (it shows
  in `/me/registrations`).
- No audit log, event images, team registration or QR check-in.
- Before a large public event, add rate limiting and load-test registration.
