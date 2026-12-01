import os, csv, io, json, secrets, sqlite3
from datetime import datetime, date
from functools import wraps
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, make_response
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

ROOT = Path(__file__).resolve().parent
INSTANCE = ROOT / "instance"
INSTANCE.mkdir(exist_ok=True)
DB_PATH = INSTANCE / "attendance.db"
CONFIG_PATH = INSTANCE / "private_config.json"

app = Flask(__name__)
# Keep the session-signing key stable across restarts without putting it in Git.
SESSION_KEY_FILE = INSTANCE / "session_secret.txt"
if os.environ.get("FLASK_SECRET_KEY"):
    app.secret_key = os.environ["FLASK_SECRET_KEY"]
else:
    if not SESSION_KEY_FILE.exists():
        SESSION_KEY_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    app.secret_key = SESSION_KEY_FILE.read_text(encoding="utf-8").strip()
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

def load_config():
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS admin (
            id INTEGER PRIMARY KEY CHECK(id=1),
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS school (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(school_id, name),
            FOREIGN KEY(school_id) REFERENCES school(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL,
            student_number TEXT,
            full_name TEXT NOT NULL,
            rfid_uid TEXT UNIQUE,
            created_at TEXT NOT NULL,
            FOREIGN KEY(class_id) REFERENCES classes(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            arrival_time TEXT,
            departure_time TEXT,
            status TEXT NOT NULL DEFAULT 'Present',
            UNIQUE(student_id, attendance_date),
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS device_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rfid_uid TEXT NOT NULL,
            event_time TEXT NOT NULL,
            result TEXT NOT NULL
        );
        """)
init_db()

def configured():
    return bool(load_config().get("setup_complete"))

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def api_device_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        cfg = load_config()
        supplied = request.headers.get("X-Device-Key", "")
        expected = cfg.get("device_key", "")
        if not expected or not secrets.compare_digest(supplied, expected):
            return jsonify(ok=False, error="Unauthorized device"), 401
        return fn(*args, **kwargs)
    return wrapper

@app.route("/")
def index():
    if not configured():
        return redirect(url_for("setup"))
    if not session.get("admin_id"):
        return redirect(url_for("login"))
    return redirect(url_for("dashboard"))

@app.route("/setup", methods=["GET", "POST"])
def setup():
    if configured():
        return redirect(url_for("login"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        school_name = request.form.get("school_name", "").strip()
        if len(username) < 3 or len(password) < 10 or not school_name:
            flash("Enter a school name, username (at least 3 characters) and password (at least 10 characters).", "error")
            return render_template("setup.html")
        admin_hash = generate_password_hash(password)
        device_key = secrets.token_urlsafe(32)
        with db() as con:
            con.execute("INSERT INTO admin(id, username, password_hash) VALUES(1, ?, ?)", (username, admin_hash))
            con.execute("INSERT INTO school(name, created_at) VALUES(?, ?)", (school_name, datetime.now().isoformat(timespec="seconds"),))
        cfg = load_config()
        cfg.update(setup_complete=True, device_key=device_key)
        save_config(cfg)
        session["admin_id"] = 1
        session["username"] = username
        flash("School setup completed. Save your device key somewhere private.", "success")
        return redirect(url_for("device_settings", show_key="1"))
    return render_template("setup.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if not configured():
        return redirect(url_for("setup"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with db() as con:
            admin = con.execute("SELECT * FROM admin WHERE username=?", (username,)).fetchone()
        if admin and check_password_hash(admin["password_hash"], password):
            session.clear()
            session["admin_id"] = admin["id"]
            session["username"] = admin["username"]
            return redirect(url_for("dashboard"))
        flash("Incorrect username or password.", "error")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    today = date.today().isoformat()
    with db() as con:
        school = con.execute("SELECT * FROM school ORDER BY id LIMIT 1").fetchone()
        classes = con.execute("""SELECT c.*, COUNT(s.id) AS student_count
                                 FROM classes c LEFT JOIN students s ON s.class_id=c.id
                                 GROUP BY c.id ORDER BY c.name""").fetchall()
        total = con.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        present = con.execute("SELECT COUNT(*) FROM attendance WHERE attendance_date=? AND arrival_time IS NOT NULL", (today,)).fetchone()[0]
        late = con.execute("SELECT COUNT(*) FROM attendance WHERE attendance_date=? AND status='Late'", (today,)).fetchone()[0]
        recent = con.execute("""SELECT s.full_name, c.name AS class_name, a.arrival_time, a.departure_time, a.status
                                FROM attendance a JOIN students s ON s.id=a.student_id
                                JOIN classes c ON c.id=s.class_id
                                WHERE a.attendance_date=? ORDER BY a.id DESC LIMIT 12""", (today,)).fetchall()
    return render_template("dashboard.html", school=school, classes=classes, total=total,
                           present=present, absent=max(total-present, 0), late=late, recent=recent, today=today)

@app.route("/classes", methods=["POST"])
@login_required
def add_class():
    name = request.form.get("name", "").strip()
    with db() as con:
        school = con.execute("SELECT id FROM school ORDER BY id LIMIT 1").fetchone()
        if name and school:
            try:
                con.execute("INSERT INTO classes(school_id,name,created_at) VALUES(?,?,?)",
                            (school["id"], name, datetime.now().isoformat(timespec="seconds")))
                flash("Class added.", "success")
            except sqlite3.IntegrityError:
                flash("That class already exists.", "error")
        else:
            flash("Enter a class name.", "error")
    return redirect(url_for("dashboard"))

@app.route("/classes/<int:class_id>/delete", methods=["POST"])
@login_required
def delete_class(class_id):
    with db() as con:
        con.execute("DELETE FROM classes WHERE id=?", (class_id,))
    flash("Class and its associated records deleted.", "success")
    return redirect(url_for("dashboard"))

@app.route("/classes/<int:class_id>")
@login_required
def class_detail(class_id):
    with db() as con:
        cls = con.execute("SELECT * FROM classes WHERE id=?", (class_id,)).fetchone()
        if not cls:
            flash("Class not found.", "error")
            return redirect(url_for("dashboard"))
        students = con.execute("SELECT * FROM students WHERE class_id=? ORDER BY full_name", (class_id,)).fetchall()
    return render_template("class.html", cls=cls, students=students)

@app.route("/classes/<int:class_id>/students", methods=["POST"])
@login_required
def add_student(class_id):
    number = request.form.get("student_number", "").strip()
    name = request.form.get("full_name", "").strip()
    uid = normalize_uid(request.form.get("rfid_uid", ""))
    if not name:
        flash("Student name is required.", "error")
    else:
        try:
            with db() as con:
                con.execute("INSERT INTO students(class_id,student_number,full_name,rfid_uid,created_at) VALUES(?,?,?,?,?)",
                            (class_id, number, name, uid or None, datetime.now().isoformat(timespec="seconds")))
            flash("Student added.", "success")
        except sqlite3.IntegrityError:
            flash("That RFID UID is already assigned to another student.", "error")
    return redirect(url_for("class_detail", class_id=class_id))

def normalize_uid(uid):
    return "".join(ch for ch in (uid or "").upper() if ch.isalnum())

@app.route("/classes/<int:class_id>/upload", methods=["POST"])
@login_required
def upload_students(class_id):
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".csv"):
        flash("Please upload a CSV file. Save Excel files as CSV first.", "error")
        return redirect(url_for("class_detail", class_id=class_id))
    try:
        stream = io.StringIO(file.stream.read().decode("utf-8-sig"))
        reader = csv.DictReader(stream)
        added, skipped = 0, 0
        with db() as con:
            for row in reader:
                # Accepted column names: student_number, full_name, rfid_uid
                number = (row.get("student_number") or row.get("registration_number") or row.get("id") or "").strip()
                name = (row.get("full_name") or row.get("name") or row.get("student_name") or "").strip()
                uid = normalize_uid(row.get("rfid_uid") or row.get("uid") or "")
                if not name:
                    skipped += 1
                    continue
                try:
                    con.execute("INSERT INTO students(class_id,student_number,full_name,rfid_uid,created_at) VALUES(?,?,?,?,?)",
                                (class_id, number, name, uid or None, datetime.now().isoformat(timespec="seconds")))
                    added += 1
                except sqlite3.IntegrityError:
                    skipped += 1
        flash(f"Upload finished: {added} added, {skipped} skipped.", "success")
    except Exception as exc:
        flash("Could not read CSV. Check that it is UTF-8 encoded and has a full_name column.", "error")
    return redirect(url_for("class_detail", class_id=class_id))

@app.route("/students/<int:student_id>/delete", methods=["POST"])
@login_required
def delete_student(student_id):
    with db() as con:
        row = con.execute("SELECT class_id FROM students WHERE id=?", (student_id,)).fetchone()
        if row:
            class_id = row["class_id"]
            con.execute("DELETE FROM students WHERE id=?", (student_id,))
        else:
            class_id = 0
    flash("Student deleted.", "success")
    return redirect(url_for("class_detail", class_id=class_id)) if class_id else redirect(url_for("dashboard"))

@app.route("/devices")
@login_required
def device_settings():
    cfg = load_config()
    show_key = request.args.get("show_key") == "1"
    return render_template("devices.html", show_key=show_key, device_key=cfg.get("device_key", ""))

@app.route("/devices/regenerate-key", methods=["POST"])
@login_required
def regenerate_key():
    cfg = load_config()
    cfg["device_key"] = secrets.token_urlsafe(32)
    save_config(cfg)
    flash("A new device key was generated. Update the ESP8266 firmware before scanning again.", "success")
    return redirect(url_for("device_settings", show_key="1"))

@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify(ok=True, service="J-SPARK Smart Attendance", time=datetime.now().isoformat(timespec="seconds"))

@app.route("/api/scan", methods=["POST"])
@api_device_required
def api_scan():
    data = request.get_json(silent=True) or {}
    uid = normalize_uid(data.get("uid", ""))
    if not uid:
        return jsonify(ok=False, error="Missing RFID UID"), 400
    now = datetime.now()
    today = now.date().isoformat()
    clock = now.strftime("%H:%M:%S")
    with db() as con:
        student = con.execute("""SELECT s.id,s.full_name,s.student_number,c.name AS class_name
                                 FROM students s JOIN classes c ON c.id=s.class_id WHERE s.rfid_uid=?""", (uid,)).fetchone()
        if not student:
            con.execute("INSERT INTO device_events(rfid_uid,event_time,result) VALUES(?,?,?)", (uid, now.isoformat(timespec="seconds"), "Unknown card"))
            return jsonify(ok=False, error="Unknown RFID card", uid=uid), 404
        record = con.execute("SELECT * FROM attendance WHERE student_id=? AND attendance_date=?", (student["id"], today)).fetchone()
        if not record:
            # School can adjust the late threshold in a future settings enhancement.
            status = "Late" if now.hour >= 8 else "Present"
            con.execute("INSERT INTO attendance(student_id,attendance_date,arrival_time,status) VALUES(?,?,?,?)",
                        (student["id"], today, clock, status))
            action = "arrival"
            message = "Arrival recorded"
        elif not record["departure_time"] and now.hour < 12:
            con.execute("INSERT INTO device_events(rfid_uid,event_time,result) VALUES(?,?,?)",
                        (uid, now.isoformat(timespec="seconds"), "Repeated morning scan"))
            return jsonify(ok=True, duplicate=True, action="arrival_already_recorded",
                           student=student["full_name"],
                           message="Arrival is already recorded. Departure scanning opens at 12:00.")
        elif not record["departure_time"]:
            con.execute("UPDATE attendance SET departure_time=? WHERE id=?", (clock, record["id"]))
            action = "departure"
            message = "Departure recorded"
        else:
            return jsonify(ok=True, duplicate=True, action="already_complete",
                           student=student["full_name"], message="Arrival and departure already recorded today")
        con.execute("INSERT INTO device_events(rfid_uid,event_time,result) VALUES(?,?,?)", (uid, now.isoformat(timespec="seconds"), action))
    return jsonify(ok=True, action=action, message=message, student=student["full_name"],
                   student_number=student["student_number"], class_name=student["class_name"],
                   date=today, time=clock)

@app.route("/reports")
@login_required
def reports():
    selected = request.args.get("date") or date.today().isoformat()
    with db() as con:
        rows = con.execute("""SELECT s.student_number,s.full_name,c.name AS class_name,
                              a.arrival_time,a.departure_time,a.status
                              FROM students s JOIN classes c ON c.id=s.class_id
                              LEFT JOIN attendance a ON a.student_id=s.id AND a.attendance_date=?
                              ORDER BY c.name,s.full_name""", (selected,)).fetchall()
    return render_template("reports.html", rows=rows, selected=selected)

@app.route("/reports/export.csv")
@login_required
def export_csv():
    selected = request.args.get("date") or date.today().isoformat()
    with db() as con:
        rows = con.execute("""SELECT s.student_number,s.full_name,c.name AS class_name,
                              a.arrival_time,a.departure_time,COALESCE(a.status,'Absent') AS status
                              FROM students s JOIN classes c ON c.id=s.class_id
                              LEFT JOIN attendance a ON a.student_id=s.id AND a.attendance_date=?
                              ORDER BY c.name,s.full_name""", (selected,)).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Student Number","Student Name","Class","Date","Arrival","Departure","Status"])
    for r in rows:
        writer.writerow([r["student_number"],r["full_name"],r["class_name"],selected,r["arrival_time"] or "",r["departure_time"] or "",r["status"]])
    response = make_response("\ufeff" + output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = f"attachment; filename=attendance-{selected}.csv"
    return response

@app.errorhandler(413)
def too_large(_):
    flash("File is too large. Maximum upload size is 5 MB.", "error")
    return redirect(request.referrer or url_for("dashboard"))

if __name__ == "__main__":
    # LAN mode allows an ESP8266 on the same trusted Wi-Fi to reach this computer.
    # Do not expose this development server to the public internet or port-forward it.
    app.run(host="0.0.0.0", port=5000, debug=False)
