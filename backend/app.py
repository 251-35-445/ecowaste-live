import uuid
from werkzeug.utils import secure_filename
from flask import current_app
import os
from flask import session
from pathlib import Path
from getpass import getpass
from flask import redirect
from flask import Flask, jsonify, request, send_from_directory
import pymysql
from backend.ecowaste_marketplace import marketplace_bp, init_marketplace
from apscheduler.schedulers.background import BackgroundScheduler
from werkzeug.security import generate_password_hash
app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("ECOWASTE_SECRET_KEY")

if not app.config["SECRET_KEY"]:
    if os.getenv("DB_HOST"):
        raise RuntimeError("ECOWASTE_SECRET_KEY is required")
    app.config["SECRET_KEY"] = os.urandom(32)

app.config["SESSION_COOKIE_SECURE"] = bool(os.getenv("DB_HOST"))
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# MySQL password
DB_PASSWORD = os.getenv("DB_PASSWORD")

if DB_PASSWORD is None:
    if os.getenv("DB_HOST"):
        raise RuntimeError("DB_PASSWORD is required")
    DB_PASSWORD = getpass("Enter MySQL password: ")


# Database connection
def get_db_connection():
    config = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "user": os.getenv("DB_USER", "root"),
        "password": DB_PASSWORD,
        "database": os.getenv("DB_NAME", "ecowaste_db"),
        "cursorclass": pymysql.cursors.DictCursor
    }

    if os.getenv("DB_HOST"):
        config["ssl"] = {
            "ca": os.environ["DB_SSL_CA"],
            "check_hostname": True
        }

    return pymysql.connect(**config)
init_marketplace(get_db_connection)
app.register_blueprint(marketplace_bp)

# Home
@app.route("/")
@app.route("/index.html")
def home():
    home_folder = Path(__file__).resolve().parent.parent

    return send_from_directory(
        str(home_folder),
        "index.html"
    )
# Serve CSS files
@app.route("/css/<path:filename>")
def serve_css(filename):
    folder = Path(__file__).resolve().parent.parent / "css"
    return send_from_directory(str(folder), filename)


# Serve JavaScript files
@app.route("/js/<path:filename>")
def serve_js(filename):
    folder = Path(__file__).resolve().parent.parent / "js"
    return send_from_directory(str(folder), filename)


# Backend status
@app.route("/api/status")
def status():
    return jsonify({
        "project": "EcoWaste",
        "backend": "Flask",
        "status": "running"
    })


# Database connection test
@app.route("/api/db-test")
def test_database():
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS total_bins FROM smart_bins"
            )
            result = cursor.fetchone()

        return jsonify({
            "status": "success",
            "message": "MySQL Connected Successfully!",
            "database": "ecowaste_db",
            "total_smart_bins": result["total_bins"]
        })

    except pymysql.MySQLError as error:
        print("MySQL Error:", error)

        return jsonify({
            "status": "error",
            "message": "Database connection failed"
        }), 500

    finally:
        if connection:
            connection.close()
# Automatic Smart Bin Sensor Simulator
def update_sensor_readings():
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE smart_bins
                SET last_simulated_at = NOW()
                WHERE last_simulated_at IS NULL
            """)

            cursor.execute("""
                SELECT id, bin_code, fill_level
                FROM smart_bins
                WHERE last_simulated_at <=
                    DATE_SUB(NOW(), INTERVAL 4 HOUR)
                FOR UPDATE
            """)

            due_bins = cursor.fetchall()

            for bin in due_bins:

                cursor.execute("""
                    SELECT CASE
                        WHEN HOUR(NOW()) BETWEEN 8 AND 17
                        THEN 1.5
                        WHEN HOUR(NOW()) BETWEEN 18 AND 21
                        THEN 1.0
                        ELSE 0.5
                    END AS time_factor
                """)

                time_factor = float(
                    cursor.fetchone()["time_factor"]
                )

                growth_rates = {
                    "BIN-001": 8,
                    "BIN-002": 6,
                    "BIN-003": 4,
                    "BIN-004": 3,
                    "BIN-005": 2,
                    "BIN-006": 5
                }

                base_growth = growth_rates.get(
                    bin["bin_code"], 3
                )

                increase = max(
                    1, round(base_growth * time_factor)
                )

                new_level = min(
                    100, bin["fill_level"] + increase
                )

                cursor.execute("""
                    UPDATE smart_bins
                    SET fill_level = %s,
                        last_simulated_at = NOW()
                    WHERE id = %s
                """, (new_level, bin["id"]))

                cursor.execute("""
                    INSERT INTO sensor_readings
                    (bin_id, fill_level, recorded_at)
                    VALUES (%s, %s, NOW())
                """, (bin["id"], new_level))

            connection.commit()

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("Sensor Simulator Error:", error)

    finally:
        if connection:
            connection.close()
# Start Automatic Sensor Scheduler
update_sensor_readings()

sensor_scheduler = BackgroundScheduler()
sensor_scheduler.add_job(
    update_sensor_readings,
    trigger="interval",
    seconds=60,
    id="smart_bin_simulator",
    max_instances=1,
    coalesce=True
)
sensor_scheduler.start()
# Public Smart Bin Monitoring Page
@app.route("/bin-monitoring", methods=["GET"])
def public_bin_monitoring():
    pages_folder = Path(__file__).resolve().parent.parent / "pages"

    return send_from_directory(
        str(pages_folder),
        "bin-monitoring.html"
    )
# Get smart bins
@app.route("/api/bins", methods=["GET"])
def get_bins():
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                     bin_code,
                     category,
                     location,
                     fill_level,
                     qr_code,
                     latitude,
                     longitude,
                     last_simulated_at
                FROM smart_bins
                ORDER BY id
            """)

            bins = cursor.fetchall()

        return jsonify(bins)

    except pymysql.MySQLError as error:
        print("MySQL Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load smart bins"
        }), 500

    finally:
        if connection:
            connection.close()


# Admin dashboard
@app.route("/admin-dashboard", methods=["GET"])
def admin_dashboard():
    if "user_id" not in session:
        return redirect("/login")

    if session.get("user_role") != "admin":
        return jsonify({
            "status": "error",
            "message": "Access denied. Admin only."
        }), 403

    dashboard_folder = (
        Path(__file__).resolve().parent.parent
        / "pages"
        / "dashboard"
    )

    return send_from_directory(
        str(dashboard_folder),
        "admin_dashboard.html"
    )


# Get collectors
@app.route("/api/collectors", methods=["GET"])
def get_collectors():
    if "user_id" not in session:
        return jsonify({
            "status": "error",
            "message": "Authentication required"
        }), 401

    if session.get("user_role") != "admin":
        return jsonify({
            "status": "error",
            "message": "Access denied. Admin only."
        }), 403
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT id, full_name, email
                FROM users
                WHERE role = 'collector'
                ORDER BY id
            """)

            collectors = cursor.fetchall()

        return jsonify(collectors)

    except pymysql.MySQLError as error:
        print("MySQL Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load collectors"
        }), 500

    finally:
        if connection:
            connection.close()


# Assign collection task
@app.route("/api/tasks", methods=["POST"])
def assign_collection_task():
    if "user_id" not in session:
        return jsonify({
            "status": "error",
            "message": "Authentication required"
        }), 401

    if session.get("user_role") != "admin":
        return jsonify({
            "status": "error",
            "message": "Access denied. Admin only."
        }), 403

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "status": "error",
            "message": "Valid JSON data is required"
        }), 400

    bin_code = data.get("bin_code")
    collector_id = data.get("collector_id")

    if not isinstance(bin_code, str) or not bin_code.strip():
        return jsonify({
            "status": "error",
            "message": "Valid bin_code is required"
        }), 400

    bin_code = bin_code.strip()

    try:
        collector_id = int(collector_id)

        if collector_id <= 0:
            raise ValueError()

    except (TypeError, ValueError):
        return jsonify({
            "status": "error",
            "message": "Valid collector_id is required"
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT id
                FROM smart_bins
                WHERE bin_code = %s
            """, (bin_code,))

            bin_record = cursor.fetchone()

            if not bin_record:
                return jsonify({
                    "status": "error",
                    "message": "Smart Bin not found"
                }), 404

            cursor.execute("""
                SELECT id
                FROM users
                WHERE id = %s
                  AND role = 'collector'
            """, (collector_id,))

            if not cursor.fetchone():
                return jsonify({
                    "status": "error",
                    "message": "Collector not found"
                }), 404

            # Prevent duplicate active tasks
            cursor.execute("""
                SELECT id
                FROM collection_tasks
                WHERE bin_id = %s
                  AND status IN ('pending', 'in_progress')
                LIMIT 1
            """, (bin_record["id"],))

            if cursor.fetchone():
                return jsonify({
                    "status": "error",
                    "message": "This bin already has an active task"
                }), 409

            cursor.execute("""
                INSERT INTO collection_tasks
                    (bin_id, collector_id, status)
                VALUES (%s, %s, 'pending')
            """, (
                bin_record["id"],
                collector_id
            ))

            task_id = cursor.lastrowid

        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Task assigned successfully",
            "task_id": task_id,
            "bin_code": bin_code,
            "collector_id": collector_id
        }), 201

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("MySQL Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to assign task"
        }), 500

    finally:
        if connection:
            connection.close()


# Get saved collection tasks
@app.route("/api/tasks", methods=["GET"])
def get_collection_tasks():
    if "user_id" not in session:
        return jsonify({
            "status": "error",
            "message": "Authentication required"
        }), 401

    if session.get("user_role") != "admin":
        return jsonify({
            "status": "error",
            "message": "Access denied. Admin only."
        }), 403
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    ct.id,
                    sb.bin_code,
                    u.full_name AS collector_name,
                    ct.collector_id,
                    ct.status,
                    ct.proof_photo
                FROM collection_tasks AS ct
                JOIN smart_bins AS sb
                    ON ct.bin_id = sb.id
                JOIN users AS u
                    ON ct.collector_id = u.id
                ORDER BY ct.id DESC
            """)

            tasks = cursor.fetchall()

        return jsonify(tasks)

    except pymysql.MySQLError as error:
        import traceback
        traceback.print_exc()

        return jsonify({
            "status": "error",
            "message": "Failed to load collection tasks"
        }), 500

    finally:
        if connection:
            connection.close()

# Get tasks assigned to the logged-in collector
@app.route("/api/collector/tasks", methods=["GET"])
def get_collector_tasks():
    if "user_id" not in session:
        return jsonify({
            "status": "error",
            "message": "Authentication required"
        }), 401

    if session.get("user_role") != "collector":
        return jsonify({
            "status": "error",
            "message": "Access denied. Collector only."
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
         cursor.execute("""
    SELECT
        ct.id,
        sb.bin_code,
        sb.category,
        sb.location,
        sb.latitude,
        sb.longitude,
        sb.fill_level,
        ct.status,
        ct.proof_photo,
        ct.completed_at
    FROM collection_tasks AS ct
    JOIN smart_bins AS sb
        ON ct.bin_id = sb.id
    WHERE ct.collector_id = %s
    ORDER BY ct.id DESC
""", (session["user_id"],))


        tasks = cursor.fetchall()

        return jsonify(tasks)

    except pymysql.MySQLError as error:
        print("MySQL Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load collector tasks"
        }), 500

    finally:
        if connection:
            connection.close()
            # Collector starts an assigned collection task
@app.route("/api/collector/tasks/<int:task_id>/start", methods=["PATCH"])
def start_collector_task(task_id):
    if "user_id" not in session:
        return jsonify({
            "status": "error",
            "message": "Authentication required"
        }), 401

    if session.get("user_role") != "collector":
        return jsonify({
            "status": "error",
            "message": "Collector access only"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE collection_tasks
                SET status = 'in_progress'
                WHERE id = %s
                  AND collector_id = %s
                  AND status = 'pending'
            """, (task_id, session["user_id"]))

            if cursor.rowcount == 0:
                connection.rollback()
                return jsonify({
                    "status": "error",
                    "message": "Task not found or cannot be started"
                }), 409

        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Task started successfully"
        }), 200

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("Start Task MySQL Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to start task"
        }), 500

    finally:
        if connection:
            connection.close()
            # Collector verifies QR, uploads proof and completes collection
@app.route("/api/collector/tasks/<int:task_id>/verify", methods=["POST"])
def verify_collector_task(task_id):
    if "user_id" not in session:
        return jsonify({"status": "error", "message": "Login required"}), 401

    if session.get("user_role") != "collector":
        return jsonify({"status": "error", "message": "Collector only"}), 403

    qr_value = request.form.get("qr_value", "").strip()
    photo = request.files.get("proof_photo")

    if not qr_value:
        return jsonify({"status": "error", "message": "QR value required"}), 400

    if not photo or not photo.filename:
        return jsonify({"status": "error", "message": "Proof photo required"}), 400

    allowed = {".jpg", ".jpeg", ".png", ".webp"}
    extension = Path(secure_filename(photo.filename)).suffix.lower()

    if extension not in allowed:
        return jsonify({"status": "error", "message": "Invalid image format"}), 400

    # Limit uploaded photo to 5 MB
    photo.stream.seek(0, 2)
    photo_size = photo.stream.tell()
    photo.stream.seek(0)

    if photo_size > 5 * 1024 * 1024:
        return jsonify({"status": "error", "message": "Photo must be under 5 MB"}), 400

    connection = None
    saved_path = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT t.id, t.bin_id, t.status, b.qr_code
                FROM collection_tasks t
                JOIN smart_bins b ON b.id = t.bin_id
                WHERE t.id = %s AND t.collector_id = %s
                FOR UPDATE
            """, (task_id, session["user_id"]))

            task = cursor.fetchone()

            if not task:
                connection.rollback()
                return jsonify({"status": "error", "message": "Task not found"}), 404

            if task["status"] != "in_progress":
                connection.rollback()
                return jsonify({"status": "error", "message": "Start task first"}), 409

            if qr_value != task["qr_code"]:
                connection.rollback()
                return jsonify({"status": "error", "message": "QR does not match"}), 400

            upload_dir = Path(__file__).resolve().parent / "uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)

            filename = f"{uuid.uuid4().hex}{extension}"
            saved_path = upload_dir / filename
            photo.save(str(saved_path))

            cursor.execute("""
                UPDATE collection_tasks
                SET status = 'completed',
                    completed_at = NOW(),
                    qr_verified = 1,
                    proof_photo = %s
                WHERE id = %s
            """, (filename, task_id))

            cursor.execute("""
                UPDATE smart_bins
                SET fill_level = 0, last_simulated_at = NOW()
                WHERE id = %s
            """, (task["bin_id"],))

        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Collection verified and completed",
            "task_id": task_id
        }), 200

    except (pymysql.MySQLError, OSError) as error:
        if connection:
            connection.rollback()

        if saved_path and saved_path.exists():
            saved_path.unlink()

        print("Collector Verification Error:", error)

        return jsonify({
            "status": "error",
            "message": "Verification failed"
        }), 500

    finally:
           if connection:
            connection.close()
@app.route("/api/collector/tasks/<int:task_id>/photo", methods=["GET"])
def view_collector_proof(task_id):
    if "user_id" not in session:
        return jsonify({"message": "Login required"}), 401

    if session.get("user_role") != "collector":
        return jsonify({"message": "Collector only"}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT proof_photo
                FROM collection_tasks
                WHERE id = %s
                  AND collector_id = %s
                  AND status = 'completed'
            """, (task_id, session["user_id"]))

            task = cursor.fetchone()

        if not task or not task["proof_photo"]:
            return jsonify({"message": "Photo not found"}), 404

        filename = Path(task["proof_photo"]).name

        return send_from_directory(
            Path(__file__).resolve().parent / "uploads",
            filename
        )

    except (pymysql.MySQLError, OSError) as error:
        print("Photo Proof Error:", error)
        return jsonify({"message": "Could not load photo"}), 500

    finally:
        if connection:
            connection.close()
# Admin views photo proof of a completed collection task
@app.route("/api/admin/tasks/<int:task_id>/photo", methods=["GET"])
def view_admin_task_photo(task_id):
    if "user_id" not in session:
        return jsonify({"message": "Login required"}), 401

    if session.get("user_role") != "admin":
        return jsonify({"message": "Admin only"}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT proof_photo
                FROM collection_tasks
                WHERE id = %s
                  AND status = 'completed'
            """, (task_id,))

            task = cursor.fetchone()

        if not task or not task["proof_photo"]:
            return jsonify({"message": "Photo not found"}), 404

        filename = Path(task["proof_photo"]).name

        return send_from_directory(
            str(Path(__file__).resolve().parent / "uploads"),
            filename
        )

    except (pymysql.MySQLError, OSError) as error:
        print("Admin Photo Proof Error:", error)

        return jsonify({
            "message": "Could not load photo"
        }), 500

    finally:
        if connection:
            connection.close()            

# Prevent task completion without photo proof
@app.route(
    "/api/tasks/<int:task_id>/complete",
    methods=["PATCH"]
)
def complete_collection_task(task_id):
    if "user_id" not in session:
        return jsonify({
            "status": "error",
            "message": "Authentication required"
        }), 401

    if session.get("user_role") != "admin":
        return jsonify({
            "status": "error",
            "message": "Access denied. Admin only."
        }), 403

    return jsonify({
        "status": "error",
        "message": "Collector must submit QR and photo proof."
    }), 409
import re


@app.route("/api/register", methods=["POST"])
def register_user():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "status": "error",
            "message": "Valid JSON data is required"
        }), 400

    full_name = data.get("full_name")
    email = data.get("email")
    phone = data.get("phone")
    password = data.get("password")
    role = data.get("role")

    if not all(isinstance(value, str) for value in
               [full_name, email, phone, password, role]):
        return jsonify({
            "status": "error",
            "message": "All fields are required"
        }), 400

    full_name = full_name.strip()
    email = email.strip().lower()
    phone = phone.strip()
    role = role.strip().lower()

    if not full_name or len(full_name) > 100:
        return jsonify({
            "status": "error",
            "message": "Invalid full name"
        }), 400

    if (len(email) > 150 or
            not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
        return jsonify({
            "status": "error",
            "message": "Invalid email address"
        }), 400

    if not re.fullmatch(r"01[0-9]{9}", phone):
        return jsonify({
            "status": "error",
            "message": "Enter a valid 11-digit phone number"
        }), 400

    if len(password) < 8:
        return jsonify({
            "status": "error",
            "message": "Password must contain at least 8 characters"
        }), 400

    if role not in ("citizen", "collector", "buyer"):
        return jsonify({
            "status": "error",
            "message": "Invalid registration role"
        }), 400

    password_hash = generate_password_hash(password)
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO users
                    (full_name, email, phone, password_hash, role)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                full_name,
                email,
                phone,
                password_hash,
                role
            ))

            user_id = cursor.lastrowid

        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Account created successfully",
            "user_id": user_id,
            "role": role
        }), 201

    except pymysql.err.IntegrityError as error:
        if connection:
            connection.rollback()

        if error.args[0] == 1062:
            return jsonify({
                "status": "error",
                "message": "This email is already registered"
            }), 409

        print("Registration Integrity Error:", error)
        return jsonify({
            "status": "error",
            "message": "Registration failed"
        }), 500

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("Registration Database Error:", error)

        return jsonify({
            "status": "error",
            "message": "Registration failed"
        }), 500

    finally:
        if connection:
            connection.close()
# Registration page
@app.route("/register", methods=["GET"])
def registration_page():
    pages_folder = Path(__file__).resolve().parent.parent / "pages"
    return send_from_directory(str(pages_folder), "register.html")


# Login page
@app.route("/login", methods=["GET"])
def login_page():
    pages_folder = Path(__file__).resolve().parent.parent / "pages"
    return send_from_directory(str(pages_folder), "login.html")
from werkzeug.security import check_password_hash


@app.route("/api/login", methods=["POST"])
def login_user():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "status": "error",
            "message": "Valid JSON data is required"
        }), 400

    email = data.get("email")
    password = data.get("password")

    if not isinstance(email, str) or not isinstance(password, str):
        return jsonify({
            "status": "error",
            "message": "Email and password are required"
        }), 400

    email = email.strip().lower()

    if not email or not password:
        return jsonify({
            "status": "error",
            "message": "Email and password are required"
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT id, full_name, email, password_hash, role
                FROM users
                WHERE email = %s
            """, (email,))

            user = cursor.fetchone()

        if not user or not check_password_hash(
            user["password_hash"], password
        ):
            return jsonify({
                "status": "error",
                "message": "Invalid email or password"
            }), 401

        # Save login session
        session.clear()
        session["user_id"] = user["id"]
        session["user_role"] = user["role"]
        session["user_name"] = user["full_name"]
        session["user_email"] = user["email"]
        session.permanent = False

        return jsonify({
            "status": "success",
            "message": "Login successful",
            "user": {
                "id": user["id"],
                "full_name": user["full_name"],
                "email": user["email"],
                "role": user["role"]
            }
        }), 200

    except pymysql.MySQLError as error:
        print("Login Database Error:", error)

        return jsonify({
            "status": "error",
            "message": "Login failed"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/logout", methods=["GET"])
def logout():
    session.clear()
    return redirect("/login") 

@app.route("/api/session", methods=["GET"])
def check_session():
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "status": "error",
            "logged_in": False,
            "message": "User is not logged in"
        }), 401

    return jsonify({
        "status": "success",
        "logged_in": True,
        "user": {
            "id": user_id,
            "full_name": session.get("user_name"),
            "email": session.get("user_email"),
            "role": session.get("user_role")
        }
    }), 200
@app.route("/citizen-dashboard", methods=["GET"])
def citizen_dashboard_page():
    if "user_id" not in session:
        return redirect("/login")

    if session.get("user_role") != "citizen":
        return jsonify({
            "status": "error",
            "message": "Access denied"
        }), 403

    dashboard_folder = (
        Path(__file__).resolve().parent.parent
        / "pages" / "dashboard"
    )

    return send_from_directory(
        str(dashboard_folder),
        "user_dashboard.html"
    )


@app.route("/collector-dashboard", methods=["GET"])
def collector_dashboard_page():
    if "user_id" not in session:
        return redirect("/login")

    if session.get("user_role") != "collector":
        return jsonify({
            "status": "error",
            "message": "Access denied"
        }), 403

    dashboard_folder = (
        Path(__file__).resolve().parent.parent
        / "pages" / "dashboard"
    )

    return send_from_directory(
        str(dashboard_folder),
        "collector_dashboard.html"
    )
@app.route("/api/recycling/stats", methods=["GET"])
def get_recycling_stats():
    if "user_id" not in session:
        return jsonify({"message": "Login required"}), 401

    if session.get("user_role") != "admin":
        return jsonify({"message": "Admin only"}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT COALESCE(SUM(weight_kg), 0) AS total_weight
                FROM recycling_records
            """)

            result = cursor.fetchone()

        return jsonify({
            "total_recycled_kg": float(result["total_weight"])
        })

    except pymysql.MySQLError as error:
        print("Recycling Statistics Error:", error)
        return jsonify({
            "message": "Could not load recycling statistics"
        }), 500

    finally:
        if connection:
            connection.close()
            
@app.route("/api/recycling/records", methods=["POST"])
def add_recycling_record():
    if "user_id" not in session:
        return jsonify({"message": "Login required"}), 401

    if session.get("user_role") != "admin":
        return jsonify({"message": "Admin only"}), 403

    data = request.get_json(silent=True) or {}

    material_type = str(data.get("material_type") or "").strip()
    weight_value = data.get("weight_kg")

    if not material_type or len(material_type) > 50:
        return jsonify({
            "message": "Valid material type is required"
        }), 400

    try:
        from decimal import Decimal, InvalidOperation

        weight = Decimal(str(weight_value))

        if not weight.is_finite() or weight <= 0:
            raise ValueError()

        if weight > Decimal("99999999.99"):
            raise ValueError()

        if weight.as_tuple().exponent < -2:
            raise ValueError()

    except (InvalidOperation, ValueError, TypeError):
        return jsonify({
            "message": "Enter a valid positive weight (maximum 2 decimal places)"
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO recycling_records
                    (material_type, weight_kg)
                VALUES (%s, %s)
            """, (material_type, weight))

            record_id = cursor.lastrowid

        connection.commit()

        return jsonify({
            "message": "Recycling record added successfully",
            "record_id": record_id
        }), 201

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("Recycling Record Error:", error)

        return jsonify({
            "message": "Could not save recycling record"
        }), 500

    finally:
        if connection:
            connection.close()


@app.route("/api/recycling/records", methods=["GET"])
def get_recycling_records():
    if "user_id" not in session:
        return jsonify({"message": "Login required"}), 401



    if session.get("user_role") != "admin":
        return jsonify({"message": "Admin only"}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT id, material_type, weight_kg, recycled_at
                FROM recycling_records
                ORDER BY recycled_at DESC, id DESC
            """)

            records = cursor.fetchall()

        return jsonify([
            {
                "id": record["id"],
                "material_type": record["material_type"],
                "weight_kg": float(record["weight_kg"]),
                "recycled_at": (
                    record["recycled_at"].isoformat()
                    if record["recycled_at"] else None
                )
            }
            for record in records
        ]), 200

    except pymysql.MySQLError as error:
        print("Recycling History Error:", error)

        return jsonify({
            "message": "Could not load recycling records"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/citizen/total-waste", methods=["GET"])
def citizen_total_waste():
    user_id = session.get("user_id")
    user_role = session.get("user_role")

    if not user_id or user_role != "citizen":
        return jsonify({
            "status": "error",
            "message": "Unauthorized access"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
    SELECT COALESCE(SUM(weight_kg), 0) AS total_waste
    FROM waste_contributions
    WHERE user_id = %s
""", (user_id,))

            result = cursor.fetchone()

        return jsonify({
            "status": "success",
            "total_waste_kg": float(result["total_waste"])
        }), 200

    except pymysql.MySQLError as error:
        print("Citizen Total Waste Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load total waste"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/citizen/recycled-waste", methods=["GET"])
def citizen_recycled_waste():
    user_id = session.get("user_id")
    user_role = session.get("user_role")

    if not user_id or user_role != "citizen":
        return jsonify({
            "status": "error",
            "message": "Unauthorized access"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT COALESCE(SUM(weight_kg), 0) AS recycled_waste
                FROM recycling_records
                WHERE user_id = %s
            """, (user_id,))

            result = cursor.fetchone()

        return jsonify({
            "status": "success",
            "recycled_waste_kg": float(result["recycled_waste"])
        }), 200

    except pymysql.MySQLError as error:
        print("Citizen Recycled Waste Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load recycled waste"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/citizen/my-listings-count", methods=["GET"])
def citizen_my_listings_count():
    user_id = session.get("user_id")
    user_role = session.get("user_role")

    if not user_id or user_role != "citizen":
        return jsonify({
            "status": "error",
            "message": "Unauthorized access"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT COUNT(*) AS total_listings
                FROM marketplace_listings
                WHERE user_id = %s
            """, (user_id,))

            result = cursor.fetchone()

        return jsonify({
            "status": "success",
            "total_listings": result["total_listings"]
        }), 200

    except pymysql.MySQLError as error:
        print("My Listings Count Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load listings count"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/citizen/eco-points", methods=["GET"])
def citizen_eco_points():
    user_id = session.get("user_id")
    user_role = session.get("user_role")

    if not user_id or user_role != "citizen":
        return jsonify({
            "status": "error",
            "message": "Unauthorized access"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT COALESCE(SUM(weight_kg), 0) AS verified_weight
                FROM recycling_records
                WHERE user_id = %s
                  AND is_verified = 1
            """, (user_id,))

            result = cursor.fetchone()

        verified_weight = float(result["verified_weight"])
        eco_points = round(verified_weight * 10, 2)

        return jsonify({
            "status": "success",
            "verified_weight_kg": verified_weight,
            "eco_points": eco_points
        }), 200

    except pymysql.MySQLError as error:
        print("Citizen Eco Points Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load eco points"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/citizen/submit-waste", methods=["POST"])
def citizen_submit_waste():
    user_id = session.get("user_id")
    user_role = session.get("user_role")

    if not user_id or user_role != "citizen":
        return jsonify({
            "status": "error",
            "message": "Unauthorized access"
        }), 403

    data = request.get_json(silent=True) or {}
    material_type = str(data.get("material_type", "")).strip()
    weight_input = data.get("weight_kg")

    allowed_materials = {
        "Plastic", "Paper", "Glass",
        "Metal", "Organic", "E-Waste"
    }

    if material_type not in allowed_materials:
        return jsonify({
            "status": "error",
            "message": "Invalid material type"
        }), 400

    try:
        from decimal import Decimal, InvalidOperation

        weight = Decimal(str(weight_input))

        if not weight.is_finite() or weight <= 0 or weight > 99999999:
            raise ValueError()

        weight = weight.quantize(Decimal("0.01"))

        if weight <= 0:
            raise ValueError()

    except (InvalidOperation, ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Enter a valid positive weight"
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO waste_contributions
                    (user_id, material_type, weight_kg)
                VALUES (%s, %s, %s)
            """, (user_id, material_type, weight))

        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Waste contribution submitted successfully"
        }), 201

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("Waste Submission Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to submit waste"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/citizen/waste-history", methods=["GET"])
def citizen_waste_history():
    user_id = session.get("user_id")
    user_role = session.get("user_role")

    if not user_id or user_role != "citizen":
        return jsonify({
            "status": "error",
            "message": "Unauthorized access"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    id,
                    material_type,
                    weight_kg,
                    contributed_at
                FROM waste_contributions
                WHERE user_id = %s
                ORDER BY contributed_at DESC, id DESC
                LIMIT 100
            """, (user_id,))

            records = cursor.fetchall()

        history = []

        for record in records:
            history.append({
                "id": record["id"],
                "material_type": record["material_type"],
                "weight_kg": float(record["weight_kg"]),
                "contributed_at": (
                    record["contributed_at"].strftime("%Y-%m-%d %H:%M:%S")
                    if record["contributed_at"] else None
                )
            })

        return jsonify({
            "status": "success",
            "history": history
        }), 200

    except pymysql.MySQLError as error:
        print("Waste History Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load waste history"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/admin/pending-waste", methods=["GET"])
def admin_pending_waste():
    if not session.get("user_id") or session.get("user_role") != "admin":
                return jsonify({
            "status": "error",
            "message": "Admin access required"
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    wc.id,
                    wc.user_id,
                    wc.material_type,
                    wc.weight_kg,
                    wc.contributed_at,
                    u.full_name AS citizen_name
                FROM waste_contributions AS wc
                JOIN users AS u ON u.id = wc.user_id
                WHERE wc.status = 'pending'
                ORDER BY wc.contributed_at ASC, wc.id ASC
                LIMIT 100
            """)

            records = cursor.fetchall()

        contributions = []

        for record in records:
            contributions.append({
                "id": record["id"],
                "user_id": record["user_id"],
                "citizen_name": record["citizen_name"],
                "material_type": record["material_type"],
                "weight_kg": float(record["weight_kg"]),
                "contributed_at": (
                    record["contributed_at"].strftime("%Y-%m-%d %H:%M:%S")
                    if record["contributed_at"] else None
                )
            })

        return jsonify({
            "status": "success",
            "contributions": contributions
        }), 200

    except pymysql.MySQLError as error:
        print("Admin Pending Waste Error:", error)

        return jsonify({
            "status": "error",
            "message": "Failed to load pending waste"
        }), 500

    finally:
        if connection:
            connection.close()
@app.route("/api/admin/verify-waste/<int:contribution_id>", methods=["POST"])
def admin_verify_waste(contribution_id):
    admin_id = session.get("user_id")

    if not admin_id or session.get("user_role") != "admin":
        return jsonify({
            "status": "error",
            "message": "Admin access required"
        }), 403

    data = request.get_json(silent=True) or {}
    action = data.get("action")

    if action not in ("approve", "reject"):
        return jsonify({
            "status": "error",
            "message": "Invalid verification action"
        }), 400

    new_status = "verified" if action == "approve" else "rejected"
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE waste_contributions
                SET status = %s,
                    verified_by = %s,
                    verified_at = NOW()
                WHERE id = %s
                  AND status = 'pending'
            """, (new_status, admin_id, contribution_id))

            updated_rows = cursor.rowcount

        if updated_rows == 0:
            connection.rollback()
            return jsonify({
                "status": "error",
                "message": "Pending contribution not found or already reviewed"
            }), 404

        connection.commit()

        return jsonify({
            "status": "success",
            "message": "Waste contribution " + new_status,
            "contribution_id": contribution_id,
            "verification_status": new_status
        }), 200

    except pymysql.MySQLError as error:
        if connection:
            connection.rollback()

        print("Waste Verification Error:", error)

        return jsonify({
            "status": "error",
            "message": "Waste verification failed"
        }), 500

    finally:
        if connection:
            connection.close()


    if __name__ == "__main__":
             app.run(debug=False, port=5000)