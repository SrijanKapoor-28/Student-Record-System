"""Thread-safe JSON storage, domain helpers, and file upload validation."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import os
import re
import secrets
import threading
import uuid

from PIL import Image, UnidentifiedImageError
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

STORAGE_LOCK = threading.RLock()

PATHS = {
    "data_dir": os.path.join(BASE_DIR, "data"),
    "uploads_dir": os.path.join(BASE_DIR, "uploads"),
    "legacy_users_file": os.path.join(BASE_DIR, "static", "idpass.json"),
}

ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ALLOWED_PIL_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB

PAYMENT_STATUSES = {
    "PENDING_PAYMENT",
    "PENDING_VERIFICATION",
    "VERIFIED",
    "REJECTED",
}

DEFAULT_PLANS = {
    "BASIC": {
        "code": "BASIC",
        "name": "Basic",
        "description": "Essential JEE & NEET student performance tracking for growing coaching centres.",
        "monthly_price": 999.0,
        "yearly_price": 9990.0,
        "monthly_duration_days": 30,
        "yearly_duration_days": 365,
        "student_limit": 100,
        "is_custom": False,
        "active": True,
        "sort_order": 1,
        "features": [
            "Separate JEE & NEET academic streams",
            "Maximum 100 unique students",
            "Individual student trend charts & report cards",
            "Class performance histograms & grade mix",
        ],
    },
    "PROFESSIONAL": {
        "code": "PROFESSIONAL",
        "name": "Professional",
        "description": "High-capacity batch analytics and performance tracking for established institutes.",
        "monthly_price": 1999.0,
        "yearly_price": 19990.0,
        "monthly_duration_days": 30,
        "yearly_duration_days": 365,
        "student_limit": 500,
        "is_custom": False,
        "active": True,
        "sort_order": 2,
        "features": [
            "Separate JEE & NEET academic streams",
            "Maximum 500 unique students",
            "Full class distributions, trends & report cards",
            "Priority verification & renewal reminders",
        ],
    },
    "ENTERPRISE": {
        "code": "ENTERPRISE",
        "name": "Enterprise",
        "description": "Custom pricing and negotiated student capacity for large coaching networks.",
        "monthly_price": None,
        "yearly_price": None,
        "monthly_duration_days": 30,
        "yearly_duration_days": 365,
        "student_limit": None,
        "is_custom": True,
        "active": True,
        "sort_order": 3,
        "features": [
            "Custom negotiated pricing & billing terms",
            "Negotiated student capacity",
            "Separate JEE & NEET streams across batches",
            "Dedicated onboarding & custom quote setup",
        ],
    },
}

DEFAULT_SETTINGS = {
    "qr_filename": None,
    "qr_original_name": None,
    "qr_updated_at": None,
    "upi_id": "",
    "merchant_name": os.environ.get("DEFAULT_UPI_MERCHANT_NAME", "Coaching Institute Portal"),
    "instructions": (
        "1. Open PhonePe, Google Pay, Paytm, or any BHIM UPI application.\n"
        "2. Scan the PhonePe QR code displayed on this page.\n"
        "3. Enter and pay the exact payable amount shown for your subscription.\n"
        "4. Copy the 12-digit UTR / UPI Transaction ID from your payment receipt.\n"
        "5. Submit your payment details on the Payment Submission page for manual verification."
    ),
}


def configure_storage(data_dir=None, uploads_dir=None, legacy_users_file=None):
    """Override storage directories (primarily used in automated tests)."""
    with STORAGE_LOCK:
        if data_dir is not None:
            PATHS["data_dir"] = data_dir
        if uploads_dir is not None:
            PATHS["uploads_dir"] = uploads_dir
        if legacy_users_file is not None:
            PATHS["legacy_users_file"] = legacy_users_file
        ensure_initialized()


def data_path(filename):
    return os.path.join(PATHS["data_dir"], filename)


def qr_dir():
    return os.path.join(PATHS["uploads_dir"], "qr")


def screenshots_dir():
    return os.path.join(PATHS["uploads_dir"], "screenshots")


def records_dir(institute_id):
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(institute_id))
    return os.path.join(PATHS["data_dir"], "records", safe_id)


def charts_dir(institute_id):
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(institute_id))
    return os.path.join(PATHS["data_dir"], "charts", safe_id)


def institute_marks_paths(institute):
    """Return (folder, json_path) for an institute's student marks, preserving legacy paths."""
    if not institute:
        return None, None
    if institute.get("is_legacy") and institute.get("legacy_folder"):
        parts = [p for p in institute["legacy_folder"].replace("\\", "/").split("/") if p]
        folder = os.path.join(BASE_DIR, *parts)
    else:
        folder = records_dir(institute["institute_id"])
    return folder, os.path.join(folder, "students_marks.json")


def count_institute_students(institute):
    """Count unique students across JEE and NEET streams for an institute."""
    _, path = institute_marks_paths(institute)
    if not path or not os.path.exists(path):
        return 0
    records = load_json(path, [])
    if not isinstance(records, list):
        return 0
    unique = set()
    for rec in records:
        if not isinstance(rec, dict):
            continue
        roll = str(rec.get("roll_no", "")).strip()
        if not roll:
            continue
        course = rec.get("course")
        if course not in ("JEE", "NEET"):
            has_bio = rec.get("biology") not in (None, "")
            has_math = rec.get("mathematics") not in (None, "") or rec.get("math") not in (None, "")
            course = "NEET" if (has_bio and not has_math) else "JEE"
        unique.add((course, roll))
    return len(unique)


@contextmanager
def storage_lock():
    with STORAGE_LOCK:
        yield


def now_dt():
    return datetime.now()


def now_str():
    return now_dt().strftime("%Y-%m-%d %H:%M:%S")


def parse_dt(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value), fmt)
        except ValueError:
            continue
    return None


def load_json(path, default):
    with STORAGE_LOCK:
        if not os.path.exists(path):
            return json.loads(json.dumps(default))
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return json.loads(json.dumps(default))
        return data


def save_json(path, data):
    with STORAGE_LOCK:
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        tmp_path = f"{path}.{uuid.uuid4().hex}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        os.replace(tmp_path, path)


def normalize_email(email):
    return (email or "").strip().lower()


def normalize_utr(utr):
    return re.sub(r"\s+", "", (utr or "").strip()).upper()


def parse_money(raw):
    try:
        dec = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite() or dec <= 0:
        return None
    return dec.quantize(Decimal("0.01"))


def money_equal(a, b):
    if a is None or b is None:
        return False
    try:
        da = Decimal(str(a)).quantize(Decimal("0.01"))
        db = Decimal(str(b)).quantize(Decimal("0.01"))
        return da == db
    except (InvalidOperation, ValueError):
        return False


def format_inr(amount):
    if amount is None:
        return "Custom Quote"
    try:
        dec = Decimal(str(amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return str(amount)
    if dec == dec.to_integral():
        return f"₹{int(dec):,}"
    return f"₹{dec:,.2f}"


def ensure_initialized():
    """Create directories, default plans, settings, and migrate legacy users safely."""
    with STORAGE_LOCK:
        for directory in (
            PATHS["data_dir"],
            PATHS["uploads_dir"],
            qr_dir(),
            screenshots_dir(),
            os.path.join(PATHS["data_dir"], "records"),
            os.path.join(PATHS["data_dir"], "charts"),
        ):
            os.makedirs(directory, exist_ok=True)

        defaults = [
            ("plans.json", DEFAULT_PLANS),
            ("institutes.json", {}),
            ("users.json", {}),
            ("subscriptions.json", {}),
            ("payments.json", {}),
            ("verification_history.json", []),
            ("settings.json", DEFAULT_SETTINGS),
            ("notifications.json", []),
        ]
        for filename, default_obj in defaults:
            path = data_path(filename)
            if not os.path.exists(path):
                save_json(path, default_obj)

        _bootstrap_legacy_users()


def _bootstrap_legacy_users():
    legacy_path = PATHS["legacy_users_file"]
    if not legacy_path or not os.path.exists(legacy_path):
        return
    try:
        with open(legacy_path, encoding="utf-8") as handle:
            legacy_users = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(legacy_users, dict):
        return

    users = load_json(data_path("users.json"), {})
    institutes = load_json(data_path("institutes.json"), {})
    subscriptions = load_json(data_path("subscriptions.json"), {})

    existing_emails = {normalize_email(u.get("email")) for u in users.values()}
    changed = False

    for username, creds in legacy_users.items():
        if not isinstance(creds, dict):
            continue
        email = normalize_email(creds.get("id"))
        raw_pass = creds.get("pass") or ""
        if not email or not raw_pass or email in existing_emails:
            continue

        suffix = f"{len(institutes) + 1:04d}"
        inst_id = f"INST-LEGACY-{suffix}"
        while inst_id in institutes:
            inst_id = f"INST-LEGACY-{secrets.token_hex(3).upper()}"

        user_id = f"USR-LEGACY-{suffix}"
        while user_id in users:
            user_id = f"USR-LEGACY-{secrets.token_hex(3).upper()}"

        sub_id = f"SUB-LEGACY-{suffix}"
        while sub_id in subscriptions:
            sub_id = f"SUB-LEGACY-{secrets.token_hex(3).upper()}"

        legacy_folder = f"static/{email.replace('@', '_').replace('.', '_')}"
        ts = now_str()
        start_dt = now_dt()
        expiry_dt = start_dt + timedelta(days=3650)

        institutes[inst_id] = {
            "institute_id": inst_id,
            "institute_name": f"{username.capitalize()} Coaching Institute",
            "owner_name": username.capitalize(),
            "email": email,
            "mobile": "Not provided",
            "address": "Legacy Migrated Account",
            "status": "ACTIVE",
            "is_legacy": True,
            "legacy_folder": legacy_folder,
            "created_at": ts,
            "updated_at": ts,
        }
        users[user_id] = {
            "user_id": user_id,
            "institute_id": inst_id,
            "name": username.capitalize(),
            "email": email,
            "mobile": "Not provided",
            "password_hash": generate_password_hash(raw_pass),
            "role": "institute_owner",
            "created_at": ts,
        }
        subscriptions[sub_id] = {
            "subscription_id": sub_id,
            "institute_id": inst_id,
            "plan_code": "PROFESSIONAL",
            "plan_name": "Professional (Legacy Active)",
            "billing_cycle": "yearly",
            "expected_amount": 0.0,
            "duration_days": 3650,
            "student_limit": 500,
            "is_custom_quote": False,
            "payment_reference": f"LEGACY-{suffix}",
            "status": "ACTIVE",
            "start_date": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "expiry_date": expiry_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "activated_at": ts,
            "activated_by": "system_legacy_migration",
            "created_at": ts,
            "updated_at": ts,
        }
        existing_emails.add(email)
        changed = True

    if changed:
        save_json(data_path("institutes.json"), institutes)
        save_json(data_path("users.json"), users)
        save_json(data_path("subscriptions.json"), subscriptions)


def get_plans(include_inactive=False):
    plans = load_json(data_path("plans.json"), DEFAULT_PLANS)
    items = [p for p in plans.values() if include_inactive or p.get("active", True)]
    items.sort(key=lambda p: (p.get("sort_order", 99), p.get("code", "")))
    return items


def get_plan(plan_code):
    plans = load_json(data_path("plans.json"), DEFAULT_PLANS)
    return plans.get((plan_code or "").strip().upper())


def calculate_plan_quote(plan_code, billing_cycle):
    """Server-side authoritative calculation of subscription price, duration, and limits."""
    plan = get_plan(plan_code)
    if not plan or not plan.get("active", True):
        raise ValueError("Selected subscription plan is invalid or unavailable.")
    cycle = (billing_cycle or "").strip().lower()
    if cycle not in ("monthly", "yearly"):
        raise ValueError("Billing cycle must be monthly or yearly.")

    price = plan.get("monthly_price") if cycle == "monthly" else plan.get("yearly_price")
    duration_days = (
        int(plan.get("monthly_duration_days") or 30)
        if cycle == "monthly"
        else int(plan.get("yearly_duration_days") or 365)
    )
    student_limit = plan.get("student_limit")
    if student_limit is not None:
        student_limit = int(student_limit)

    expected_amount = float(price) if price is not None else None
    return {
        "plan_code": plan["code"],
        "plan_name": plan["name"],
        "billing_cycle": cycle,
        "expected_amount": expected_amount,
        "duration_days": duration_days,
        "student_limit": student_limit,
        "is_custom_quote": bool(plan.get("is_custom")) and expected_amount is None,
    }


def generate_institute_id(institutes):
    year = now_dt().strftime("%Y")
    seq = len(institutes) + 1
    candidate = f"INST-{year}-{seq:04d}"
    while candidate in institutes:
        candidate = f"INST-{year}-{secrets.token_hex(3).upper()}"
    return candidate


def generate_record_id(prefix, existing_dict):
    year = now_dt().strftime("%Y")
    seq = len(existing_dict) + 1
    candidate = f"{prefix}-{year}-{seq:04d}"
    while candidate in existing_dict:
        candidate = f"{prefix}-{year}-{secrets.token_hex(3).upper()}"
    return candidate


def generate_payment_reference(subscriptions):
    existing_refs = {s.get("payment_reference") for s in subscriptions.values()}
    date_part = now_dt().strftime("%Y%m%d")
    for _ in range(20):
        ref = f"PAY-{date_part}-{secrets.token_hex(3).upper()}"
        if ref not in existing_refs:
            return ref
    return f"PAY-{date_part}-{uuid.uuid4().hex[:8].upper()}"


def get_user_by_email(email):
    target = normalize_email(email)
    if not target:
        return None
    users = load_json(data_path("users.json"), {})
    for user in users.values():
        if normalize_email(user.get("email")) == target:
            return user
    return None


def get_institute(institute_id):
    if not institute_id:
        return None
    institutes = load_json(data_path("institutes.json"), {})
    return institutes.get(institute_id)


def refresh_and_get_subscription(institute_id):
    """Fetch the institute's active or latest subscription, updating expiry if overdue."""
    if not institute_id:
        return None
    with STORAGE_LOCK:
        subscriptions = load_json(data_path("subscriptions.json"), {})
        inst_subs = [s for s in subscriptions.values() if s.get("institute_id") == institute_id]
        if not inst_subs:
            return None

        changed = False
        now = now_dt()
        for sub in inst_subs:
            if sub.get("status") == "ACTIVE" and sub.get("expiry_date"):
                exp = parse_dt(sub["expiry_date"])
                if exp and now > exp:
                    sub["status"] = "EXPIRED"
                    sub["updated_at"] = now_str()
                    changed = True

        if changed:
            save_json(data_path("subscriptions.json"), subscriptions)
            institutes = load_json(data_path("institutes.json"), {})
            if institute_id in institutes:
                institutes[institute_id]["status"] = "EXPIRED"
                institutes[institute_id]["updated_at"] = now_str()
                save_json(data_path("institutes.json"), institutes)

        inst_subs.sort(key=lambda s: s.get("created_at") or "", reverse=True)
        for sub in inst_subs:
            if sub.get("status") == "ACTIVE":
                return sub
        return inst_subs[0]


def get_institute_payments(institute_id):
    payments = load_json(data_path("payments.json"), {})
    rows = [p for p in payments.values() if p.get("institute_id") == institute_id]
    rows.sort(key=lambda p: p.get("submitted_at") or "", reverse=True)
    return rows


def get_latest_payment_for_subscription(subscription_id):
    if not subscription_id:
        return None
    payments = load_json(data_path("payments.json"), {})
    rows = [p for p in payments.values() if p.get("subscription_id") == subscription_id]
    rows.sort(key=lambda p: p.get("submitted_at") or "", reverse=True)
    return rows[0] if rows else None


def effective_payment_status(subscription, latest_payment):
    """Return one of PENDING_PAYMENT, PENDING_VERIFICATION, VERIFIED, REJECTED, EXPIRED."""
    if not subscription:
        return "PENDING_PAYMENT"
    sub_status = subscription.get("status")
    if sub_status == "ACTIVE":
        return "VERIFIED"
    if sub_status == "EXPIRED":
        return "EXPIRED"
    if latest_payment:
        return latest_payment.get("status") or sub_status or "PENDING_PAYMENT"
    return sub_status or "PENDING_PAYMENT"


def add_notification(institute_id, title, message, level="info"):
    with STORAGE_LOCK:
        notes = load_json(data_path("notifications.json"), [])
        notes.append({
            "notification_id": f"NTF-{uuid.uuid4().hex[:10].upper()}",
            "institute_id": institute_id,
            "type": level,
            "title": title,
            "message": message,
            "created_at": now_str(),
            "read": False,
        })
        save_json(data_path("notifications.json"), notes)


def get_institute_notifications(institute_id, limit=10):
    notes = load_json(data_path("notifications.json"), [])
    rows = [n for n in notes if n.get("institute_id") == institute_id]
    rows.sort(key=lambda n: n.get("created_at") or "", reverse=True)
    return rows[:limit]


def append_audit_log(
    action,
    actor_type,
    actor_email,
    institute_id=None,
    subscription_id=None,
    payment_id=None,
    transaction_id=None,
    amount=None,
    details="",
):
    with STORAGE_LOCK:
        history = load_json(data_path("verification_history.json"), [])
        history.append({
            "event_id": f"AUD-{uuid.uuid4().hex[:10].upper()}",
            "timestamp": now_str(),
            "action": action,
            "actor_type": actor_type,
            "actor_email": actor_email,
            "institute_id": institute_id,
            "subscription_id": subscription_id,
            "payment_id": payment_id,
            "transaction_id": transaction_id,
            "amount": amount,
            "details": details,
        })
        save_json(data_path("verification_history.json"), history)


def get_settings():
    return load_json(data_path("settings.json"), DEFAULT_SETTINGS)


def validate_and_save_image(file_storage, dest_dir, prefix, max_bytes=MAX_IMAGE_BYTES):
    """Validate an uploaded image strictly via extension, byte size, and Pillow verification."""
    if not file_storage or not file_storage.filename:
        raise ValueError("No image file was provided.")

    filename = file_storage.filename.strip()
    if "." not in filename:
        raise ValueError("Uploaded file must have a valid image extension (.png, .jpg, .jpeg, .webp).")
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("Unsupported file format. Allowed formats: PNG, JPG, JPEG, WEBP.")

    file_storage.stream.seek(0, os.SEEK_END)
    size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    if size <= 0:
        raise ValueError("Uploaded image file is empty.")
    if size > max_bytes:
        raise ValueError(f"Image file is too large. Maximum allowed size is {max_bytes // (1024 * 1024)} MB.")

    raw_bytes = file_storage.read()
    from io import BytesIO
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(BytesIO(raw_bytes)) as img2:
            pil_fmt = (img2.format or "").upper()
    except (UnidentifiedImageError, OSError, ValueError):
        raise ValueError("Uploaded file is not a valid or readable image.")

    if pil_fmt not in ALLOWED_PIL_FORMATS:
        raise ValueError("Invalid image format detected. Allowed formats: PNG, JPG, JPEG, WEBP.")

    canonical_ext = ALLOWED_PIL_FORMATS[pil_fmt]
    os.makedirs(dest_dir, exist_ok=True)
    safe_name = f"{prefix}_{uuid.uuid4().hex[:12]}.{canonical_ext}"
    full_path = os.path.join(dest_dir, safe_name)
    with open(full_path, "wb") as handle:
        handle.write(raw_bytes)
    return safe_name


# ---------------------------------------------------------------------------
# Teacher, Examination, Attendance & Analytics Stores
# ---------------------------------------------------------------------------

DEFAULT_FACULTY = [
    {
        "teacher_id": "TCH-001",
        "id": "TCH-001",
        "name": "Dr. Rajesh Sharma",
        "subject": "Physics",
        "course": "JEE & NEET",
        "email": "r.sharma@apexcoaching.edu",
        "mobile": "+91 98765 11001",
        "qualification": "Ph.D in Applied Physics (IIT Delhi)",
        "experience": "12 Years",
        "status": "Active",
        "assigned_students": 120,
    },
    {
        "teacher_id": "TCH-002",
        "id": "TCH-002",
        "name": "Prof. Sunita Verma",
        "subject": "Chemistry",
        "course": "JEE & NEET",
        "email": "s.verma@apexcoaching.edu",
        "mobile": "+91 98765 11002",
        "qualification": "M.Sc Organic Chemistry (Gold Medalist)",
        "experience": "9 Years",
        "status": "Active",
        "assigned_students": 120,
    },
    {
        "teacher_id": "TCH-003",
        "id": "TCH-003",
        "name": "Er. Amit Gupta",
        "subject": "Mathematics",
        "course": "JEE",
        "email": "a.gupta@apexcoaching.edu",
        "mobile": "+91 98765 11003",
        "qualification": "B.Tech Computer Science (IIT Bombay)",
        "experience": "8 Years",
        "status": "Active",
        "assigned_students": 80,
    },
    {
        "teacher_id": "TCH-004",
        "id": "TCH-004",
        "name": "Dr. Neha Patel",
        "subject": "Biology",
        "course": "NEET",
        "email": "n.patel@apexcoaching.edu",
        "mobile": "+91 98765 11004",
        "qualification": "MBBS, M.D. (AIIMS New Delhi)",
        "experience": "10 Years",
        "status": "Active",
        "assigned_students": 40,
    },
]


def institute_file_path(institute, filename):
    if not institute:
        return None
    inst_id = institute["institute_id"] if isinstance(institute, dict) else str(institute)
    folder = records_dir(inst_id)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, filename)


def load_institute_teachers(institute):
    if not institute:
        return []
    path = institute_file_path(institute, "teachers.json")
    with STORAGE_LOCK:
        if not os.path.exists(path):
            save_json(path, DEFAULT_FACULTY)
            return list(DEFAULT_FACULTY)
        return load_json(path, DEFAULT_FACULTY)


def save_institute_teachers(institute, teachers):
    path = institute_file_path(institute, "teachers.json")
    save_json(path, teachers)


def add_institute_teacher(institute, data):
    teachers = load_institute_teachers(institute)
    seq = len(teachers) + 1
    teacher_id = f"TCH-{seq:03d}"
    new_t = {
        "teacher_id": teacher_id,
        "id": teacher_id,
        "name": data.get("name", "").strip(),
        "subject": data.get("subject", "").strip(),
        "course": data.get("course", "JEE & NEET").strip(),
        "email": data.get("email", "").strip(),
        "mobile": data.get("mobile", "").strip(),
        "qualification": data.get("qualification", "").strip() or "M.Sc / B.Tech",
        "experience": data.get("experience", "").strip() or "3+ Years",
        "status": data.get("status", "Active"),
        "assigned_students": int(data.get("assigned_students") or 0),
        "created_at": now_str(),
    }
    teachers.append(new_t)
    save_institute_teachers(institute, teachers)
    return new_t


def update_institute_teacher(institute, teacher_id, data):
    teachers = load_institute_teachers(institute)
    for t in teachers:
        if t.get("teacher_id") == teacher_id or t.get("id") == teacher_id:
            for k in ("name", "subject", "course", "email", "mobile", "qualification", "experience", "status"):
                if k in data and data[k] is not None:
                    t[k] = str(data[k]).strip()
            if "assigned_students" in data:
                try:
                    t["assigned_students"] = int(data["assigned_students"])
                except (ValueError, TypeError):
                    pass
            t["updated_at"] = now_str()
            save_institute_teachers(institute, teachers)
            return t
    return None


def delete_institute_teacher(institute, teacher_id):
    teachers = load_institute_teachers(institute)
    filtered = [t for t in teachers if t.get("teacher_id") != teacher_id and t.get("id") != teacher_id]
    save_institute_teachers(institute, filtered)


def load_institute_attendance(institute):
    if not institute:
        return []
    path = institute_file_path(institute, "attendance.json")
    return load_json(path, [])


def save_institute_attendance(institute, attendance):
    path = institute_file_path(institute, "attendance.json")
    save_json(path, attendance)


def record_daily_attendance(institute, date_str, course, entries):
    """Save or update attendance entries for a given date and course."""
    attendance = load_institute_attendance(institute)
    # Remove existing entries for this date and course to prevent duplicates
    kept = [e for e in attendance if not (e.get("date") == date_str and e.get("course") == course)]
    for item in entries:
        kept.append({
            "date": date_str,
            "course": course,
            "roll_no": str(item.get("roll_no", "")).strip(),
            "student_name": item.get("name", "").strip(),
            "status": item.get("status", "Present"),
            "marked_at": now_str(),
        })
    save_institute_attendance(institute, kept)


def get_attendance_summary(institute, course=None):
    attendance = load_institute_attendance(institute)
    if course:
        attendance = [e for e in attendance if e.get("course") == course]
    if not attendance:
        return {"total_records": 0, "present": 0, "absent": 0, "late": 0, "percentage": 0.0}
    present = sum(1 for e in attendance if e.get("status") == "Present")
    late = sum(1 for e in attendance if e.get("status") == "Late")
    absent = sum(1 for e in attendance if e.get("status") == "Absent")
    total = len(attendance)
    rate = round(((present + late * 0.5) / total) * 100, 1) if total else 0.0
    return {
        "total_records": total,
        "present": present,
        "late": late,
        "absent": absent,
        "percentage": rate,
    }


def sync_examinations_from_marks(institute, records):
    """Group test records by date/course to form examination records automatically."""
    path = institute_file_path(institute, "examinations.json")
    existing_meta = {e.get("exam_id"): e for e in load_json(path, [])}
    groups = {}
    for r in records:
        if not isinstance(r, dict):
            continue
        c = r.get("course", "JEE")
        d = r.get("recorded_at") or now_dt().strftime("%Y-%m-%d")
        title = r.get("exam_name") or f"{c} Assessment - {d}"
        key = f"{c}_{d}"
        groups.setdefault(key, {"course": c, "date": d, "title": title, "records": []})
        groups[key]["records"].append(r)

    exams = []
    for key, grp in sorted(groups.items(), key=lambda x: x[1]["date"], reverse=True):
        recs = grp["records"]
        scores = [float(r.get("avg") or 0) for r in recs]
        totals = [float(r.get("total") or 0) for r in recs]
        exam_id = f"EXM-{key.replace('-', '_')}"
        meta = existing_meta.get(exam_id, {})
        max_possible = 300 if grp["course"] == "JEE" else 300
        exams.append({
            "exam_id": exam_id,
            "title": meta.get("title") or grp["title"],
            "course": grp["course"],
            "date": grp["date"],
            "total_marks": meta.get("total_marks") or max_possible,
            "participants": len(recs),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else 0,
            "highest_score": round(max(totals), 1) if totals else 0,
            "status": "Completed",
        })
    save_json(path, exams)
    return exams


def load_institute_examinations(institute, records=None):
    if not institute:
        return []
    path = institute_file_path(institute, "examinations.json")
    exams = load_json(path, [])
    if records is not None and not exams:
        return sync_examinations_from_marks(institute, records)
    return exams


def get_dashboard_analytics(institute, records, course_filter=None):
    """Compute enterprise metrics and chart payloads for the SaaS executive dashboard."""
    if course_filter in ("JEE", "NEET"):
        active_records = [r for r in records if r.get("course") == course_filter]
    else:
        active_records = records

    # 1. Total Students
    student_map = {}
    for r in records:
        roll = str(r.get("roll_no", "")).strip()
        c = r.get("course", "JEE")
        if roll:
            key = (c, roll)
            if key not in student_map:
                student_map[key] = {
                    "name": r.get("name") or "Unknown",
                    "roll_no": roll,
                    "course": c,
                    "email": r.get("email") or f"{roll.lower()}@student.edu",
                    "phone": r.get("phone") or "+91 98765 00000",
                    "date": r.get("recorded_at") or now_dt().strftime("%Y-%m-%d"),
                    "latest_avg": float(r.get("avg") or 0),
                    "tests_count": 1,
                }
            else:
                student_map[key]["tests_count"] += 1
                student_map[key]["latest_avg"] = float(r.get("avg") or 0)

    jee_students = sum(1 for c, roll in student_map.keys() if c == "JEE")
    neet_students = sum(1 for c, roll in student_map.keys() if c == "NEET")
    total_students = len(student_map) if not course_filter else (jee_students if course_filter == "JEE" else neet_students)

    # 2. Total Teachers
    teachers = load_institute_teachers(institute)
    active_teachers = [t for t in teachers if t.get("status") == "Active"]
    if course_filter:
        active_teachers = [t for t in active_teachers if course_filter in t.get("course", "")]

    # 3. Academic Performance Average
    all_avgs = [float(r.get("avg") or 0) for r in active_records if r.get("avg") is not None]
    overall_avg = round(sum(all_avgs) / len(all_avgs), 1) if all_avgs else 0.0

    # 4. Growth indicator
    now = now_dt()
    current_month_str = now.strftime("%Y-%m")
    new_this_month = sum(
        1 for s in student_map.values()
        if (s.get("date") or "").startswith(current_month_str)
    )

    # 5. Enrollment / Activity Line Chart (last 6 months)
    months = []
    for i in range(5, -1, -1):
        m_dt = now - timedelta(days=i * 30)
        months.append(m_dt.strftime("%b %Y"))

    month_counts = [0] * len(months)
    for r in active_records:
        r_date = r.get("recorded_at") or ""
        for idx, m_label in enumerate(months):
            # check match
            try:
                m_obj = datetime.strptime(m_label, "%b %Y")
                if r_date.startswith(m_obj.strftime("%Y-%m")):
                    month_counts[idx] += 1
            except ValueError:
                pass
    # If no historical distribution, allocate current students to current month
    if sum(month_counts) == 0 and total_students > 0:
        month_counts[-1] = total_students

    # 6. Subject-wise performance bar chart
    def subject_mean(subject_key, course_key):
        vals = [float(r.get(subject_key) or 0) for r in records if r.get("course") == course_key and r.get(subject_key) not in (None, "")]
        return round(sum(vals) / len(vals), 1) if vals else 0.0

    phy_jee = subject_mean("physics", "JEE")
    chem_jee = subject_mean("chemistry", "JEE")
    math_jee = subject_mean("mathematics", "JEE")
    phy_neet = subject_mean("physics", "NEET")
    chem_neet = subject_mean("chemistry", "NEET")
    bio_neet = subject_mean("biology", "NEET")

    # 7. Examination performance history
    exams = load_institute_examinations(institute, records)
    if course_filter:
        exams = [e for e in exams if e.get("course") == course_filter]
    exam_chart_labels = [e["title"][:16] for e in exams[:6]][::-1]
    exam_chart_values = [e["avg_score"] for e in exams[:6]][::-1]

    # 8. Attendance overview
    att_summary = get_attendance_summary(institute, course_filter)
    # If no attendance marked yet, provide clean baseline based on active student count
    if att_summary["total_records"] == 0 and total_students > 0:
        att_present = total_students
        att_absent = 0
        att_pct = 100.0
    else:
        att_present = att_summary["present"] + att_summary["late"]
        att_absent = att_summary["absent"]
        att_pct = att_summary["percentage"] if att_summary["total_records"] > 0 else 0.0

    # 9. Payment verification overview
    inst_id = institute["institute_id"] if isinstance(institute, dict) else str(institute) if institute else None
    payments = get_institute_payments(inst_id) if inst_id else []
    pmt_verified = sum(1 for p in payments if p.get("status") == "VERIFIED")
    pmt_pending = sum(1 for p in payments if p.get("status") == "PENDING_VERIFICATION")
    pmt_rejected = sum(1 for p in payments if p.get("status") == "REJECTED")

    # Subject charts and distribution scoped strictly to course_filter
    if course_filter == "JEE":
        subj_labels = ["Physics", "Chemistry", "Mathematics"]
        subj_values = [phy_jee, chem_jee, math_jee]
        dist_labels = ["Physics", "Chemistry", "Mathematics"]
        dist_values = [jee_students, jee_students, jee_students]
        scoped_students = [s for s in student_map.values() if s.get("course") == "JEE"]
        scoped_teachers = [
            t for t in teachers 
            if ("JEE" in t.get("course", "") or t.get("course") == "JEE & NEET") and t.get("subject") in ("Physics", "Chemistry", "Mathematics")
        ]
    elif course_filter == "NEET":
        subj_labels = ["Physics", "Chemistry", "Biology"]
        subj_values = [phy_neet, chem_neet, bio_neet]
        dist_labels = ["Physics", "Chemistry", "Biology"]
        dist_values = [neet_students, neet_students, neet_students]
        scoped_students = [s for s in student_map.values() if s.get("course") == "NEET"]
        scoped_teachers = [
            t for t in teachers 
            if ("NEET" in t.get("course", "") or t.get("course") == "JEE & NEET") and t.get("subject") in ("Physics", "Chemistry", "Biology")
        ]
    else:
        subj_labels = ["Physics (JEE)", "Chemistry (JEE)", "Mathematics", "Physics (NEET)", "Chemistry (NEET)", "Biology"]
        subj_values = [phy_jee, chem_jee, math_jee, phy_neet, chem_neet, bio_neet]
        dist_labels = ["JEE Stream", "NEET Stream"]
        dist_values = [jee_students, neet_students]
        scoped_students = list(student_map.values())
        scoped_teachers = teachers

    # Recent list items
    recent_students = sorted(scoped_students, key=lambda x: x["date"], reverse=True)[:5]
    recent_teachers = scoped_teachers[:5]
    recent_exams = exams[:5]
    recent_payments = payments[:5]

    return {
        "total_students": total_students,
        "jee_students": jee_students,
        "neet_students": neet_students,
        "new_this_month": new_this_month,
        "total_teachers": len(active_teachers),
        "overall_avg": overall_avg,
        "growth_pct": round((new_this_month / max(total_students, 1)) * 100, 1),
        "charts": {
            "enrollment": {"labels": months, "values": month_counts, "data": month_counts},
            "distribution": {"labels": dist_labels, "values": dist_values, "data": dist_values},
            "subjects": {
                "labels": subj_labels,
                "values": subj_values,
                "data": subj_values,
            },
            "exams": {"labels": exam_chart_labels, "values": exam_chart_values, "data": exam_chart_values},
            "attendance": {"present": att_present, "absent": att_absent, "rate": att_pct},
            "payments": {"verified": pmt_verified, "pending": pmt_pending, "rejected": pmt_rejected},
        },
        "recent": {
            "students": recent_students,
            "teachers": recent_teachers,
            "exams": recent_exams,
            "payments": recent_payments,
        },
    }
