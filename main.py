import csv
from datetime import datetime
import io
import json
import os
import re
import secrets

from dotenv import load_dotenv
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from flask import Flask, Response, flash, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash

import security
import storage
from admin_routes import admin_bp
from subscription_routes import sub_bp

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024  # 6 MB request ceiling

storage.ensure_initialized()

app.register_blueprint(sub_bp)
app.register_blueprint(admin_bp)

# One place for stream subjects. Templates and routes read this map.
COURSES = {
    "JEE": {
        "label": "JEE",
        "full_name": "JEE (Engineering Entrance)",
        "tagline": "Engineering entrance coaching across Physics, Chemistry, and Mathematics.",
        "button": "Enter JEE",
        "subjects": [
            {"key": "physics", "label": "Physics", "icon": "bolt"},
            {"key": "chemistry", "label": "Chemistry", "icon": "science"},
            {"key": "mathematics", "label": "Mathematics", "icon": "calculate"},
        ],
    },
    "NEET": {
        "label": "NEET",
        "full_name": "NEET (Medical Entrance)",
        "tagline": "Medical entrance coaching across Physics, Chemistry, and Biology.",
        "button": "Enter NEET",
        "subjects": [
            {"key": "physics", "label": "Physics", "icon": "bolt"},
            {"key": "chemistry", "label": "Chemistry", "icon": "science"},
            {"key": "biology", "label": "Biology", "icon": "biotech"},
        ],
    },
}

CHART_COLORS = ["#0b1f3a", "#1d4e89", "#5c86b8", "#8aa8c8", "#c5d4e4", "#6b7c90"]
USERS_FILE = os.path.join("static", "idpass.json")
# Legacy school records used Mathematics (stored as math) plus Physics and Chemistry.
LEGACY_COURSE = "JEE"


def course_meta(course):
    return COURSES.get(course)


def subject_list(course):
    return COURSES[course]["subjects"]


def max_marks(course):
    return 100 * len(subject_list(course))


def record_course(record):
    course = record.get("course")
    if course in COURSES:
        return course
    has_biology = record.get("biology") not in (None, "")
    has_math = record.get("mathematics") not in (None, "") or record.get("math") not in (None, "")
    if has_biology and not has_math:
        return "NEET"
    return LEGACY_COURSE


def subject_score(record, key):
    if key == "mathematics":
        raw = record.get("mathematics")
        if raw is None:
            raw = record.get("math")
    else:
        raw = record.get(key)
    if raw is None or raw == "":
        return 0.0
    return float(raw)


def migrate_records(records):
    """Add course and a canonical mathematics score. Never drops existing keys."""
    changed = False
    for record in records:
        if not isinstance(record, dict):
            continue
        inferred = record_course(record)
        if record.get("course") != inferred:
            record["course"] = inferred
            changed = True
        if "mathematics" not in record and record.get("math") is not None:
            record["mathematics"] = record["math"]
            changed = True
    return changed


def safe_email(email):
    return email.replace("@", "_").replace(".", "_")


def active_institute():
    inst_id = session.get("institute_id")
    if inst_id:
        return storage.get_institute(inst_id)
    email = session.get("user_email")
    if email:
        user = storage.get_user_by_email(email)
        if user:
            return storage.get_institute(user.get("institute_id"))
    return None


def marks_path():
    inst = active_institute()
    if inst:
        return storage.institute_marks_paths(inst)
    email = session.get("user_email")
    if not email:
        return None, None
    folder = os.path.join("static", safe_email(email))
    return folder, os.path.join(folder, "students_marks.json")


def chart_file_and_url(filename):
    inst = active_institute()
    if inst:
        disk_path = os.path.join(storage.charts_dir(inst["institute_id"]), filename)
        return disk_path, f"institute-charts/{filename}"
    folder_name = safe_email(session.get("user_email") or "default")
    disk_path = os.path.join("static", folder_name, filename)
    return disk_path, disk_path.replace("\\", "/")


def load_marks():
    _, path = marks_path()
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as handle:
            records = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(records, list):
        return []
    records = [record for record in records if isinstance(record, dict)]
    if migrate_records(records):
        save_marks(records)
    return records


def save_marks(records):
    folder, path = marks_path()
    if not path:
        return
    os.makedirs(folder, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(records, handle, indent=4)
    os.replace(temporary, path)


def for_course(records, course):
    return [record for record in records if record_course(record) == course]


def display_record(record, course):
    scores = []
    for subject in subject_list(course):
        scores.append({
            "key": subject["key"],
            "label": subject["label"],
            "icon": subject["icon"],
            "score": round(subject_score(record, subject["key"]), 1),
        })
    total = round(sum(item["score"] for item in scores), 1)
    average = round(total / len(scores), 1) if scores else 0
    return {
        "name": record.get("name") or "Unknown",
        "roll_no": str(record.get("roll_no", "")),
        "scores": scores,
        "total": total,
        "avg": average,
    }


def latest_displays(records, course):
    latest = {}
    order = []
    for record in for_course(records, course):
        roll = str(record.get("roll_no", ""))
        if roll not in latest:
            order.append(roll)
        latest[roll] = display_record(record, course)
    return [latest[roll] for roll in order]


def subject_means(displays, course):
    if not displays:
        return [{"label": subject["label"], "avg": 0} for subject in subject_list(course)]
    means = []
    for index, subject in enumerate(subject_list(course)):
        values = [row["scores"][index]["score"] for row in displays]
        means.append({"label": subject["label"], "avg": round(sum(values) / len(values), 1)})
    return means


def grade_for(average):
    if average >= 90:
        return "A+", "Pass (Distinction)", "Distinction", (
            "Outstanding academic performance. Exemplary dedication across all subject areas."
        )
    if average >= 80:
        return "A", "Pass (First Class)", "First Division", (
            "Excellent academic standing. Consistently high standards maintained across assessments."
        )
    if average >= 70:
        return "B", "Pass (Second Class)", "Second Division", (
            "Good progress demonstrated. Solid performance with room to reach the top band."
        )
    if average >= 60:
        return "C", "Pass", "Pass", (
            "Satisfactory performance. Regular review is recommended in the weaker subjects."
        )
    if average >= 35:
        return "D", "Pass", "Pass", (
            "The student has passed. A structured revision plan is recommended before the next test."
        )
    return "F", "Needs Improvement", "Needs Improvement", (
        "Requires immediate academic intervention and a focused remedial plan."
    )


def read_scores(form, course):
    scores = {}
    for subject in subject_list(course):
        raw = form.get(subject["key"])
        label = subject["label"]
        if raw is None or str(raw).strip() == "":
            raise ValueError(f"{label} is required.")
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{label} must be a number.")
        if value < 0 or value > 100:
            raise ValueError(f"{label} must be between 0 and 100.")
        scores[subject["key"]] = value
    return scores


def clean_roll(raw):
    roll = (raw or "").strip()
    if not roll or len(roll) > 40:
        raise ValueError("Enter a roll number.")
    if re.search(r"[\\/\x00]", roll) or ".." in roll:
        raise ValueError("Roll number cannot contain slashes.")
    return roll


def clean_name(raw):
    name = (raw or "").strip()
    if not name or len(name) > 80:
        raise ValueError("Enter the student name.")
    return name.capitalize()


def chart_token(value):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))[:60]


def save_figure(fig, path):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def bar_chart(path, labels, values, title, ylabel):
    fig, ax = plt.subplots(figsize=(6.2, 3.8))
    bars = ax.bar(labels, values, color=CHART_COLORS[:len(labels)], width=0.55)
    ax.set_ylim(0, 100)
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    for bar, value in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.5,
                f"{value:g}", ha="center", va="bottom", fontsize=9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    save_figure(fig, path)


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        security.verify_csrf()


@app.errorhandler(413)
def payload_too_large(_err):
    flash("Uploaded file is too large. Maximum allowed image size is 5 MB.", "error")
    return redirect(request.referrer or url_for("login")), 413


def require_user():
    blocked, _ = security.require_active_institute()
    return blocked


def require_course():
    blocked = require_user()
    if blocked:
        return blocked, None
    course = session.get("course")
    if course not in COURSES:
        return redirect(url_for("course_select")), None
    return None, course


def course_cards(records):
    cards = []
    for key, meta in COURSES.items():
        rolls = {str(record.get("roll_no")) for record in for_course(records, key)}
        cards.append({
            "key": key,
            "full_name": meta["full_name"],
            "tagline": meta["tagline"],
            "button": meta["button"],
            "subjects": meta["subjects"],
            "subject_count": len(meta["subjects"]),
            "student_count": len(rolls),
        })
    return cards


def matching_indices(records, roll, course):
    return [
        index for index, record in enumerate(records)
        if str(record.get("roll_no", "")) == str(roll) and record_course(record) == course
    ]


@app.context_processor
def inject_course():
    course = session.get("course")
    meta = COURSES.get(course)
    _, institute, subscription, _, effective_status = security.get_institute_session_context()
    notifications = []
    if institute:
        notifications = storage.get_institute_notifications(institute["institute_id"], limit=5)
    return {
        "csrf_token": security.get_csrf_token,
        "active_course": course if meta else None,
        "course_meta": meta,
        "subjects": meta["subjects"] if meta else [],
        "teacher_email": session.get("user_email"),
        "max_marks": max_marks(course) if meta else 0,
        "current_institute": institute,
        "current_subscription": subscription,
        "current_payment_status": effective_status,
        "unread_notifications": notifications,
        "format_inr": storage.format_inr,
        "nav": session.get("nav_context", "dashboard"),
    }


@app.route("/")
@app.route("/login")
def login():
    return render_template("login.html")


@app.route("/submit-form", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        email = storage.normalize_email(request.form.get("email"))
        password = request.form.get("password") or ""
        user = storage.get_user_by_email(email)
        if user and check_password_hash(user.get("password_hash", ""), password):
            institute = storage.get_institute(user.get("institute_id"))
            if not institute:
                return render_template("login.html", error="Institute account not found.")

            security.clear_institute_session()
            session["user_email"] = user["email"]
            session["user_id"] = user["user_id"]
            session["institute_id"] = institute["institute_id"]
            session["user_role"] = user.get("role", "institute_owner")

            sub = storage.refresh_and_get_subscription(institute["institute_id"])
            latest_payment = (
                storage.get_latest_payment_for_subscription(sub["subscription_id"])
                if sub
                else None
            )
            status = storage.effective_payment_status(sub, latest_payment)

            if sub and sub.get("status") == "ACTIVE":
                return redirect(url_for("course_select"))
            if status == "PENDING_PAYMENT":
                return redirect(url_for("sub.payment_page"))
            return redirect(url_for("sub.payment_status"))
        return render_template("login.html", error="Invalid User id or Password.")
    return render_template("login.html")


@app.route("/logout")
def logout():
    security.clear_institute_session()
    return redirect(url_for("login"))


@app.route("/institute-charts/<path:filename>")
def serve_institute_chart(filename):
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    chart_folder = storage.charts_dir(ctx["institute"]["institute_id"])
    return send_from_directory(chart_folder, os.path.basename(filename))


@app.route("/courses")
def course_select():
    blocked = require_user()
    if blocked:
        return blocked
    return render_template("courses.html", courses=course_cards(load_marks()))


@app.route("/select-course", methods=["POST"])
def select_course():
    blocked = require_user()
    if blocked:
        return blocked
    course = request.form.get("course")
    if course not in COURSES:
        return redirect(url_for("course_select"))
    session["course"] = course
    next_url = request.referrer
    if next_url and ("/login" not in next_url and "/select-course" not in next_url and "/courses" not in next_url):
        return redirect(next_url)
    return redirect(url_for("dashboard_view"))


@app.route("/sendmarks", methods=["GET", "POST"])
def entermarks():
    blocked, course = require_course()
    if blocked:
        return blocked
    records = load_marks()
    recent = []
    seen_rolls = set()
    for record in reversed(for_course(records, course)):
        roll = str(record.get("roll_no"))
        if roll in seen_rolls:
            continue
        seen_rolls.add(roll)
        recent.append(display_record(record, course))
        if len(recent) == 3:
            break
    if request.method == "POST":
        try:
            name = clean_name(request.form.get("student_name"))
            roll = clean_roll(request.form.get("roll_no"))
            scores = read_scores(request.form, course)
        except ValueError as error:
            return render_template(
                "entermarks.html", nav="entry", error=str(error), recent=recent,
                form_name=request.form.get("student_name") or "",
                form_roll=request.form.get("roll_no") or "",
            )
        existing_in_course = [
            record for record in for_course(records, course)
            if str(record.get("roll_no")) == roll
        ]
        for record in existing_in_course:
            if (record.get("name") or "").lower() != name.lower():
                return render_template(
                    "entermarks.html", nav="entry", recent=recent,
                    error="Name does not match the registered roll number in this course.",
                    form_name=name, form_roll=roll,
                )

        # Enforce active plan student limit when adding a new student
        if not existing_in_course:
            _, _, sub, _, _ = security.get_institute_session_context()
            limit = sub.get("student_limit") if sub else None
            if limit is not None:
                unique_students = {
                    (record_course(rec), str(rec.get("roll_no", "")).strip())
                    for rec in records
                    if str(rec.get("roll_no", "")).strip()
                }
                if len(unique_students) >= int(limit):
                    return render_template(
                        "entermarks.html", nav="entry", recent=recent,
                        error=(
                            f"Student limit reached ({len(unique_students)}/{limit}) for your "
                            f"{sub.get('plan_name', 'current')} subscription. Upgrade your plan to add more students."
                        ),
                        form_name=name, form_roll=roll,
                    )

        total = sum(scores.values())
        records.append({
            "name": name,
            "roll_no": roll,
            "course": course,
            **scores,
            "total": round(total, 1),
            "avg": round(total / len(scores), 1),
            "recorded_at": datetime.now().strftime("%Y-%m-%d"),
        })
        save_marks(records)
        return redirect(url_for("analysismarks"))
    return render_template("entermarks.html", nav="entry", recent=recent)


def analysis_context(records, course):
    displays = latest_displays(records, course)
    course_rows = [display_record(record, course) for record in for_course(records, course)]
    latest = course_rows[-1] if course_rows else None
    folder, _ = marks_path()
    plot_path = ""
    if latest and folder:
        labels = [item["label"] for item in latest["scores"]]
        values = [item["score"] for item in latest["scores"]]
        disk_path, plot_path = chart_file_and_url(f"{course.lower()}_analysis.png")
        bar_chart(disk_path, labels, values, f"{course} latest test", "Marks (%)")
        highest = max(latest["scores"], key=lambda item: item["score"])
        lowest = min(latest["scores"], key=lambda item: item["score"])
    else:
        highest = {"label": "N/A", "score": 0}
        lowest = {"label": "N/A", "score": 0}
    class_values = [row["avg"] for row in displays]
    ranked = sorted(displays, key=lambda row: row["total"], reverse=True)[:5]
    roster = [{"name": row["name"], "roll_no": row["roll_no"]} for row in displays]
    return {
        "nav": "analysis",
        "has_data": bool(latest),
        "total_students": len(displays),
        "class_avg": round(sum(class_values) / len(class_values), 1) if class_values else 0,
        "subject_avgs": subject_means(displays, course),
        "avg": latest["avg"] if latest else 0,
        "latest_total": latest["total"] if latest else 0,
        "highest": highest["score"],
        "lowest": lowest["score"],
        "max_subject": highest["label"],
        "min_subject": lowest["label"],
        "latest_name": latest["name"] if latest else "None",
        "latest_roll": latest["roll_no"] if latest else "",
        "latest_scores": latest["scores"] if latest else [],
        "plot_path": plot_path,
        "top_performers": ranked,
        "all_students": roster,
    }


@app.route("/analysis")
def analysismarks():
    blocked, course = require_course()
    if blocked:
        return blocked
    return render_template("analysis.html", **analysis_context(load_marks(), course))


@app.route("/class-performance")
def class_performance():
    blocked, course = require_course()
    if blocked:
        return blocked
    displays = latest_displays(load_marks(), course)
    if not displays:
        return render_template("class_performance.html", nav="class", has_data=False,
                               total_students=0, class_avg=0, subject_avgs=[])
    means = subject_means(displays, course)
    bar_disk, bar_url = chart_file_and_url(f"{course.lower()}_class_bar.png")
    hist_disk, hist_url = chart_file_and_url(f"{course.lower()}_class_hist.png")
    pie_disk, pie_url = chart_file_and_url(f"{course.lower()}_class_pie.png")
    bar_chart(bar_disk, [item["label"] for item in means], [item["avg"] for item in means],
              f"{course} average by subject", "Average marks (%)")

    fig, ax = plt.subplots(figsize=(6.2, 3.8))
    totals = [row["total"] for row in displays]
    ax.hist(totals, bins=min(10, max(len(totals), 1)), color="#1d4e89", edgecolor="#0b1f3a")
    ax.set_xlabel(f"Latest total (out of {max_marks(course)})")
    ax.set_ylabel("Number of students")
    ax.set_title(f"{course} total marks")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    save_figure(fig, hist_disk)

    buckets = {"A+": 0, "A": 0, "B": 0, "C": 0, "D": 0, "F": 0}
    for row in displays:
        buckets[grade_for(row["avg"])[0]] += 1
    labels = [grade for grade, count in buckets.items() if count]
    sizes = [buckets[grade] for grade in labels]
    fig, ax = plt.subplots(figsize=(6.2, 3.8))
    ax.pie(sizes, labels=labels, autopct="%1.0f%%", startangle=140,
           colors=CHART_COLORS[:len(labels)])
    ax.set_title(f"{course} grades")
    save_figure(fig, pie_disk)

    class_avg = round(sum(row["avg"] for row in displays) / len(displays), 1)
    return render_template(
        "class_performance.html", nav="class", has_data=True,
        total_students=len(displays), class_avg=class_avg, subject_avgs=means,
        bar_chart=bar_url, hist_chart=hist_url,
        pie_chart=pie_url,
    )


def student_rows(records, roll, course):
    return [
        display_record(record, course)
        for record in records
        if str(record.get("roll_no", "")) == str(roll) and record_course(record) == course
    ]


@app.route("/student/<roll_no>")
def student_detail(roll_no):
    blocked = require_user()
    if blocked:
        return blocked
    records = load_marks()
    course = session.get("course")
    if not course or course not in COURSES:
        matching = [r for r in records if str(r.get("roll_no", "")) == str(roll_no)]
        if matching:
            course = record_course(matching[0])
            session["course"] = course
        else:
            return redirect(url_for("students_directory"))

    rows = student_rows(records, roll_no, course)
    if not rows:
        return redirect(url_for("analysismarks"))
    subject_avgs = []
    for index, subject in enumerate(subject_list(course)):
        values = [row["scores"][index]["score"] for row in rows]
        subject_avgs.append({"label": subject["label"], "avg": round(sum(values) / len(values), 1)})
    overall = round(sum(row["avg"] for row in rows) / len(rows), 1)
    best = max(rows, key=lambda row: row["total"])
    strongest = max(subject_avgs, key=lambda item: item["avg"])["label"]
    token = chart_token(roll_no)
    bar_disk, bar_url = chart_file_and_url(f"{course.lower()}_student_{token}_bar.png")
    bar_chart(bar_disk, [item["label"] for item in subject_avgs], [item["avg"] for item in subject_avgs],
              f"{rows[0]['name']} subject averages", "Average marks (%)")
    trend_url = None
    if len(rows) > 1:
        trend_disk, trend_url = chart_file_and_url(f"{course.lower()}_student_{token}_trend.png")
        fig, ax = plt.subplots(figsize=(6.2, 3.8))
        totals = [row["total"] for row in rows]
        entries = list(range(1, len(totals) + 1))
        ax.plot(entries, totals, marker="o", color="#0b1f3a", linewidth=2.2,
                markersize=7, markerfacecolor="#1d4e89")
        ceiling = max(totals) * 1.2 if totals else max_marks(course)
        ax.set_ylim(0, ceiling)
        ax.set_xlabel("Test number")
        ax.set_ylabel(f"Total marks (out of {max_marks(course)})")
        ax.set_title(f"{rows[0]['name']} performance trend")
        ax.set_xticks(entries)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        save_figure(fig, trend_disk)
    return render_template(
        "student_detail.html", nav="students",
        student_name=rows[0]["name"], roll_no=str(roll_no), records=rows,
        subject_avgs=subject_avgs, best_record=best, overall_avg=overall,
        record_count=len(rows), strongest=strongest,
        bar_chart_path=bar_url,
        trend_chart_path=trend_url,
    )


@app.route("/report-card/<roll_no>")
def report_card(roll_no):
    blocked = require_user()
    if blocked:
        return blocked
    records = load_marks()
    course = session.get("course")
    if not course or course not in COURSES:
        matching = [r for r in records if str(r.get("roll_no", "")) == str(roll_no)]
        if matching:
            course = record_course(matching[0])
            session["course"] = course
        else:
            return redirect(url_for("students_directory"))

    source = [
        record for record in records
        if str(record.get("roll_no", "")) == str(roll_no) and record_course(record) == course
    ]
    rows = student_rows(records, roll_no, course)
    if not rows:
        return redirect(url_for("students_directory"))
    subject_stats = []
    for index, subject in enumerate(subject_list(course)):
        values = [subject_score(record, subject["key"]) for record in source]
        average = round(sum(values) / len(values), 1)
        grade, status, _, _ = grade_for(average)
        subject_stats.append({
            "name": subject["label"],
            "avg": average,
            "latest": round(values[-1], 1),
            "max": round(max(values), 1),
            "grade": grade,
            "status": status,
        })
    overall = round(sum(row["avg"] for row in rows) / len(rows), 1)
    grade, _, standing, remarks = grade_for(overall)
    obtained = round(sum(item["avg"] for item in subject_stats), 1)
    return render_template(
        "report_card.html",
        student_name=rows[0]["name"], roll_no=str(roll_no), records=rows,
        record_count=len(rows), subject_stats=subject_stats, overall_avg=overall,
        total_obtained=obtained, max_possible=max_marks(course), overall_grade=grade,
        remarks=remarks, standing=standing,
        issue_date=datetime.now().strftime("%B %d, %Y"),
    )


def roll_sort_key(student):
    roll = student["roll_no"]
    try:
        return (0, int(roll))
    except (TypeError, ValueError):
        return (1, str(roll))


@app.route("/all-students")
def all_students():
    blocked = require_user()
    if blocked:
        return blocked
    return redirect(url_for("students_directory"))


@app.route("/delete-student/<roll_no>", methods=["POST"])
def delete_student(roll_no):
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    records = load_marks()
    target_course = request.form.get("course") or session.get("course")
    if target_course:
        kept = [
            record for record in records
            if not (str(record.get("roll_no", "")) == str(roll_no) and record_course(record) == target_course)
        ]
    else:
        kept = [
            record for record in records
            if str(record.get("roll_no", "")) != str(roll_no)
        ]
    save_marks(kept)
    flash(f"Student record (Roll: {roll_no}) deleted successfully.", "info")
    return redirect(request.referrer or url_for("students_directory"))


@app.route("/edit-entry/<roll_no>/<int:entry_idx>", methods=["GET", "POST"])
def edit_entry(roll_no, entry_idx):
    blocked, course = require_course()
    if blocked:
        return blocked
    records = load_marks()
    indexes = matching_indices(records, roll_no, course)
    if entry_idx < 0 or entry_idx >= len(indexes):
        return redirect(url_for("student_detail", roll_no=roll_no))
    target = records[indexes[entry_idx]]
    if request.method == "POST":
        try:
            name = clean_name(request.form.get("student_name"))
            scores = read_scores(request.form, course)
        except ValueError as error:
            view = display_record(target, course)
            view["name"] = request.form.get("student_name") or view["name"]
            return render_template(
                "edit_entry.html", nav="students", record=view, roll_no=str(roll_no),
                entry_idx=entry_idx, entry_num=entry_idx + 1, error=str(error),
            )
        total = sum(scores.values())
        target["name"] = name
        target["roll_no"] = str(roll_no)
        target["course"] = course
        target.update(scores)
        if "math" in target and "mathematics" in scores:
            target["math"] = scores["mathematics"]
        target["total"] = round(total, 1)
        target["avg"] = round(total / len(scores), 1)
        target["updated_at"] = datetime.now().strftime("%Y-%m-%d")
        for record in records:
            if str(record.get("roll_no", "")) == str(roll_no) and record_course(record) == course:
                record["name"] = name
        save_marks(records)
        return redirect(url_for("student_detail", roll_no=roll_no))
    return render_template(
        "edit_entry.html", nav="students", record=display_record(target, course),
        roll_no=str(roll_no), entry_idx=entry_idx, entry_num=entry_idx + 1,
    )


@app.route("/delete-entry/<roll_no>/<int:entry_idx>", methods=["POST"])
def delete_entry(roll_no, entry_idx):
    blocked, course = require_course()
    if blocked:
        return blocked
    records = load_marks()
    indexes = matching_indices(records, roll_no, course)
    if 0 <= entry_idx < len(indexes):
        records.pop(indexes[entry_idx])
        save_marks(records)
    remaining = matching_indices(records, roll_no, course)
    if remaining:
        return redirect(url_for("student_detail", roll_no=roll_no))
    return redirect(url_for("analysismarks"))


@app.route("/delete-all-records", methods=["POST"])
def delete_all_records():
    blocked, course = require_course()
    if blocked:
        return blocked
    records = load_marks()
    save_marks([record for record in records if record_course(record) != course])
    return redirect(url_for("analysismarks"))


# ===========================================================================
# ENTERPRISE SAAS DASHBOARD & DIRECTORY ROUTES
# ===========================================================================


@app.route("/dashboard")
def dashboard_view():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    institute = ctx["institute"]
    records = load_marks()
    course_filter = session.get("course")
    analytics = storage.get_dashboard_analytics(institute, records, course_filter=course_filter)
    return render_template("dashboard.html", nav="dashboard", analytics=analytics)


@app.route("/students")
@app.route("/student-directory")
def students_directory():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    institute = ctx["institute"]
    sub = ctx["subscription"]
    records = load_marks()

    session_course = session.get("course")
    stream_filter = request.args.get("stream", "").upper()
    if not stream_filter and session_course in ("JEE", "NEET"):
        stream_filter = session_course
    elif stream_filter not in ("JEE", "NEET"):
        stream_filter = session_course if session_course in ("JEE", "NEET") else "ALL"

    band_filter = request.args.get("band", "all").lower()
    search_query = request.args.get("q", "").strip().lower()

    student_map = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        c = record_course(r)
        roll = str(r.get("roll_no", "")).strip()
        if not roll:
            continue
        key = (c, roll)
        if key not in student_map:
            student_map[key] = {
                "name": clean_name(r.get("name")),
                "roll_no": roll,
                "course": c,
                "enrolled_date": r.get("recorded_at") or r.get("created_at") or datetime.now().strftime("%Y-%m-%d"),
                "entries": [r],
            }
        else:
            student_map[key]["entries"].append(r)
            if r.get("recorded_at"):
                student_map[key]["enrolled_date"] = min(student_map[key]["enrolled_date"], r.get("recorded_at"))

    students = []
    for (c, roll), item in student_map.items():
        entries = item["entries"]
        total_avgs = [float(e.get("avg", 0)) for e in entries]
        overall_avg = round(sum(total_avgs) / len(total_avgs), 1) if total_avgs else 0.0
        best_total = max(float(e.get("total", 0)) for e in entries) if entries else 0.0

        if overall_avg >= 80:
            band = "top"
            band_label = "Top Performer"
        elif overall_avg >= 50:
            band = "average"
            band_label = "Average"
        else:
            band = "attention"
            band_label = "Needs Attention"

        latest_entry = entries[-1]
        latest_scores = display_record(latest_entry, c)["scores"]

        att_summary = storage.get_attendance_summary(institute, c)
        att_pct = 95.0 if att_summary["total_records"] == 0 else att_summary["percentage"]

        students.append({
            "name": item["name"],
            "roll_no": roll,
            "course": c,
            "enrolled_date": item["enrolled_date"],
            "entry_count": len(entries),
            "overall_avg": overall_avg,
            "best_total": best_total,
            "latest_scores": latest_scores,
            "band": band,
            "band_label": band_label,
            "attendance_pct": att_pct,
            "attendance_status": "Regular" if att_pct >= 85 else ("Moderate" if att_pct >= 75 else "Low Attendance"),
        })

    students.sort(key=roll_sort_key)

    total_all = len(students)
    jee_count = sum(1 for s in students if s["course"] == "JEE")
    neet_count = sum(1 for s in students if s["course"] == "NEET")
    top_count = sum(1 for s in students if s["band"] == "top")
    avg_count = sum(1 for s in students if s["band"] == "average")
    attention_count = sum(1 for s in students if s["band"] == "attention")
    overall_mean = round(sum(s["overall_avg"] for s in students) / len(students), 1) if students else 0.0

    filtered = students
    if stream_filter in ("JEE", "NEET"):
        filtered = [s for s in filtered if s["course"] == stream_filter]
    if band_filter in ("top", "average", "attention"):
        filtered = [s for s in filtered if s["band"] == band_filter]
    if search_query:
        filtered = [s for s in filtered if search_query in s["name"].lower() or search_query in s["roll_no"].lower()]

    student_limit = sub.get("student_limit") if sub else None
    can_add = True
    if student_limit is not None and total_all >= int(student_limit):
        can_add = False

    return render_template(
        "students.html",
        nav="students",
        students=filtered,
        total_students=total_all,
        displayed_count=len(filtered),
        jee_count=jee_count,
        neet_count=neet_count,
        top_count=top_count,
        avg_count=avg_count,
        attention_count=attention_count,
        overall_mean=overall_mean,
        current_stream=stream_filter,
        current_band=band_filter,
        search_query=request.args.get("q", ""),
        student_limit=student_limit,
        can_add_student=can_add,
    )


@app.route("/students/export-csv")
def export_students_csv():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    records = load_marks()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Roll Number", "Student Name", "Course Stream", "Test Count", "Overall Average (%)", "Best Total Marks", "First Enrolled Date"])

    student_map = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        c = record_course(r)
        roll = str(r.get("roll_no", "")).strip()
        if not roll:
            continue
        key = (c, roll)
        if key not in student_map:
            student_map[key] = {
                "name": clean_name(r.get("name")),
                "roll": roll,
                "course": c,
                "entries": [r],
                "date": r.get("recorded_at") or datetime.now().strftime("%Y-%m-%d"),
            }
        else:
            student_map[key]["entries"].append(r)
            if r.get("recorded_at"):
                student_map[key]["date"] = min(student_map[key]["date"], r.get("recorded_at"))

    for (c, roll), item in sorted(student_map.items(), key=lambda x: roll_sort_key({"roll_no": x[0][1]})):
        entries = item["entries"]
        total_avgs = [float(e.get("avg", 0)) for e in entries]
        overall_avg = round(sum(total_avgs) / len(total_avgs), 1) if total_avgs else 0.0
        best_total = max(float(e.get("total", 0)) for e in entries) if entries else 0.0
        writer.writerow([item["roll"], item["name"], item["course"], len(entries), overall_avg, best_total, item["date"]])

    inst = ctx["institute"]
    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", inst.get("institute_name", "institute"))
    filename = f"students_roster_{safe_name}_{datetime.now().strftime('%Y%m%d')}.csv"

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/students/add", methods=["POST"])
def add_student():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    sub = ctx["subscription"]
    limit = sub.get("student_limit") if sub else None
    records = load_marks()

    try:
        name = clean_name(request.form.get("student_name"))
        roll = clean_roll(request.form.get("roll_no"))
        course = request.form.get("course", "JEE").upper()
        if course not in COURSES:
            course = "JEE"
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("students_directory"))

    unique_students = {
        (record_course(rec), str(rec.get("roll_no", "")).strip())
        for rec in records
        if str(rec.get("roll_no", "")).strip()
    }
    if (course, roll) not in unique_students:
        if limit is not None and len(unique_students) >= int(limit):
            flash(
                f"Student limit reached ({len(unique_students)}/{limit}) for your "
                f"{sub.get('plan_name', 'current')} subscription. Upgrade your plan to add more students.",
                "error",
            )
            return redirect(url_for("students_directory"))

    scores = {}
    for s in subject_list(course):
        val = request.form.get(s["key"])
        if val is not None and str(val).strip() != "":
            try:
                score_num = float(val)
                scores[s["key"]] = max(0.0, min(100.0, score_num))
            except ValueError:
                scores[s["key"]] = 0.0
        else:
            scores[s["key"]] = 0.0

    total = sum(scores.values())
    records.append({
        "name": name,
        "roll_no": roll,
        "course": course,
        **scores,
        "total": round(total, 1),
        "avg": round(total / len(scores), 1) if scores else 0.0,
        "recorded_at": datetime.now().strftime("%Y-%m-%d"),
    })
    save_marks(records)
    flash(f"Student {name} (Roll: {roll}) enrolled in {course} successfully.", "success")
    return redirect(url_for("students_directory"))


@app.route("/teachers")
def teachers_view():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    teachers = storage.load_institute_teachers(inst)
    course_filter = session.get("course")
    if course_filter == "JEE":
        teachers = [
            t for t in teachers
            if t.get("subject") in ("Physics", "Chemistry", "Mathematics")
            and ("JEE" in t.get("course", "") or t.get("course") == "JEE & NEET")
        ]
    elif course_filter == "NEET":
        teachers = [
            t for t in teachers
            if t.get("subject") in ("Physics", "Chemistry", "Biology")
            and ("NEET" in t.get("course", "") or t.get("course") == "JEE & NEET")
        ]
    subject_filter = request.args.get("subject", "").strip().capitalize()
    if subject_filter and subject_filter != "All":
        filtered = [t for t in teachers if t.get("subject") == subject_filter]
    else:
        filtered = teachers
    return render_template(
        "teachers.html",
        nav="teachers",
        teachers=filtered,
        all_teachers=teachers,
        current_subject=subject_filter or "All",
        active_course=course_filter,
        active_stream=course_filter,
    )


@app.route("/teachers/add", methods=["POST"])
def add_teacher():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    active_stream = session.get("course")
    name = (request.form.get("name") or "").strip()
    subject = (request.form.get("subject") or "Physics").strip().capitalize()
    
    # Enforce stream scoping on teacher addition
    if active_stream == "JEE":
        course = "JEE"
        if subject == "Biology":
            subject = "Physics"
    elif active_stream == "NEET":
        course = "NEET"
        if subject == "Mathematics":
            subject = "Physics"
    else:
        course = (request.form.get("course") or "JEE & NEET").strip()

    email = (request.form.get("email") or "").strip()
    mobile = (request.form.get("mobile") or "").strip()
    status = (request.form.get("status") or "Active").strip()
    qualification = (request.form.get("qualification") or "").strip()
    experience = (request.form.get("experience") or "").strip()

    if not name:
        flash("Teacher name is required.", "error")
        return redirect(url_for("teachers_view"))

    storage.add_institute_teacher(inst, {
        "name": name,
        "subject": subject,
        "course": course,
        "email": email,
        "mobile": mobile,
        "status": status,
        "qualification": qualification,
        "experience": experience,
    })
    flash(f"Faculty member {name} added successfully.", "success")
    return redirect(url_for("teachers_view"))


@app.route("/teachers/edit/<teacher_id>", methods=["POST"])
def edit_teacher(teacher_id):
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    storage.update_institute_teacher(inst, teacher_id, {
        "name": request.form.get("name"),
        "subject": request.form.get("subject"),
        "course": request.form.get("course"),
        "email": request.form.get("email"),
        "mobile": request.form.get("mobile"),
        "status": request.form.get("status"),
        "qualification": request.form.get("qualification"),
        "experience": request.form.get("experience"),
    })
    flash("Faculty member details updated successfully.", "success")
    return redirect(url_for("teachers_view"))


@app.route("/teachers/delete/<teacher_id>", methods=["POST"])
def delete_teacher(teacher_id):
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    storage.delete_institute_teacher(inst, teacher_id)
    flash("Faculty member removed from directory.", "success")
    return redirect(url_for("teachers_view"))


@app.route("/examinations")
def examinations_view():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    records = load_marks()
    exams = storage.load_institute_examinations(inst, records)
    session_course = session.get("course")
    stream_filter = request.args.get("stream", "").upper()
    if not stream_filter and session_course in ("JEE", "NEET"):
        stream_filter = session_course
    elif stream_filter not in ("JEE", "NEET"):
        stream_filter = session_course if session_course in ("JEE", "NEET") else "ALL"
    if stream_filter in ("JEE", "NEET"):
        filtered = [e for e in exams if e.get("course") == stream_filter]
    else:
        filtered = exams
    return render_template(
        "examinations.html",
        nav="examinations",
        examinations=filtered,
        current_stream=stream_filter or "ALL",
        total_exams=len(exams),
        active_course=session_course,
    )


@app.route("/examinations/add", methods=["POST"])
def add_examination():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    title = (request.form.get("title") or "").strip()
    course = request.form.get("course", "JEE").upper()
    exam_date = request.form.get("date") or datetime.now().strftime("%Y-%m-%d")
    try:
        total_marks_val = float(request.form.get("total_marks") or 300)
    except ValueError:
        total_marks_val = 300.0

    if not title:
        flash("Examination title is required.", "error")
        return redirect(url_for("examinations_view"))

    exams = storage.load_institute_examinations(inst)
    exam_id = f"EXM-{secrets.token_hex(4).upper()}"
    exams.insert(0, {
        "exam_id": exam_id,
        "title": title,
        "course": course,
        "date": exam_date,
        "total_marks": total_marks_val,
        "participants": 0,
        "avg_score": 0.0,
        "highest_score": 0.0,
        "status": "Scheduled",
    })
    path = storage.institute_file_path(inst, "examinations.json")
    storage.save_json(path, exams)
    flash(f"Examination '{title}' scheduled for {exam_date}.", "success")
    return redirect(url_for("examinations_view"))


@app.route("/attendance")
def attendance_view():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    records = load_marks()
    selected_date = request.args.get("date", datetime.now().strftime("%Y-%m-%d"))
    selected_stream = request.args.get("stream", "JEE").upper()
    if selected_stream not in ("JEE", "NEET"):
        selected_stream = "JEE"

    all_attendance = storage.load_institute_attendance(inst)
    day_entries = {
        e.get("roll_no"): e.get("status")
        for e in all_attendance
        if e.get("date") == selected_date and e.get("course") == selected_stream
    }

    student_map = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        if record_course(r) == selected_stream:
            roll = str(r.get("roll_no", "")).strip()
            if roll and roll not in student_map:
                student_map[roll] = clean_name(r.get("name"))

    roster = []
    for roll, name in sorted(student_map.items(), key=lambda x: roll_sort_key({"roll_no": x[0]})):
        current_status = day_entries.get(roll, "Present")
        roster.append({
            "roll_no": roll,
            "name": name,
            "status": current_status,
        })

    summary = storage.get_attendance_summary(inst, selected_stream)
    return render_template(
        "attendance.html",
        nav="attendance",
        selected_date=selected_date,
        selected_stream=selected_stream,
        roster=roster,
        summary=summary,
    )


@app.route("/attendance/save", methods=["POST"])
def save_attendance():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    date_str = request.form.get("date") or datetime.now().strftime("%Y-%m-%d")
    course = request.form.get("stream", "JEE").upper()
    if course not in ("JEE", "NEET"):
        course = "JEE"

    records = load_marks()
    rolls = {
        str(r.get("roll_no", "")).strip()
        for r in records
        if isinstance(r, dict) and record_course(r) == course and str(r.get("roll_no", "")).strip()
    }

    entries = []
    for roll in rolls:
        status = request.form.get(f"status_{roll}", "Present")
        entries.append({"roll_no": roll, "status": status})

    storage.record_daily_attendance(inst, date_str, course, entries)
    flash(f"Attendance for {course} on {date_str} recorded successfully.", "success")
    return redirect(url_for("attendance_view", date=date_str, stream=course))


@app.route("/subjects")
def subjects_view():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    records = load_marks()
    teachers = storage.load_institute_teachers(inst)

    def teacher_for(subj):
        matches = [t["name"] for t in teachers if t.get("subject", "").lower() == subj.lower()]
        return matches[0] if matches else "Faculty Assigned"

    jee_records = for_course(records, "JEE")
    jee_students = len({str(r.get("roll_no")) for r in jee_records})
    jee_phy = round(sum(subject_score(r, "physics") for r in jee_records) / len(jee_records), 1) if jee_records else 0.0
    jee_chem = round(sum(subject_score(r, "chemistry") for r in jee_records) / len(jee_records), 1) if jee_records else 0.0
    jee_math = round(sum(subject_score(r, "mathematics") for r in jee_records) / len(jee_records), 1) if jee_records else 0.0

    neet_records = for_course(records, "NEET")
    neet_students = len({str(r.get("roll_no")) for r in neet_records})
    neet_phy = round(sum(subject_score(r, "physics") for r in neet_records) / len(neet_records), 1) if neet_records else 0.0
    neet_chem = round(sum(subject_score(r, "chemistry") for r in neet_records) / len(neet_records), 1) if neet_records else 0.0
    neet_bio = round(sum(subject_score(r, "biology") for r in neet_records) / len(neet_records), 1) if neet_records else 0.0

    jee_curriculum = [
        {"name": "Physics", "key": "physics", "faculty": teacher_for("Physics"), "students": jee_students, "avg": jee_phy, "topics": "Mechanics, Electrodynamics, Optics, Thermodynamics, Modern Physics", "icon": "zap"},
        {"name": "Chemistry", "key": "chemistry", "faculty": teacher_for("Chemistry"), "students": jee_students, "avg": jee_chem, "topics": "Physical Chemistry, Organic Synthesis, Inorganic Coordination, Kinetics", "icon": "flask-conical"},
        {"name": "Mathematics", "key": "mathematics", "faculty": teacher_for("Mathematics"), "students": jee_students, "avg": jee_math, "topics": "Calculus, Vectors & 3D Geometry, Algebra, Trigonometry, Coordinate Geometry", "icon": "binary"},
    ]

    neet_curriculum = [
        {"name": "Physics", "key": "physics", "faculty": teacher_for("Physics"), "students": neet_students, "avg": neet_phy, "topics": "Mechanics, Thermal Physics, Wave Optics, Nuclear Physics, Electrostatics", "icon": "zap"},
        {"name": "Chemistry", "key": "chemistry", "faculty": teacher_for("Chemistry"), "students": neet_students, "avg": neet_chem, "topics": "Biomolecules, Hydrocarbons, Periodic Classification, Chemical Bonding", "icon": "flask-conical"},
        {"name": "Biology", "key": "biology", "faculty": teacher_for("Biology"), "students": neet_students, "avg": neet_bio, "topics": "Botany, Zoology, Human Physiology, Genetics & Evolution, Ecology", "icon": "dna"},
    ]

    return render_template(
        "subjects.html",
        nav="subjects",
        jee_curriculum=jee_curriculum,
        neet_curriculum=neet_curriculum,
        teachers=teachers,
        active_course=session.get("course"),
    )


@app.route("/performance-analytics")
def performance_analytics():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    stream = request.args.get("stream") or session.get("course") or "JEE"
    if stream not in COURSES:
        stream = "JEE"
    session["course"] = stream
    records = load_marks()
    context = analysis_context(records, stream)
    context["nav"] = "performance"
    context["course_meta"] = course_meta(stream)
    context["active_course"] = stream
    return render_template("analysis.html", **context)


@app.route("/reports")
def reports_hub():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    records = load_marks()
    session_course = session.get("course")
    stream = request.args.get("stream", "").upper()
    if not stream and session_course in ("JEE", "NEET"):
        stream = session_course
    elif stream not in ("JEE", "NEET"):
        stream = session_course if session_course in ("JEE", "NEET") else "ALL"

    def build_merit(c):
        displays = latest_displays(records, c)
        ranked = sorted(displays, key=lambda d: d["avg"], reverse=True)
        for idx, row in enumerate(ranked):
            row["rank"] = idx + 1
            grade, _, standing, _ = grade_for(row["avg"])
            row["grade"] = grade
            row["standing"] = standing
            row["course"] = c
        return ranked

    jee_merit = build_merit("JEE")
    neet_merit = build_merit("NEET")
    combined = sorted(jee_merit + neet_merit, key=lambda d: d["avg"], reverse=True)

    if stream == "JEE":
        displayed_merit = jee_merit
    elif stream == "NEET":
        displayed_merit = neet_merit
    else:
        displayed_merit = combined

    return render_template(
        "reports.html",
        nav="reports",
        merit_list=displayed_merit,
        jee_merit=jee_merit,
        neet_merit=neet_merit,
        current_stream=stream,
        active_course=session_course,
    )


@app.route("/subscription")
def subscription_hub():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    sub = ctx["subscription"]
    payments = storage.get_institute_payments(inst["institute_id"])
    records = load_marks()
    unique_count = len({
        (record_course(r), str(r.get("roll_no", "")).strip())
        for r in records
        if isinstance(r, dict) and str(r.get("roll_no", "")).strip()
    })
    plans = storage.get_plans(include_inactive=False)
    return render_template(
        "subscription_hub.html",
        nav="subscription",
        institute=inst,
        subscription=sub,
        payments=payments[:5],
        student_count=unique_count,
        plans=plans,
    )


@app.route("/payment-history")
def payment_history():
    blocked, ctx = security.require_active_institute()
    if blocked:
        return blocked
    inst = ctx["institute"]
    sub = ctx["subscription"]
    payments = storage.get_institute_payments(inst["institute_id"])
    return render_template(
        "payment_history.html",
        nav="payment-history",
        institute=inst,
        subscription=sub,
        payments=payments,
    )


@app.route("/institute-settings")
def institute_settings():
    return redirect(url_for("sub.account_settings"))


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true")
