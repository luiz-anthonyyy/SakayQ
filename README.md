# SakayQ — Your ride, your queue.

SakayQ is a Python Flask and SQLite academic web application for managing anonymous passenger queues, bus trips, and batch boarding for the Batangas City ↔ Nasugbu routes. Passengers confirm their own boarding on their phones, and staff only watch the result. It uses a FIFO Queue, Min Heap, and Greedy Algorithm. It is an **academic prototype**, not an official terminal service.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Run these commands **inside the folder containing `app.py` and `requirements.txt`**. Open http://127.0.0.1:5000. On a fresh database, the first staff account registered at `/staff/register` becomes the administrator; later registrations need approval. Set a strong `SECRET_KEY` before deployment. Change the demo terminal code `SAKAY26` in Staff Portal → Terminal Access. Using the virtual environment’s Python executable directly avoids PowerShell activation-policy problems.

## File organization

- `app.py`: documented Flask routes, SQLite models, Queue, Min Heap, Greedy, batch boarding, passenger self-confirmation, notifications, and the `icon()` helper for theme icons
- `templates/base.html`: shared site header, public navigation, and page layout
- `templates/home.html`: original-style hero and four How SakayQ Works cards
- `templates/join.html`: anonymous route-specific terminal-code registration
- `templates/queue.html`: commuter queue card, trip estimate, notifications, last-call pop-up, and boarding/away/cancel buttons
- `templates/staff.html`: staff workspace, sidebar navigation, dashboard, four staff tasks, Recent Updates, and the “Boarded without a call” list
- `templates/batch.html`: live view of who boarded and who has not, last call, and closing the batch
- `templates/accounts.html`: administrator staff approvals
- `templates/about.html`: About SakayQ and developers (placeholders)
- `static/style.css`: responsive green styling for public and staff interfaces, including the inline-SVG icon styles
- `requirements.txt`: Python packages required to run and deploy the application
- `README.md`: installation, feature, DSA, and deployment guidance


## Website features

### Commuter interface

- **Home and About:** A simple public website with horizontal navigation, project introduction, and commuter instructions.
- **Join Queue:** Choose Batangas City → Nasugbu or Nasugbu → Batangas, enter the current terminal join code, and receive an anonymous queue number. A valid registration is **Active** immediately; there is no separate initial Pending approval.
- **My Queue:** View your queue number, current status, queue position, passengers ahead, and estimated bus. Estimates do not reserve seats.
- **Notifications:** Passengers get in-page alerts (with a bell/bus/megaphone icon) when they join, when their estimated bus changes, when they move up, when their batch is called, and at last call. If the bus at the terminal is already out of reach, the alert says so (for example, “You can't make Trip 01. Your bus: Trip 02”).
- **Temporary Away and return:** Passengers can mark themselves Away and tap **I'm back** to return on their own. They keep their original queue priority. Away passengers are skipped when a batch is called.
- **Cancel trip:** A passenger can cancel at any time, including after being called. A cancelled called passenger leaves the batch so staff do not wait for them.
- **Self-confirmed boarding:** When called, the passenger boards and taps **I have boarded**. This is the boarding record; staff do not verify each person.
- **Boarding without a call:** If a bus is at the terminal and a seat is still free for the passenger's place in line, an **I have boarded** button appears even before the call. Passengers ahead in the line are counted first, so nobody skips the queue.
- **Last call:** Staff can send a last call. Passengers who have not boarded see a banner, an alert, and a full-screen pop-up.
- **Missed, cancelled, and left behind:** Passengers who did not board when the batch closes are cancelled and must register again for a new position. Left-behind passengers (bus was full) keep their original place.
- **Boarded confirmation:** The passenger sees a completed **Boarded** state with the bus they took instead of waiting instructions.

### Staff Portal

The staff interface uses a **green sidebar workspace** rather than the commuter site's simple navigation. The dashboard shows route-specific counts, Quick Actions, and Recent Updates. The **full departure list is available under Manage Buses, not on the dashboard homepage**.

- **Terminal Access:** Manage the terminal join code, registration availability, and assisted commuter registration.
- **View Waiting Line:** Review queue records and handle Away/Returned, Missed, cancellation, and other allowed queue exceptions. Staff can still confirm a return for a passenger who cannot do it on their phone.
- **Manage Buses:** View daily route-specific trips; confirm arrivals; update permitted statuses, departure times, and capacities.
- **Board Passengers:** Call a capacity-limited FIFO batch, then watch live who has boarded and who has not. Send a **last call**, then **cancel unboarded** passengers to close the batch. Passengers without a phone (assisted numbers) can be marked boarded by staff. A **Boarded without a call** list shows passengers who boarded before being called.
- **Recent Updates:** View queue, trip, and account activity. Unread entries are highlighted. Staff can mark entries as read; administrators can reset the visible feed for the day or clear it without deleting underlying audit records.
- **Manage Staff:** Administrator approval and management of staff accounts; role-based access to restricted actions.

### Daily trip generation

The application generates **32 scheduled trips per route for each operating date**, starting at **5:00 AM** and ending at **8:30 PM**, at **30-minute intervals**. These are prototype schedule entries and should not be represented as verified BSC timetables.

## Core DSA mapping

1. **FIFO Queue**: `fifo()` uses `collections.deque`, populated in priority order from eligible SQLite records for each route. Registration adds a waiting entry; cancellation and boarding remove it from the eligible waiting set. A passenger's own return (or a staff-confirmed return) restores Away to Active while retaining the original priority. A missed passenger must re-register at the tail.
2. **Min Heap**: `trip_heap()` uses `heapq.heappush` and `heapq.heappop` to insert and retrieve eligible bus events ordered by departure time and trip ID, separately for each route. Updated trips are reflected when the heap is rebuilt from the current records.
3. **Greedy**: `greedy_estimates()` provisionally assigns the earliest eligible passengers to the earliest available seats, route by route. `call_batch()` selects the earliest **Active** passengers up to the trip’s remaining capacity. `walk_on_trip()` applies the same FIFO and seat rule to let one passenger board without a call. Boarded outcomes come from passenger confirmation (or staff for assisted numbers), not from the estimate alone.

## Important limitations and safety notes

- A shared terminal join code is a **deterrent**, not proof of presence; staff should rotate it and display it physically at the terminal.
- Batch calls do **not** mean everyone boarded. Boarding is **self-reported** by the passenger, so the conductor should still watch the door. Staff close the batch by cancelling passengers who did not confirm.
- The 32 trips **per route per date** are a configured academic timetable, **not** verified official BSC schedules.
- SQLite is a local database. On Render Free, ephemeral disk storage may lose records on redeploy/restart. Configure persistent storage or a managed database before relying on production records.
- A local prototype cannot guarantee seat availability or enforce physical FIFO boarding; the conductor remains responsible.
- **Back up `sakayq.db` before replacing application versions.** This revision adds columns (`boarded_trip_id`, `boarded_at`, `walk_on`, and others) automatically on startup, but older revisions may differ. Always keep a backup.
- CSRF protection, rate limiting, robust join-code sharing controls, and production hardening remain necessary before real-world deployment.
- The first-admin registration should be controlled during deployment; don't expose an uninitialized instance publicly.

## About page guidance

Include an About SakayQ page with the project purpose, academic status, team members, and a neutral BSC context. Do **not** imply the project was built by or officially endorsed by Batman Starexpress Corp. unless permission exists.

## Render deployment

1. Push the tested source files to the GitHub repository connected to Render. Do not upload `.venv`, `.env`, secrets, or your live SQLite database.
2. In Render, configure the **Root Directory** as the folder containing `app.py` and `requirements.txt` (for the nested project ZIP, `SakayQ-main/SakayQ/SakayQ-main` relative to the repository root, if that structure is preserved).
3. Set **Build Command** to `pip install -r requirements.txt`.
4. Set **Start Command** to `gunicorn app:app`.
5. Set a strong `SECRET_KEY` in Render Environment. If using `SAKAYQ_DB_PATH`, verify that the chosen location is persistent.
6. Deploy, inspect application logs, and test the actual public and staff pages. A successful build alone does not confirm all routes work.

**If Render displays a 500 error:** Check the final traceback in Render Logs. Confirm `app.py` and `templates/staff.html` belong to the same revision, especially when the template uses `url_for('activity_action')`.

## Suggested local verification

1. Register the first staff/admin and log in.
2. Copy the terminal code from the staff portal; register a commuter in a separate browser session.
3. Select each route; confirm the queues are independent.
4. Confirm Trip 01 arrival; call a batch; have passengers tap **I have boarded**; send a last call; close the batch.
5. Test temporary Away, the passenger's own **I'm back**, cancel trip (before and after being called), and missed/rejoin.
6. With a bus arrived and seats free, confirm the passenger in turn can tap **I have boarded** without a call, and a passenger beyond the free seats cannot.
7. Confirm the notifications: estimate, “can't make Trip 01”, moved up, called, and last call.
8. Check tomorrow's trips are generated on the first request after the Philippine date changes.
9. Open the staff dashboard and confirm that the sidebar, Recent Updates, unread indicators, and read/reset actions work.
10. Verify that the dashboard has **no departure-list preview**, while Manage Buses still has the complete schedule.
11. Complete a boarding batch and confirm that a **Boarded** commuter sees the completion state, not a waiting reminder.
12. Test administrator versus regular staff permissions, and check that all four staff tasks load without a 500 error.

## Working with the project

Keep `app.py`, templates, and CSS from the **same tested revision**. Restart Flask after changing Python code, and hard-refresh the browser (`Ctrl+Shift+R`) if styling appears outdated. Before a live demo, retain a local backup of the source and database, and prepare a local run in case Render is sleeping or unavailable.

