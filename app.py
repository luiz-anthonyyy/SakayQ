"""SakayQ bus queue and boarding management system.

Passenger records and trip schedules are stored in SQLite. The queue, heap,
and seat estimates are built from those records when needed.
"""

import csv
import heapq
import io
import os
import re
import secrets
import sqlite3
from collections import deque
from datetime import datetime
from functools import wraps
from zoneinfo import ZoneInfo

from markupsafe import Markup
from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'local-demo-change-before-deploy')
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
DB_PATH = os.environ.get('SAKAYQ_DB_PATH', os.path.join(os.path.dirname(__file__), 'sakayq.db'))
TZ = ZoneInfo('Asia/Manila')
ROUTES = ('Batangas City → Nasugbu', 'Nasugbu → Batangas City')
SEATS = 45


# Theme icons (green line style, inherit text colour). Used as {{ icon('name') }}.
ICONS = {
    'megaphone': '<path d="M3 11v2a1 1 0 0 0 1 1h2l5 4V6L6 10H4a1 1 0 0 0-1 1z"/><path d="M15 9a4 4 0 0 1 0 6"/><path d="M18 6.5a8 8 0 0 1 0 11"/>',
    'check': '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 2.8 2.8L16 9.5"/>',
    'x': '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'undo': '<path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
    'bus': '<rect x="4" y="3.5" width="16" height="13" rx="2.5"/><path d="M4 10.5h16"/><path d="M8 16.5V20M16 16.5V20"/><path d="M8 13.5h.01M16 13.5h.01"/>',
    'bell': '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 21h4"/>',
    'up': '<path d="M7 17 17 7"/><path d="M8.5 7H17v8.5"/>',
    'info': '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    'walk': '<circle cx="13" cy="4.5" r="1.8"/><path d="m9 21 2.5-6-2-3 3-3 3 3h3M11.5 15l3.5 2 1 4"/>',
}


def icon(name, size=18):
    """Inline SVG icon that follows the surrounding text colour."""
    body = ICONS.get(name, ICONS['info'])
    return Markup(f'<svg class="ic" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
                  f'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
                  f'stroke-linejoin="round" aria-hidden="true">{body}</svg>')


app.jinja_env.globals['icon'] = icon


def today():
    return datetime.now(TZ).strftime('%Y-%m-%d')


def timestamp():
    return datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S.%f')


def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def log(conn, detail):
    conn.execute('INSERT INTO events(detail, created) VALUES (?,?)', (detail, timestamp()))


def add_column(conn, table, column, ddl):
    existing = {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}
    if column not in existing:
        conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}')


def notify(conn, passenger_id, kind, title, body):
    """Store a passenger notification; the My Queue page polls for new ones."""
    conn.execute('''INSERT INTO notifications(passenger_id,kind,title,body,created)
        VALUES (?,?,?,?,?)''', (passenger_id, kind, title, body, timestamp()))


def trip_label(trip):
    return f'{trip["code"]} ({trip["departure"]})'


def init_db():
    with db() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS passengers (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          token TEXT UNIQUE NOT NULL, route TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'active', joined TEXT NOT NULL,
          queue_at TEXT NOT NULL, called_batch INTEGER,
          FOREIGN KEY(called_batch) REFERENCES batches(id));
        CREATE TABLE IF NOT EXISTS trips (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          day TEXT NOT NULL, route TEXT NOT NULL, code TEXT NOT NULL,
          departure TEXT NOT NULL, capacity INTEGER NOT NULL,
          occupied INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT 'scheduled',
          UNIQUE(day, route, code));
        CREATE TABLE IF NOT EXISTS batches (
          id INTEGER PRIMARY KEY AUTOINCREMENT, trip_id INTEGER NOT NULL,
          route TEXT NOT NULL, expected INTEGER NOT NULL,
          actual INTEGER, exceptions TEXT DEFAULT '',
          status TEXT NOT NULL DEFAULT 'boarding', created TEXT NOT NULL,
          verified_by TEXT, verified_at TEXT,
          FOREIGN KEY(trip_id) REFERENCES trips(id));
        CREATE TABLE IF NOT EXISTS batch_members (
          batch_id INTEGER NOT NULL, passenger_id INTEGER NOT NULL,
          outcome TEXT NOT NULL DEFAULT 'called',
          PRIMARY KEY(batch_id, passenger_id),
          FOREIGN KEY(batch_id) REFERENCES batches(id),
          FOREIGN KEY(passenger_id) REFERENCES passengers(id));
        CREATE TABLE IF NOT EXISTS staff (
          id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'staff',
          status TEXT NOT NULL DEFAULT 'pending');
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          detail TEXT NOT NULL, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS notifications (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          passenger_id INTEGER NOT NULL, kind TEXT NOT NULL,
          title TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL,
          FOREIGN KEY(passenger_id) REFERENCES passengers(id));
        ''')
        # Lightweight migrations so existing databases keep working.
        add_column(conn, 'passengers', 'est_trip_id', 'INTEGER')
        add_column(conn, 'batch_members', 'confirmed_at', 'TEXT')
        add_column(conn, 'batches', 'last_call_at', 'TEXT')
        add_column(conn, 'passengers', 'boarded_trip_id', 'INTEGER')
        add_column(conn, 'passengers', 'boarded_at', 'TEXT')
        add_column(conn, 'passengers', 'walk_on', 'INTEGER NOT NULL DEFAULT 0')
        if 'seen' not in {r['name'] for r in conn.execute('PRAGMA table_info(notifications)')}:
            conn.execute('ALTER TABLE notifications ADD COLUMN seen INTEGER NOT NULL DEFAULT 0')
            conn.execute('UPDATE notifications SET seen=1')  # do not pop up old history
        conn.execute("INSERT OR IGNORE INTO settings VALUES ('join_code', ?)",
                     (os.environ.get('SAKAYQ_JOIN_CODE', 'SAKAY26'),))
        conn.execute("INSERT OR IGNORE INTO settings VALUES ('registration_open','1')")
        # Older databases may contain open batches from the previous version.
        conn.execute("UPDATE batches SET status='boarding' WHERE status='open'")
        ensure_daily_trips(conn)
        bootstrap_admin(conn)


def bootstrap_admin(conn):
    """Provision an initial admin or perform an explicitly requested one-time reset.

    The reset requires SAKAYQ_ADMIN_RESET=1 plus deployment environment
    credentials. Remove the reset variables after successful login.
    """
    username = os.environ.get("SAKAYQ_ADMIN_USERNAME", "").strip()
    password = os.environ.get("SAKAYQ_ADMIN_PASSWORD", "")
    reset_requested = os.environ.get("SAKAYQ_ADMIN_RESET", "") == "1"
    if not username or not password:
        if reset_requested:
            app.logger.error("Admin reset requested but credentials are missing.")
        return
    if len(username) < 3 or len(password) < 12:
        app.logger.warning("Admin setup requires a username of 3+ characters and password of 12+ characters.")
        return
    active_admin = conn.execute(
        "SELECT 1 FROM staff WHERE role='admin' AND status='active' LIMIT 1"
    ).fetchone()
    if active_admin and not reset_requested:
        app.logger.info("An active administrator already exists; bootstrap skipped.")
        return

    existing = conn.execute("SELECT id FROM staff WHERE username=?", (username,)).fetchone()
    password_hash = generate_password_hash(password)
    if existing:
        conn.execute(
            "UPDATE staff SET password_hash=?, role='admin', status='active' WHERE id=?",
            (password_hash, existing['id'])
        )
    else:
        conn.execute(
            "INSERT INTO staff(username,password_hash,role,status) VALUES (?,?,'admin','active')",
            (username, password_hash)
        )
    log(conn, "Administrator account provisioned via deployment configuration")
    app.logger.info("Administrator provisioning completed; remove admin setup environment variables after successful login.")


def ensure_daily_trips(conn, day=None):
    """Create 32 independent trips PER ROUTE for each date, without duplicates."""
    day = day or today()
    for route in ROUTES:
        for slot in range(32):
            minutes = 300 + slot * 30
            time_str = f'{minutes // 60:02d}:{minutes % 60:02d}'
            conn.execute('''INSERT OR IGNORE INTO trips
                (day,route,code,departure,capacity)
                VALUES (?,?,?,?,?)''',
                (day, route, f'Trip {slot + 1:02d}', time_str, SEATS))


@app.before_request
def prepare():
    with db() as conn:
        ensure_daily_trips(conn)


def fifo(conn, route):
    """Build the waiting line in the order passengers joined or rejoined."""
    rows = conn.execute(
        """SELECT * FROM passengers
           WHERE route = ? AND status IN ('active', 'away')
           ORDER BY queue_at, id""",
        (route,),
    ).fetchall()
    line = deque()
    for passenger in rows:
        line.append(passenger)  # Enqueue at the back of the line.
    return line


def remove_from_queue(line, passenger_id):
    """Remove a specific passenger while keeping everyone else's order."""
    remaining = deque()
    removed = None
    while line:
        passenger = line.popleft()
        if passenger['id'] == passenger_id:
            removed = passenger
        else:
            remaining.append(passenger)
    return remaining, removed


def trip_heap(conn, route):
    """List today's eligible trips in earliest-departure-first order."""
    trips = conn.execute(
        """SELECT * FROM trips
           WHERE day = ? AND route = ?
           AND status IN ('scheduled', 'delayed', 'arrived', 'boarding')""",
        (today(), route),
    ).fetchall()

    heap = []
    for trip in trips:
        # Departure is the priority. ID breaks ties between equal times.
        heapq.heappush(heap, (trip['departure'], trip['id'], dict(trip)))

    ordered_trips = []
    while heap:
        _, _, trip = heapq.heappop(heap)
        ordered_trips.append(trip)
    return ordered_trips


def reserved_seats(conn):
    """Seats already held by called passengers who have not boarded yet, per trip."""
    return {r['trip_id']: r['n'] for r in conn.execute(
        '''SELECT b.trip_id, COUNT(*) AS n FROM batch_members m
           JOIN batches b ON b.id=m.batch_id
           WHERE b.status IN ('boarding','needs_review') AND m.outcome='called'
           GROUP BY b.trip_id''')}


def walk_on_trip(conn, p):
    """Bus a passenger may board WITHOUT being called, or None.

    Needs an active passenger, a bus at the terminal, and a free seat that is
    still theirs in FIFO order (passengers ahead are counted first).
    """
    if p['status'] != 'active':
        return None
    ahead = sum(1 for q in fifo(conn, p['route'])
                if q['status'] == 'active' and (q['queue_at'], q['id']) < (p['queue_at'], p['id']))
    reserved = reserved_seats(conn)
    trips = conn.execute('''SELECT * FROM trips WHERE day=? AND route=?
        AND status IN ('arrived','boarding') ORDER BY departure, id''', (today(), p['route'])).fetchall()
    for trip in trips:
        free = trip['capacity'] - trip['occupied'] - reserved.get(trip['id'], 0)
        if free > 0 and ahead < free:
            return trip
        ahead -= max(0, free)
    return None


def greedy_estimates(conn, route):
    """Estimate buses by filling earlier departures in FIFO order.

    Estimates do not reserve seats or confirm that someone has boarded.
    """
    waiting = fifo(conn, route)
    assignments = {}
    pending = reserved_seats(conn)

    for trip in trip_heap(conn, route):
        available_seats = max(0, trip['capacity'] - trip['occupied'] - pending.get(trip['id'], 0))
        for _ in range(min(available_seats, len(waiting))):
            passenger = waiting.popleft()
            assignments[passenger['id']] = trip
        if not waiting:
            break

    return assignments


def missed_trip(conn, route, trip):
    """Earlier bus the passenger can no longer make (at the terminal, closed, or full), or None."""
    if not trip:
        return None
    earlier = conn.execute("""SELECT * FROM trips WHERE day=? AND route=? AND status<>'cancelled'
        AND (departure, id) < (?, ?) ORDER BY departure, id""",
        (today(), route, trip['departure'], trip['id'])).fetchall()

    def gone(t):
        return t['status'] in ('arrived', 'boarding', 'processed') or t['capacity'] - t['occupied'] <= 0
    for t in earlier:                       # a bus at the terminal comes first
        if t['status'] in ('arrived', 'boarding') and gone(t):
            return t
    if earlier and gone(earlier[-1]):       # otherwise the bus right before their estimate
        return earlier[-1]
    return None


def refresh_estimates(conn, route):
    """Recompute estimates and notify passengers whose estimated bus changed.

    Called after every change to the line (join, cancel, missed, batch result,
    trip edits) so people learn right away if they now make an earlier bus.
    """
    estimates = greedy_estimates(conn, route)
    for p in fifo(conn, route):
        trip = estimates.get(p['id'])
        new_id = trip['id'] if trip else 0
        old_id = p['est_trip_id']
        if old_id == new_id:
            continue
        conn.execute('UPDATE passengers SET est_trip_id=? WHERE id=?', (new_id, p['id']))
        number = f'BN-{p["id"]:03d}'
        old = conn.execute('SELECT * FROM trips WHERE id=?', (old_id,)).fetchone() if old_id else None
        if old_id is None:
            if trip:
                missed = missed_trip(conn, route, trip)
                body = (f"You can't make {trip_label(missed)}. Your bus: {trip_label(trip)}."
                        if missed else f'Estimated bus: {trip_label(trip)}.')
                notify(conn, p['id'], 'estimate', f'You are in the queue ({number})', body)
            else:
                notify(conn, p['id'], 'estimate', f'You are in the queue ({number})',
                       'No bus for your spot yet. We will alert you.')
        elif trip and (old is None or (trip['departure'], trip['id']) < (old['departure'], old['id'])):
            extra = f' instead of {trip_label(old)}' if old else ''
            notify(conn, p['id'], 'moved_up', 'You moved up the line!',
                   f'You can now make {trip_label(trip)}{extra}.')
        elif trip:
            notify(conn, p['id'], 'estimate', 'Your estimated bus changed',
                   f"You can't make {trip_label(old)} anymore. Now: {trip_label(trip)}.")
        else:
            notify(conn, p['id'], 'estimate', 'No bus available for now',
                   'Your bus is full. Stay in line; we will alert you.')


def staff_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get('staff_id'):
            flash('Please sign in to the staff portal.', 'warning')
            return redirect(url_for('staff_login'))
        with db() as conn:
            account = conn.execute('SELECT * FROM staff WHERE id=? AND status="active"',
                                   (session['staff_id'],)).fetchone()
        if not account:
            session.pop('staff_id', None)
            return redirect(url_for('staff_login'))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    @staff_required
    def wrapper(*args, **kwargs):
        if session.get('staff_role') != 'admin':
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def current_passenger(conn):
    token = session.get('passenger_token')
    return conn.execute('SELECT * FROM passengers WHERE token=?', (token,)).fetchone() if token else None


def settings(conn):
    return {r['key']: r['value'] for r in conn.execute('SELECT * FROM settings')}


def form_trip(conn):
    trip = conn.execute('SELECT * FROM trips WHERE id=? AND day=?',
                        (request.form.get('trip_id', 0), today())).fetchone()
    if not trip:
        abort(404)
    return trip


@app.get('/')
def home():
    with db() as conn:
        counts = [len(fifo(conn, route)) for route in ROUTES]
    return render_template('home.html', counts=counts)


@app.route('/join-queue', methods=['GET', 'POST'])
def join_queue():
    with db() as conn:
        config = settings(conn)
        if request.method == 'POST':
            route = request.form.get('route', '')
            code = request.form.get('join_code', '').strip()
            if route not in ROUTES or not secrets.compare_digest(code.upper(), config['join_code'].upper()):
                flash('Select a valid route and enter the current terminal join code.', 'warning')
            elif config['registration_open'] != '1':
                flash('Registration is temporarily closed.', 'warning')
            elif request.form.get('present') != 'yes':
                flash('Confirm that you are at the terminal.', 'warning')
            else:
                existing = current_passenger(conn)
                if existing and existing['status'] in ('active','away','called'):
                    flash('You already have an ongoing registration.', 'warning')
                    return redirect(url_for('my_queue'))
                token = secrets.token_urlsafe(24)
                cur = conn.execute('''INSERT INTO passengers
                    (token,route,status,joined,queue_at) VALUES (?,?,'active',?,?)''',
                    (token, route, timestamp(), timestamp()))
                session['passenger_token'] = token
                log(conn, f'BN-{cur.lastrowid:03d} joined {route}')
                refresh_estimates(conn, route)
                return redirect(url_for('my_queue'))
    return render_template('join.html', routes=ROUTES, registration_open=config['registration_open']=='1')


@app.get('/my-queue')
def my_queue():
    with db() as conn:
        p = current_passenger(conn)
        if not p:
            return redirect(url_for('join_queue'))
        queue = list(fifo(conn, p['route']))
        ids = [r['id'] for r in queue]
        position = ids.index(p['id']) + 1 if p['id'] in ids else None
        assignment = greedy_estimates(conn, p['route']).get(p['id'])
        active_trip = conn.execute('''SELECT * FROM trips WHERE day=? AND route=?
            AND status IN ('arrived','boarding')
            ORDER BY CASE status WHEN 'boarding' THEN 0 ELSE 1 END,departure LIMIT 1''',
            (today(), p['route'])).fetchone()
        batch = conn.execute('''SELECT b.*, t.code FROM batches b
            JOIN batch_members m ON m.batch_id=b.id JOIN trips t ON t.id=b.trip_id
            WHERE m.passenger_id=? ORDER BY b.id DESC LIMIT 1''', (p['id'],)).fetchone()
        member = conn.execute('''SELECT * FROM batch_members
            WHERE passenger_id=? AND batch_id=? AND outcome='called' ''',
            (p['id'], p['called_batch'])).fetchone() if p['called_batch'] else None
        notes = conn.execute('''SELECT * FROM notifications WHERE passenger_id=?
            ORDER BY id DESC LIMIT 10''', (p['id'],)).fetchall()
        last_id = notes[0]['id'] if notes else 0
        unseen = conn.execute('''SELECT * FROM notifications WHERE passenger_id=? AND seen=0
            ORDER BY id DESC LIMIT 3''', (p['id'],)).fetchall()
        walk_trip = walk_on_trip(conn, p)
        boarded_trip = conn.execute('SELECT code,departure FROM trips WHERE id=?',
                                    (p['boarded_trip_id'],)).fetchone() if p['boarded_trip_id'] else None
    return render_template('queue.html', p=p, number=f'BN-{p["id"]:03d}',
                           position=position, ahead=(position-1 if position else None),
                           total=len(queue), estimate=assignment, active_trip=active_trip, batch=batch,
                           member=member, notes=notes, last_id=last_id, unseen=unseen,
                           walk_trip=walk_trip, boarded_trip=boarded_trip,
                           missed=missed_trip(conn, p['route'], assignment) if p['status'] in ('active','away') else None)


@app.get('/my-queue/notifications')
def passenger_notifications():
    """JSON feed used by My Queue to show new notifications without a manual refresh."""
    from flask import jsonify
    with db() as conn:
        p = current_passenger(conn)
        if not p:
            abort(403)
        after = request.args.get('after', '0')
        after = int(after) if after.isdigit() else 0
        rows = conn.execute('''SELECT id,kind,title,body,created FROM notifications
            WHERE passenger_id=? AND id>? ORDER BY id''', (p['id'], after)).fetchall()
    return jsonify(status=p['status'], notifications=[dict(r) for r in rows])


@app.post('/my-queue/notifications/seen')
def notifications_seen():
    """Dismiss a pop-up notification (one id, or all when no id is sent)."""
    with db() as conn:
        p = current_passenger(conn)
        if not p:
            abort(403)
        nid = request.form.get('id', '')
        if nid.isdigit():
            conn.execute('UPDATE notifications SET seen=1 WHERE passenger_id=? AND id=?', (p['id'], int(nid)))
        else:
            conn.execute('UPDATE notifications SET seen=1 WHERE passenger_id=?', (p['id'],))
    return ('', 204)


@app.post('/my-queue/<action>')
def passenger_action(action):
    if action not in ('away', 'return', 'cancel', 'board'):
        abort(404)
    with db() as conn:
        p = current_passenger(conn)
        if not p:
            abort(403)
        number = f'BN-{p["id"]:03d}'
        note = None
        if action == 'away' and p['status'] == 'active':
            conn.execute("UPDATE passengers SET status='away' WHERE id=?", (p['id'],))
        elif action == 'return' and p['status'] == 'away':
            # The passenger keeps the original queue_at, so their place is preserved.
            conn.execute("UPDATE passengers SET status='active' WHERE id=?", (p['id'],))
            flash('Welcome back! You are active in the queue again.', 'success')
        elif action == 'cancel' and p['status'] in ('active', 'away'):
            conn.execute("UPDATE passengers SET status='cancelled' WHERE id=?", (p['id'],))
            refresh_estimates(conn, p['route'])
        elif action == 'cancel' and p['status'] == 'called' and p['called_batch']:
            # Leave the called batch so staff do not wait for someone who is not coming.
            gone = conn.execute("""UPDATE batch_members SET outcome='cancelled'
                WHERE batch_id=? AND passenger_id=? AND outcome='called'""",
                (p['called_batch'], p['id'])).rowcount
            if gone:
                conn.execute('UPDATE batches SET expected=expected-1 WHERE id=?', (p['called_batch'],))
            conn.execute("UPDATE passengers SET status='cancelled',called_batch=NULL WHERE id=?", (p['id'],))
            maybe_close_batch(conn, p['called_batch'], 'Passenger self-confirmation')
            refresh_estimates(conn, p['route'])
        elif action == 'board' and p['status'] == 'called' and p['called_batch']:
            # The passenger's own confirmation is the boarding record; no staff step needed.
            batch = load_batch(conn, p['called_batch'])
            if not batch or not settle_member(conn, batch, p['id'], 'boarded',
                                              'Passenger self-confirmation', by_staff=False):
                flash('Could not record boarding for this batch.', 'warning')
                return redirect(url_for('my_queue'))
            flash('You are marked as boarded. Have a safe trip!', 'success')
        elif action == 'board' and p['status'] == 'active':
            # Boarding without a call: allowed only for a bus at the terminal with a seat in FIFO turn.
            trip = walk_on_trip(conn, p)
            if not trip:
                flash('No bus is open for you yet. Wait for your call.', 'warning')
                return redirect(url_for('my_queue'))
            conn.execute("""UPDATE passengers SET status='boarded',walk_on=1,
                boarded_trip_id=?,boarded_at=? WHERE id=?""", (trip['id'], timestamp(), p['id']))
            conn.execute('UPDATE trips SET occupied=occupied+1 WHERE id=?', (trip['id'],))
            note = f'boarded {trip["code"]} without a call'
            full = conn.execute('SELECT capacity<=occupied AS full FROM trips WHERE id=?', (trip['id'],)).fetchone()['full']
            open_batch = conn.execute("""SELECT 1 FROM batches WHERE trip_id=?
                AND status IN ('boarding','needs_review')""", (trip['id'],)).fetchone()
            if full and not open_batch:
                conn.execute("UPDATE trips SET status='processed' WHERE id=?", (trip['id'],))
            refresh_estimates(conn, p['route'])
            flash(f'Boarding recorded on {trip["code"]}. Have a safe trip!', 'success')
        else:
            flash('That action is not available for this queue status.', 'warning')
            return redirect(url_for('my_queue'))
        if action in ('board', 'cancel'):
            conn.execute("UPDATE notifications SET seen=1 WHERE passenger_id=? AND kind IN ('called','last_call')",
                         (p['id'],))
        log(conn, f'{number}: {note or ("confirmed boarded" if action == "board" else action)}')
    return redirect(url_for('my_queue'))


@app.route('/staff/login', methods=['GET','POST'])
def staff_login():
    if request.method == 'POST':
        with db() as conn:
            user = conn.execute('SELECT * FROM staff WHERE username=?',
                                (request.form.get('username','').strip(),)).fetchone()
        if user and user['status']=='active' and check_password_hash(user['password_hash'], request.form.get('password','')):
            session['staff_id'], session['staff_role'], session['staff_name'] = user['id'], user['role'], user['username']
            return redirect(url_for('staff'))
        flash('Invalid credentials or your account is awaiting approval.', 'warning')
    return render_template('login.html')


@app.route('/staff/register', methods=['GET','POST'])
def staff_register():
    with db() as conn:
        first = conn.execute('SELECT COUNT(*) FROM staff').fetchone()[0] == 0
        if request.method == 'POST':
            username = request.form.get('username','').strip()
            password = request.form.get('password','')
            if len(username)<3 or len(password)<8:
                flash('Username must be at least 3 characters; password at least 8.', 'warning')
            elif first and not os.environ.get('ADMIN_SECURITY_KEY'):
                flash('Administrator registration is not configured. Set ADMIN_SECURITY_KEY in Render.', 'warning')
            elif first and not secrets.compare_digest(
                request.form.get('admin_security_key', ''),
                os.environ['ADMIN_SECURITY_KEY']
            ):
                flash('Invalid administrator security key.', 'warning')
            else:
                try:
                    conn.execute('INSERT INTO staff(username,password_hash,role,status) VALUES (?,?,?,?)',
                                 (username,generate_password_hash(password),'admin' if first else 'staff',
                                  'active' if first else 'pending'))
                    flash('Account created. Sign in now.' if first else 'Registration submitted for admin approval.', 'success')
                    return redirect(url_for('staff_login'))
                except sqlite3.IntegrityError:
                    flash('That username is already taken.', 'warning')
    return render_template('register.html', first=first)


# Recovery requires a configured key and the existing account password.
@app.route('/staff/recover-admin', methods=['GET', 'POST'])
def recover_admin():
    from flask import render_template_string

    recovery_key = os.environ.get('ADMIN_RECOVERY_KEY', '')
    if len(recovery_key) < 24:
        abort(404)

    with db() as conn:
        active_admin = conn.execute(
            "SELECT 1 FROM staff WHERE role='admin' AND status='active' LIMIT 1"
        ).fetchone()
        if active_admin:
            abort(404)

        if request.method == 'POST':
            supplied_key = request.form.get('recovery_key', '')
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '')
            account = conn.execute('SELECT * FROM staff WHERE username=?',
                                   (username,)).fetchone()
            valid_key = secrets.compare_digest(supplied_key, recovery_key)
            valid_password = bool(account and check_password_hash(
                account['password_hash'], password))
            if valid_key and valid_password:
                conn.execute("UPDATE staff SET role='admin', status='active' WHERE id=?",
                             (account['id'],))
                log(conn, 'Administrator recovered using existing account credentials')
                session.clear()
                flash('Administrator account activated. You can now sign in.', 'success')
                return redirect(url_for('staff_login'))
            flash('Recovery details are incorrect.', 'warning')

    return render_template_string('''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SakayQ Administrator Recovery</title>
<style>body{font-family:Arial,sans-serif;background:#f5f7f3;color:#153d30;margin:0;padding:35px 16px}
main{max-width:420px;margin:50px auto;background:white;padding:30px;border:1px solid #dce5de;border-radius:14px}
label{display:block;margin-top:16px;font-weight:600}input{box-sizing:border-box;width:100%;padding:12px;margin-top:6px;border:1px solid #c8d5cc;border-radius:7px}
button{margin-top:22px;background:#105b43;color:white;padding:13px 20px;border:0;border-radius:7px;cursor:pointer}
p{line-height:1.5}</style></head><body><main><h1>Administrator recovery</h1>
<p>Only available while no active administrator exists. Use an existing registered account.</p>
{% with messages = get_flashed_messages() %}{% for message in messages %}<p role="alert">{{ message }}</p>{% endfor %}{% endwith %}
<form method="post"><label>Existing username<input name="username" autocomplete="username" required></label>
<label>Existing account password<input type="password" name="password" autocomplete="current-password" required></label>
<label>Recovery key<input type="password" name="recovery_key" autocomplete="off" required></label>
<button type="submit">Activate administrator</button></form></main></body></html>''')


@app.post('/staff/logout')
def staff_logout():
    for key in ('staff_id','staff_role','staff_name'):
        session.pop(key,None)
    return redirect(url_for('home'))


@app.get('/staff')
@app.get('/staff/task/<task>')
@staff_required
def staff(task=None):
    allowed_tasks = {'terminal-access', 'waiting-line', 'manage-buses', 'board-passengers'}
    if task is not None and task not in allowed_tasks:
        abort(404)
    with db() as conn:
        selected = request.args.get('route',ROUTES[0]); route = selected if selected in ROUTES else ROUTES[0]
        config = settings(conn)
        stats = dict(waiting=len(fifo(conn,route)), open_batches=conn.execute(
            "SELECT COUNT(*) FROM batches WHERE route=? AND status IN ('boarding','needs_review')",(route,)).fetchone()[0],
            boarded=conn.execute('''SELECT COUNT(*) FROM passengers WHERE route=? AND status='boarded'
                AND substr(joined,1,10)=?''',(route,today())).fetchone()[0])
        trips = conn.execute('SELECT * FROM trips WHERE day=? AND route=? ORDER BY departure',
                             (today(),route)).fetchall()
        passengers = list(fifo(conn,route))
        estimates = greedy_estimates(conn,route)
        walk_ons = conn.execute('''SELECT p.id,p.boarded_at,t.code FROM passengers p
            JOIN trips t ON t.id=p.boarded_trip_id
            WHERE p.walk_on=1 AND p.route=? AND t.day=? ORDER BY p.boarded_at DESC LIMIT 20''',
            (route,today())).fetchall()
        batches = conn.execute('''SELECT b.*,t.code,
            (SELECT COUNT(*) FROM batch_members m WHERE m.batch_id=b.id
               AND m.outcome='boarded') AS confirmed
            FROM batches b JOIN trips t ON t.id=b.trip_id
            WHERE b.route=? ORDER BY b.id DESC LIMIT 25''',(route,)).fetchall()
        # Activity visibility is shared; read state belongs to each staff account.
        global_cutoff = int(config.get('activity_global_cutoff', '0'))
        day_cutoff = config.get('activity_day_cutoff', '')
        seen_key = f"activity_seen_staff_{session['staff_id']}"
        last_seen_id = int(config.get(seen_key, '0'))
        events = conn.execute(
            '''SELECT * FROM events
               WHERE id > ? AND (? = '' OR substr(created,1,10) >= ?)
               ORDER BY id DESC LIMIT 15''',
            (global_cutoff, day_cutoff, day_cutoff)
        ).fetchall()
        unread_count = sum(e['id'] > last_seen_id for e in events)
    return render_template('staff.html',routes=ROUTES,route=route,stats=stats,config=config,
                           trips=trips,passengers=passengers,estimates=estimates,
                           batches=batches,events=events,selected_task=task,walk_ons=walk_ons,
                           unread_count=unread_count,last_seen_id=last_seen_id)



@app.post('/staff/activity')
@staff_required
def activity_action():
    """Manage the activity feed without deleting the audit trail."""
    action = request.form.get('action', '')
    if action not in ('mark_read', 'reset_day', 'reset_all'):
        abort(400)

    with db() as conn:
        account = conn.execute(
            "SELECT role FROM staff WHERE id=? AND status='active'",
            (session['staff_id'],)
        ).fetchone()
        if not account:
            abort(403)
        if action != 'mark_read' and account['role'] != 'admin':
            abort(403)

        newest_id = conn.execute(
            'SELECT COALESCE(MAX(id),0) FROM events'
        ).fetchone()[0]

        if action == 'mark_read':
            key = f"activity_seen_staff_{session['staff_id']}"
            value = str(newest_id)
            message = 'Recent updates marked as read.'
        elif action == 'reset_day':
            key = 'activity_day_cutoff'
            value = today()
            message = 'Updates from previous days are now hidden.'
        else:
            key = 'activity_global_cutoff'
            value = str(newest_id)
            message = 'Visible activity history cleared. Audit records were kept.'

        conn.execute(
            'INSERT INTO settings(key,value) VALUES (?,?) '
            'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            (key, value)
        )
    flash(message, 'success')
    return redirect(url_for('staff'))


@app.post('/staff/code')
@staff_required
def update_code():
    action = request.form.get('action')
    with db() as conn:
        if action in ('rotate', 'custom'):
            if action == 'rotate':
                code = secrets.token_hex(3).upper()
            else:
                code = request.form.get('join_code', '').strip().upper()
                if not re.fullmatch(r'[A-Z0-9]{6}', code):
                    flash('Join code must contain exactly 6 letters or numbers.', 'warning')
                    return redirect(url_for('staff', task='terminal-access'))
            conn.execute("UPDATE settings SET value=? WHERE key='join_code'", (code,))
            log(conn, 'Terminal join code ' + ('generated' if action == 'rotate' else 'customized'))
            flash('Terminal join code updated successfully.', 'success')
        elif action in ('open','close'):
            conn.execute("UPDATE settings SET value=? WHERE key='registration_open'",
                         ('1' if action=='open' else '0',))
            log(conn,f'Registration {action}')
        else:
            abort(400)
    return redirect(url_for('staff',task='terminal-access'))


@app.post('/staff/assist')
@staff_required
def assist():
    route = request.form.get('route')
    if route not in ROUTES:
        abort(400)
    with db() as conn:
        cur = conn.execute('''INSERT INTO passengers(token,route,status,joined,queue_at)
            VALUES (?,?,'active',?,?)''',(secrets.token_urlsafe(24),route,timestamp(),timestamp()))
        log(conn,f'Assisted registration: BN-{cur.lastrowid:03d} ({route})')
        refresh_estimates(conn, route)
        flash(f'Assisted queue number: BN-{cur.lastrowid:03d}. Give this number to the passenger.', 'success')
    return redirect(url_for('staff',task='terminal-access',route=route))


@app.post('/staff/trip/<int:trip_id>')
@staff_required
def change_trip(trip_id):
    allowed = {'scheduled': {'arrived', 'delayed', 'cancelled'},
               'delayed': {'arrived', 'cancelled'},
               'arrived': {'boarding', 'delayed', 'cancelled'},
               'boarding': set(), 'processed': set(), 'cancelled': set()}
    with db() as conn:
        trip = conn.execute('SELECT * FROM trips WHERE id=? AND day=?',
                            (trip_id, today())).fetchone()
        if not trip:
            abort(404)
        action = request.form.get('action', 'status')
        unresolved = conn.execute('''SELECT 1 FROM batches WHERE trip_id=?
            AND status IN ('boarding','needs_review') LIMIT 1''', (trip_id,)).fetchone()
        if action == 'edit':
            departure = request.form.get('departure', '').strip()
            capacity_text = request.form.get('capacity', '').strip()
            try:
                datetime.strptime(departure, '%H:%M')
                valid_time = len(departure) == 5
                capacity = int(capacity_text)
            except ValueError:
                valid_time, capacity = False, 0
            conflict = conn.execute('''SELECT 1 FROM trips WHERE day=? AND route=?
                AND departure=? AND id<>? LIMIT 1''',
                (trip['day'], trip['route'], departure, trip_id)).fetchone()
            if trip['status'] in ('processed', 'cancelled') or unresolved:
                flash('Resolve boarding first. Completed or cancelled trips cannot be edited.', 'warning')
            elif not valid_time or capacity <= 0:
                flash('Enter a valid 24-hour departure time and positive seat capacity.', 'warning')
            elif conflict:
                flash('Another trip on this route already uses that departure time.', 'warning')
            elif capacity < trip['occupied']:
                flash('Capacity cannot be below the recorded occupied seats.', 'warning')
            else:
                conn.execute('UPDATE trips SET departure=?,capacity=? WHERE id=?',
                             (departure, capacity, trip_id))
                log(conn, f'{trip["code"]} schedule updated: {departure}, {capacity} seats')
                refresh_estimates(conn, trip['route'])
                flash('Trip schedule updated. Estimates will use the revised trip details.', 'success')
        elif action == 'status':
            new = request.form.get('status')
            if unresolved or new not in allowed.get(trip['status'], set()):
                flash('Invalid bus status change or unresolved boarding batch.', 'warning')
            else:
                conn.execute('UPDATE trips SET status=? WHERE id=?', (new, trip_id))
                log(conn, f'{trip["code"]} ({trip["route"]}): {new}')
                refresh_estimates(conn, trip['route'])
                flash('Trip status updated.', 'success')
        else:
            abort(400)
    return redirect(url_for('staff', task='manage-buses', route=trip['route']))


@app.post('/staff/passenger/<int:pid>/<action>')
@staff_required
def staff_passenger(pid,action):
    with db() as conn:
        p = conn.execute('SELECT * FROM passengers WHERE id=?',(pid,)).fetchone()
        if not p:
            abort(404)
        if action=='return' and p['status']=='away':
            conn.execute("UPDATE passengers SET status='active' WHERE id=?",(pid,))
        elif action=='missed' and p['status'] in ('active','away'):
            # The old queue number ends here. Rejoining creates a new registration.
            conn.execute("UPDATE passengers SET status='missed' WHERE id=?", (pid,))
        elif action=='cancel' and p['status'] in ('active','away'):
            conn.execute("UPDATE passengers SET status='cancelled' WHERE id=?",(pid,))
        else:
            abort(400)
        if action == 'return':
            notify(conn, pid, 'info', 'Return confirmed', 'Your place in line is kept.')
        elif action in ('missed', 'cancel'):
            notify(conn, pid, 'info', 'Queue number cancelled',
                   'Staff removed this number. Join again for a new one.')
        refresh_estimates(conn, p['route'])
        log(conn,f'BN-{pid:03d}: {action} by staff')
    return redirect(url_for('staff',task='waiting-line',route=p['route']))


@app.post('/staff/batch/call')
@staff_required
def call_batch():
    with db() as conn:
        trip = form_trip(conn)
        if trip['status'] not in ('arrived','boarding'):
            flash('Confirm bus arrival before calling a batch.', 'warning')
            return redirect(url_for('staff',task='board-passengers',route=trip['route']))
        if conn.execute("SELECT id FROM batches WHERE trip_id=? AND status IN ('boarding','needs_review')",(trip['id'],)).fetchone():
            flash('Reconcile the existing boarding batch first.', 'warning')
            return redirect(url_for('staff',task='board-passengers',route=trip['route']))
        seats = max(0,trip['capacity']-trip['occupied'])
        if seats==0:
            flash('No recorded seats remain on this trip.', 'warning')
            return redirect(url_for('staff',task='board-passengers',route=trip['route']))
        # Call passengers from the front; skip those marked away.
        selected = []
        for passenger in fifo(conn, trip['route']):
            if passenger['status'] == 'active':
                selected.append(passenger)
            if len(selected) == seats:
                break
        if not selected:
            flash('No active passengers to call for this route.', 'warning')
            return redirect(url_for('staff',task='board-passengers',route=trip['route']))
        cur = conn.execute('''INSERT INTO batches(trip_id,route,expected,status,created)
            VALUES (?,?,?,'boarding',?)''',(trip['id'],trip['route'],len(selected),timestamp()))
        for p in selected:
            conn.execute('INSERT INTO batch_members(batch_id,passenger_id) VALUES (?,?)',
                         (cur.lastrowid,p['id']))
            conn.execute("UPDATE passengers SET status='called',called_batch=? WHERE id=?",
                         (cur.lastrowid,p['id']))
            notify(conn, p['id'], 'called', 'Your batch is called!',
                   f'Board {trip_label(trip)} now, then tap "I have boarded".')
        conn.execute("UPDATE trips SET status='boarding' WHERE id=?",(trip['id'],))
        log(conn,f'Batch {cur.lastrowid} called: {len(selected)} passengers for {trip["code"]}')
        refresh_estimates(conn, trip['route'])
        return redirect(url_for('review_batch',batch_id=cur.lastrowid))


def load_batch(conn, batch_id):
    return conn.execute('''SELECT b.*,t.code,t.capacity,t.occupied FROM batches b
        JOIN trips t ON t.id=b.trip_id WHERE b.id=?''', (batch_id,)).fetchone()


def batch_members(conn, batch_id):
    """Members still in the batch (passengers who cancelled are excluded)."""
    return conn.execute('''SELECT p.id,p.status,m.outcome,m.confirmed_at FROM batch_members m
        JOIN passengers p ON p.id=m.passenger_id
        WHERE m.batch_id=? AND m.outcome<>'cancelled'
        ORDER BY p.queue_at,p.id''', (batch_id,)).fetchall()


def maybe_close_batch(conn, batch_id, actor):
    """Track boarded count; close the batch once nobody is left in 'called'."""
    batch = load_batch(conn, batch_id)
    if not batch or batch['status'] not in ('boarding', 'needs_review'):
        return False
    counts = {r['outcome']: r['n'] for r in conn.execute(
        'SELECT outcome, COUNT(*) AS n FROM batch_members WHERE batch_id=? GROUP BY outcome', (batch_id,))}
    boarded = counts.get('boarded', 0)
    conn.execute('UPDATE batches SET actual=? WHERE id=?', (boarded, batch_id))
    if counts.get('called', 0):
        return False
    conn.execute("""UPDATE batches SET status='verified',verified_by=?,verified_at=? WHERE id=?""",
                 (actor, timestamp(), batch_id))
    conn.execute("UPDATE trips SET status='processed' WHERE id=?", (batch['trip_id'],))
    log(conn, f'Batch {batch_id} closed: {boarded}/{batch["expected"]} boarded')
    refresh_estimates(conn, batch['route'])
    return True


def settle_member(conn, batch, pid, outcome, actor, by_staff=True):
    """Record one called passenger as boarded, missed (cancelled) or left behind."""
    member = conn.execute("""SELECT 1 FROM batch_members
        WHERE batch_id=? AND passenger_id=? AND outcome='called'""", (batch['id'], pid)).fetchone()
    if not member or batch['status'] not in ('boarding', 'needs_review'):
        return False
    conn.execute('UPDATE batch_members SET outcome=?,confirmed_at=COALESCE(confirmed_at,?) '
                 'WHERE batch_id=? AND passenger_id=?', (outcome, timestamp(), batch['id'], pid))
    if outcome == 'boarded':
        conn.execute("UPDATE passengers SET status='boarded',called_batch=NULL,boarded_trip_id=?,boarded_at=? WHERE id=?",
                     (batch['trip_id'], timestamp(), pid))
        conn.execute('UPDATE trips SET occupied=occupied+1 WHERE id=?', (batch['trip_id'],))
        if by_staff:
            notify(conn, pid, 'info', 'Boarding recorded', 'Staff marked you as boarded.')
    elif outcome == 'missed':
        conn.execute("UPDATE passengers SET status='missed',called_batch=NULL WHERE id=?", (pid,))
        notify(conn, pid, 'info', 'Queue number cancelled',
               'You did not board in time. Join again for a new number.')
    else:
        # Present but unable to board: keep the original queue timestamp.
        conn.execute("UPDATE passengers SET status='active',called_batch=NULL WHERE id=?", (pid,))
        notify(conn, pid, 'info', 'Kept in line',
               'The bus was full. Your place is kept.')
    log(conn, f'BN-{pid:03d}: {outcome} in batch {batch["id"]}')
    maybe_close_batch(conn, batch['id'], actor)
    return True


@app.get('/staff/batch/<int:batch_id>')
@staff_required
def review_batch(batch_id):
    """Live view of who boarded (passenger-confirmed) and who has not."""
    with db() as conn:
        batch = load_batch(conn, batch_id)
        if not batch:
            abort(404)
        members = batch_members(conn, batch_id)
        cancelled = conn.execute("""SELECT passenger_id FROM batch_members
            WHERE batch_id=? AND outcome='cancelled' ORDER BY passenger_id""", (batch_id,)).fetchall()
    boarded = sum(1 for m in members if m['outcome'] == 'boarded')
    waiting = sum(1 for m in members if m['outcome'] == 'called')
    return render_template('batch.html', batch=batch, members=members,
                           boarded=boarded, waiting=waiting, cancelled=cancelled)


@app.post('/staff/batch/<int:batch_id>/member/<int:pid>/<outcome>')
@staff_required
def batch_member_action(batch_id, pid, outcome):
    """Fallback for passengers who cannot confirm themselves (e.g. assisted numbers)."""
    if outcome not in ('boarded', 'missed', 'left_behind'):
        abort(404)
    with db() as conn:
        batch = load_batch(conn, batch_id)
        if not batch:
            abort(404)
        if not settle_member(conn, batch, pid, outcome, session['staff_name']):
            flash('That passenger is no longer waiting in this batch.', 'warning')
    return redirect(url_for('review_batch', batch_id=batch_id))


@app.post('/staff/batch/<int:batch_id>/finalize')
@staff_required
def finalize_batch(batch_id):
    """Passengers confirm boarding themselves; staff cancel everyone who did not."""
    with db() as conn:
        batch = load_batch(conn, batch_id)
        if not batch:
            abort(404)
        if batch['status'] not in ('boarding', 'needs_review'):
            abort(400)
        cancelled = 0
        for m in batch_members(conn, batch_id):
            if m['outcome'] == 'called':
                cancelled += settle_member(conn, batch, m['id'], 'missed', session['staff_name'])
        maybe_close_batch(conn, batch_id, session['staff_name'])
        flash(f'Batch closed. {cancelled} passenger(s) who did not board were cancelled.', 'success')
        route = batch['route']
    return redirect(url_for('staff', task='board-passengers', route=route))


@app.post('/staff/batch/<int:batch_id>/last-call')
@staff_required
def last_call(batch_id):
    """Announce the last call to every called passenger who has not boarded yet."""
    with db() as conn:
        batch = load_batch(conn, batch_id)
        if not batch:
            abort(404)
        if batch['status'] not in ('boarding', 'needs_review'):
            flash('Last call is only available for batches still boarding.', 'warning')
        else:
            pending = [m for m in batch_members(conn, batch_id) if m['outcome'] == 'called']
            conn.execute('UPDATE batches SET last_call_at=? WHERE id=?', (timestamp(), batch_id))
            for m in pending:
                notify(conn, m['id'], 'last_call', 'LAST CALL for boarding',
                       f'{batch["code"]} is leaving. Board now or your number is cancelled.')
            log(conn, f'Batch {batch_id} last call announced ({len(pending)} not yet boarded)')
            flash(f'Last call sent to {len(pending)} passenger(s) who have not boarded.', 'success')
    if request.form.get('back') == 'board':
        return redirect(url_for('staff', task='board-passengers', route=batch['route']))
    return redirect(url_for('review_batch', batch_id=batch_id))


@app.get('/staff/batch/<int:batch_id>/status')
@staff_required
def batch_status(batch_id):
    """Live boarding state for the batch page."""
    from flask import jsonify
    with db() as conn:
        batch = load_batch(conn, batch_id)
        if not batch:
            abort(404)
        members = batch_members(conn, batch_id)
    return jsonify(status=batch['status'], expected=batch['expected'],
                   members=[{'id': m['id'], 'outcome': m['outcome']} for m in members])


@app.get('/staff/accounts')
@admin_required
def accounts():
    with db() as conn:
        users = conn.execute('SELECT id,username,role,status FROM staff ORDER BY id').fetchall()
    return render_template('accounts.html',users=users)


@app.post('/staff/accounts/<int:uid>/<action>')
@admin_required
def account_action(uid,action):
    if action not in ('approve','reject'):
        abort(404)
    with db() as conn:
        target = conn.execute('SELECT * FROM staff WHERE id=?',(uid,)).fetchone()
        if not target or target['role']=='admin':
            abort(400)
        conn.execute('UPDATE staff SET status=? WHERE id=?',
                     ('active' if action=='approve' else 'rejected',uid))
    return redirect(url_for('accounts'))


@app.get('/staff/export')
@staff_required
def export_records():
    with db() as conn:
        records = conn.execute('''SELECT b.id,t.day,t.route,t.code,b.expected,b.actual,
            b.status,b.exceptions,b.verified_by,b.created FROM batches b
            JOIN trips t ON t.id=b.trip_id ORDER BY b.id DESC''').fetchall()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(['Batch ID','Date','Route','Trip','Expected','Actual','Status','Exceptions','Verified by','Created'])
    for row in records:
        writer.writerow(list(row))
    return Response(buffer.getvalue(),mimetype='text/csv',headers={
        'Content-Disposition':'attachment; filename=sakayq_boarding_records.csv'})


@app.get('/about')
def about():
    return render_template('about.html')


if __name__=='__main__':
    init_db()
    app.run(debug=os.environ.get('FLASK_DEBUG')=='1')
else:
    init_db()
