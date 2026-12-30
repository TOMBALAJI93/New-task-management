import os
from datetime import date
from functools import wraps

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

from database import get_connection, initialize_database


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("FLASK_ENV") == "production"
app.config["PERMANENT_SESSION_LIFETIME"] = 3600

if not app.config["SECRET_KEY"]:
    raise RuntimeError("SECRET_KEY environment variable is required.")

csrf = CSRFProtect(app)

PRIORITIES = ("Low", "Medium", "High")
STATUSES = ("Pending", "Completed")


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def validate_registration(full_name, email, password, confirm_password):
    errors = []
    if not full_name or len(full_name.strip()) < 2:
        errors.append("Full name must be at least 2 characters.")
    if not email or "@" not in email or "." not in email:
        errors.append("Enter a valid email address.")
    if len(password) < 8:
        errors.append("Password must be at least 8 characters.")
    if password != confirm_password:
        errors.append("Password and confirm password do not match.")
    return errors


def validate_task(title, description, due_date, priority, status):
    errors = []
    if not title or len(title.strip()) > 150:
        errors.append("Task title is required and must be 150 characters or less.")
    if len(description) > 2000:
        errors.append("Description must be 2000 characters or less.")
    try:
        parsed_due_date = date.fromisoformat(due_date)
    except ValueError:
        parsed_due_date = None
        errors.append("Enter a valid due date.")
    if priority not in PRIORITIES:
        errors.append("Choose a valid priority.")
    if status not in STATUSES:
        errors.append("Choose a valid status.")
    return errors, parsed_due_date


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = validate_registration(full_name, email, password, confirm_password)
        if not errors:
            with get_connection() as connection:
                existing_user = connection.execute(
                    "SELECT id FROM users WHERE email = ?", (email,)
                ).fetchone()
            if existing_user:
                errors.append("An account with this email already exists.")

        if errors:
            for error in errors:
                flash(error, "error")
        else:
            password_hash = generate_password_hash(password)
            with get_connection() as connection:
                connection.execute(
                    "INSERT INTO users (full_name, email, password_hash) VALUES (?, ?, ?)",
                    (full_name, email, password_hash),
                )
            flash("Registration successful. Please log in.", "success")
            return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        with get_connection() as connection:
            user = connection.execute(
                "SELECT id, full_name, password_hash FROM users WHERE email = ?", (email,)
            ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["full_name"] = user["full_name"]
            session.permanent = True
            return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "")
    priority_filter = request.args.get("priority", "")

    query = "SELECT * FROM tasks WHERE user_id = ?"
    parameters = [session["user_id"]]

    if search:
        query += " AND title LIKE ?"
        parameters.append(f"%{search}%")
    if status_filter in STATUSES:
        query += " AND status = ?"
        parameters.append(status_filter)
    if priority_filter in PRIORITIES:
        query += " AND priority = ?"
        parameters.append(priority_filter)

    query += " ORDER BY CASE WHEN status = 'Pending' THEN 0 ELSE 1 END, due_date ASC"

    with get_connection() as connection:
        tasks = connection.execute(query, parameters).fetchall()
        counts = connection.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status = 'Pending' AND due_date < date('now') THEN 1 ELSE 0 END) AS overdue
            FROM tasks
            WHERE user_id = ?
            """,
            (session["user_id"],),
        ).fetchone()

    return render_template(
        "dashboard.html",
        tasks=tasks,
        counts=counts,
        search=search,
        status_filter=status_filter,
        priority_filter=priority_filter,
        priorities=PRIORITIES,
        statuses=STATUSES,
    )


@app.route("/tasks/add", methods=["GET", "POST"])
@login_required
def add_task():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        due_date = request.form.get("due_date", "")
        priority = request.form.get("priority", "")
        status = request.form.get("status", "Pending")

        errors, parsed_due_date = validate_task(title, description, due_date, priority, status)
        if errors:
            for error in errors:
                flash(error, "error")
        else:
            with get_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO tasks (user_id, title, description, due_date, priority, status)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session["user_id"],
                        title,
                        description,
                        parsed_due_date.isoformat(),
                        priority,
                        status,
                    ),
                )
            flash("Task added successfully.", "success")
            return redirect(url_for("dashboard"))

    return render_template(
        "add_task.html",
        priorities=PRIORITIES,
        statuses=STATUSES,
    )


@app.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
@login_required
def edit_task(task_id):
    with get_connection() as connection:
        task = connection.execute(
            "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, session["user_id"]),
        ).fetchone()

    if task is None:
        abort(404)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        due_date = request.form.get("due_date", "")
        priority = request.form.get("priority", "")
        status = request.form.get("status", "")

        errors, parsed_due_date = validate_task(title, description, due_date, priority, status)
        if errors:
            for error in errors:
                flash(error, "error")
        else:
            with get_connection() as connection:
                connection.execute(
                    """
                    UPDATE tasks
                    SET title = ?, description = ?, due_date = ?, priority = ?, status = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        title,
                        description,
                        parsed_due_date.isoformat(),
                        priority,
                        status,
                        task_id,
                        session["user_id"],
                    ),
                )
            flash("Task updated successfully.", "success")
            return redirect(url_for("dashboard"))

    return render_template(
        "edit_task.html",
        task=task,
        priorities=PRIORITIES,
        statuses=STATUSES,
    )


@app.route("/tasks/<int:task_id>/toggle", methods=["POST"])
@login_required
def toggle_task(task_id):
    with get_connection() as connection:
        task = connection.execute(
            "SELECT status FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, session["user_id"]),
        ).fetchone()
        if task is None:
            abort(404)

        new_status = "Completed" if task["status"] == "Pending" else "Pending"
        connection.execute(
            "UPDATE tasks SET status = ? WHERE id = ? AND user_id = ?",
            (new_status, task_id, session["user_id"]),
        )

    flash(f"Task marked as {new_status.lower()}.", "success")
    return redirect(url_for("dashboard"))


@app.route("/tasks/<int:task_id>/delete", methods=["POST"])
@login_required
def delete_task(task_id):
    with get_connection() as connection:
        result = connection.execute(
            "DELETE FROM tasks WHERE id = ? AND user_id = ?", (task_id, session["user_id"])
        )
        if result.rowcount == 0:
            abort(404)

    flash("Task deleted successfully.", "success")
    return redirect(url_for("dashboard"))


@app.errorhandler(404)
def not_found_error(error):
    return render_template("base.html", error_message="Page not found."), 404


initialize_database()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
