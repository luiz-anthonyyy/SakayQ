# Revision summary

## Latest: passenger self-service boarding

### Passengers
- Cancel trip at any time, including after being called (a cancelled called passenger leaves the batch)
- Mark themselves away and tap **I'm back** to return, keeping their place
- Confirm boarding themselves with **I have boarded** instead of waiting for staff to verify
- Board without being called when a bus is at the terminal and a seat is free for their place in line (FIFO is respected)
- Notifications for estimated bus, moving up, being called, and last call, including “You can't make Trip 01. Your bus: Trip 02.”
- Last-call banner, alert and full-screen pop-up
- Boarded ticket shows which bus the passenger took

### Staff
- Board Passengers now shows live who boarded and who did not, instead of recording counts and exceptions
- **Last call** button and **Cancel unboarded & close batch** replace count reconciliation and Needs Review
- Staff can still mark assisted (no-phone) passengers as boarded
- New “Boarded without a call” list

### Look and feel
- Emojis replaced by inline SVG icons in the green theme (`icon()` helper in `app.py`)
- Shorter notification text

### Technical
- New `passengers` columns `boarded_trip_id`, `boarded_at`, `walk_on` are added automatically on startup
- New helpers: `reserved_seats()`, `walk_on_trip()`, `missed_trip()`
- Estimates now subtract seats held by called passengers

---

## Earlier revision

## Based on the batch-demo screenshots

- Anonymous commuter registration using route and terminal join code
- Two separate FIFO queues: Batangas City → Nasugbu and Nasugbu → Batangas City
- One active queue registration per browser session
- Commuter queue card, estimated trip, current arrived/boarding bus, Away and Cancel actions
- 32 trips per route per Philippine date, 05:00–20:30 in 30-minute increments
- Staff terminal code rotation and registration closure
- Assisted registration for passengers without a phone
- FIFO batch calls, record export (count reconciliation was replaced by passenger self-confirmation in the latest revision)
- Admin-approved staff accounts

## Preserved visual references

- Original bus logo and green/white/mint palette
- Four-card “How SakayQ Works” homepage section
- Four-card “Choose a task” staff dashboard
- Minimalist underline navigation
- First-visit logo intro, once per tab session

## Documentation conventions

`app.py` uses numbered sections, descriptive function names, and DSA docstrings. HTML templates use section comments. `static/style.css` includes labeled sections. See README for the DSA mapping and limitations.

## Differences from the old application

This is a separate rewrite, **not** an in-place patch. Its SQLite tables and route model are different. Start with a fresh test database; do not copy an existing `sakayq.db` into this version without a planned migration.

## Known limitations

- No CSRF or rate limiting yet; not hardened for public real-world operations
- Shared join code cannot verify physical location or prevent cross-device duplicates
- Boarding is self-reported by the passenger, so the conductor should still watch the door
- Staff-first-admin setup must be secured before exposing an uninitialized deployment
- Render Free ephemeral filesystem is not durable storage
