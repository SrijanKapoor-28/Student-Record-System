"""Separate Super Admin authentication, verification dashboard, plan management, QR settings, and audit logs."""

from datetime import timedelta
import os

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import security
import storage

admin_bp = Blueprint("admin", __name__, url_prefix="/super-admin")


def _refresh_all_expiries():
    """Ensure all ACTIVE subscriptions past expiry_date are marked EXPIRED."""
    with storage.storage_lock():
        subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
        institutes = storage.load_json(storage.data_path("institutes.json"), {})
        now = storage.now_dt()
        changed = False
        for sub in subscriptions.values():
            if sub.get("status") == "ACTIVE" and sub.get("expiry_date"):
                exp = storage.parse_dt(sub["expiry_date"])
                if exp and now > exp:
                    sub["status"] = "EXPIRED"
                    sub["updated_at"] = storage.now_str()
                    inst_id = sub.get("institute_id")
                    if inst_id in institutes and institutes[inst_id].get("status") == "ACTIVE":
                        institutes[inst_id]["status"] = "EXPIRED"
                        institutes[inst_id]["updated_at"] = storage.now_str()
                    changed = True
        if changed:
            storage.save_json(storage.data_path("subscriptions.json"), subscriptions)
            storage.save_json(storage.data_path("institutes.json"), institutes)


@admin_bp.route("/login", methods=["GET", "POST"])
def super_admin_login():
    if security.is_super_admin():
        return redirect(url_for("admin.dashboard"))

    error = None
    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        password = request.form.get("password") or ""
        ok, err_msg = security.verify_super_admin_credentials(email, password)
        if ok:
            session["super_admin_authenticated"] = True
            session["super_admin_email"] = storage.normalize_email(email)
            session["super_admin_name"] = os.environ.get("SUPER_ADMIN_NAME", "Platform Super Admin")
            storage.append_audit_log(
                action="SUPER_ADMIN_LOGIN",
                actor_type="super_admin",
                actor_email=session["super_admin_email"],
                details="Super Admin signed in.",
            )
            return redirect(url_for("admin.dashboard"))
        error = err_msg

    return render_template("super_admin_login.html", error=error)


@admin_bp.route("/logout", methods=["GET", "POST"])
def super_admin_logout():
    security.clear_super_admin_session()
    flash("Signed out of Super Admin console.", "info")
    return redirect(url_for("admin.super_admin_login"))


@admin_bp.route("")
@admin_bp.route("/")
@admin_bp.route("/dashboard")
def dashboard():
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    _refresh_all_expiries()

    institutes = storage.load_json(storage.data_path("institutes.json"), {})
    subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
    payments = storage.load_json(storage.data_path("payments.json"), {})

    now = storage.now_dt()
    active_subs = [s for s in subscriptions.values() if s.get("status") == "ACTIVE"]
    expiring_subs = []
    for s in active_subs:
        exp = storage.parse_dt(s.get("expiry_date"))
        if exp:
            days_left = (exp - now).days
            if 0 <= days_left <= 15:
                inst = institutes.get(s.get("institute_id"), {})
                expiring_subs.append({
                    **s,
                    "institute_name": inst.get("institute_name", "Unknown"),
                    "email": inst.get("email", ""),
                    "days_left": days_left,
                })
    expiring_subs.sort(key=lambda item: item["days_left"])

    payment_list = list(payments.values())
    pending_count = sum(1 for p in payment_list if p.get("status") == "PENDING_VERIFICATION")
    verified_count = sum(1 for p in payment_list if p.get("status") == "VERIFIED")
    rejected_count = sum(1 for p in payment_list if p.get("status") == "REJECTED")
    verified_revenue = sum(float(p.get("amount_submitted") or 0) for p in payment_list if p.get("status") == "VERIFIED")

    stats = {
        "total_institutes": len(institutes),
        "active_subscriptions": len(active_subs),
        "pending_verifications": pending_count,
        "verified_payments": verified_count,
        "rejected_payments": rejected_count,
        "total_verified_revenue": verified_revenue,
        "expiring_subscriptions": len(expiring_subs),
    }

    q = (request.args.get("q") or "").strip().lower()
    status_filter = (request.args.get("status") or "ALL").strip().upper()
    plan_filter = (request.args.get("plan") or "ALL").strip().upper()
    date_filter = (request.args.get("payment_date") or "").strip()

    rows = []
    for p in payment_list:
        inst = institutes.get(p.get("institute_id"), {})
        sub = subscriptions.get(p.get("subscription_id"), {})
        row = {
            **p,
            "institute_name": inst.get("institute_name", "Unknown Institute"),
            "owner_name": inst.get("owner_name", ""),
            "email": inst.get("email", ""),
            "mobile": inst.get("mobile", ""),
            "sub_status": sub.get("status", ""),
        }
        if q:
            haystack = " ".join([
                row["institute_name"],
                row.get("institute_id") or "",
                row["owner_name"],
                row["email"],
                row.get("transaction_id") or "",
                row.get("payment_reference") or "",
            ]).lower()
            if q not in haystack:
                continue
        if status_filter != "ALL" and row.get("status") != status_filter:
            continue
        if plan_filter != "ALL" and (row.get("plan_code") or "").upper() != plan_filter:
            continue
        if date_filter and row.get("payment_date") != date_filter:
            continue
        rows.append(row)

    # Show PENDING_VERIFICATION first, then newest submissions
    priority = {"PENDING_VERIFICATION": 0, "REJECTED": 1, "VERIFIED": 2}
    rows.sort(key=lambda r: (priority.get(r.get("status"), 9), r.get("submitted_at") or ""), reverse=False)
    rows.sort(key=lambda r: r.get("submitted_at") or "", reverse=True)
    rows.sort(key=lambda r: priority.get(r.get("status"), 9))

    return render_template(
        "super_admin_dashboard.html",
        nav="dashboard",
        stats=stats,
        payments=rows,
        expiring_list=expiring_subs,
        filters={
            "q": request.args.get("q") or "",
            "status": status_filter,
            "plan": plan_filter,
            "payment_date": date_filter,
        },
        plans=storage.get_plans(include_inactive=True),
        format_inr=storage.format_inr,
    )


@admin_bp.route("/payments/<payment_id>/approve", methods=["POST"])
def approve_payment(payment_id):
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    admin_email = session.get("super_admin_email", "super_admin")
    error = None

    with storage.storage_lock():
        payments = storage.load_json(storage.data_path("payments.json"), {})
        subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
        institutes = storage.load_json(storage.data_path("institutes.json"), {})

        payment = payments.get(payment_id)
        if not payment:
            error = "Payment record not found."
        elif payment.get("status") != "PENDING_VERIFICATION":
            error = f"Payment is already {payment.get('status')} and cannot be approved again."
        else:
            sub = subscriptions.get(payment.get("subscription_id"))
            inst = institutes.get(payment.get("institute_id"))
            if not sub or not inst or sub.get("institute_id") != inst.get("institute_id"):
                error = "Associated subscription or institute record is missing or inconsistent."
            elif sub.get("expected_amount") is None or not storage.money_equal(payment.get("amount_submitted"), sub.get("expected_amount")):
                error = "Submitted amount does not match the subscription's expected amount."
            else:
                norm_utr = storage.normalize_utr(payment.get("transaction_id"))
                utr_reused = any(
                    pid != payment_id
                    and storage.normalize_utr(other.get("transaction_id")) == norm_utr
                    and other.get("status") == "VERIFIED"
                    for pid, other in payments.items()
                )
                if utr_reused:
                    error = f"UTR {norm_utr} has already been verified for another subscription."

            if not error:
                ts = storage.now_str()
                start_dt = storage.now_dt()
                duration_days = int(sub.get("duration_days") or 30)
                expiry_dt = start_dt + timedelta(days=duration_days)
                start_str = start_dt.strftime("%Y-%m-%d %H:%M:%S")
                expiry_str = expiry_dt.strftime("%Y-%m-%d %H:%M:%S")

                payment["status"] = "VERIFIED"
                payment["verified_by"] = admin_email
                payment["verified_at"] = ts
                payment["rejection_reason"] = None

                sub["status"] = "ACTIVE"
                sub["start_date"] = start_str
                sub["expiry_date"] = expiry_str
                sub["activated_at"] = ts
                sub["activated_by"] = admin_email
                sub["updated_at"] = ts

                inst["status"] = "ACTIVE"
                inst["updated_at"] = ts

                storage.save_json(storage.data_path("payments.json"), payments)
                storage.save_json(storage.data_path("subscriptions.json"), subscriptions)
                storage.save_json(storage.data_path("institutes.json"), institutes)

    if error:
        flash(error, "error")
        return redirect(url_for("admin.dashboard"))

    storage.add_notification(
        inst["institute_id"],
        "Subscription Activated",
        (
            f"Your payment (UTR: {payment['transaction_id']}) for {sub['plan_name']} "
            f"({sub['billing_cycle']}) has been verified. Your subscription is ACTIVE until {sub['expiry_date'][:10]}."
        ),
        level="success",
    )
    storage.append_audit_log(
        action="PAYMENT_APPROVED",
        actor_type="super_admin",
        actor_email=admin_email,
        institute_id=inst["institute_id"],
        subscription_id=sub["subscription_id"],
        payment_id=payment_id,
        transaction_id=payment["transaction_id"],
        amount=payment["amount_submitted"],
        details=f"Verified UTR {payment['transaction_id']} and activated {sub['plan_code']} until {sub['expiry_date']}.",
    )
    flash(f"Payment {payment['transaction_id']} approved and {inst['institute_name']} activated.", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/payments/<payment_id>/reject", methods=["POST"])
def reject_payment(payment_id):
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    reason = (request.form.get("rejection_reason") or "").strip()
    if not reason or len(reason) < 3:
        flash("A rejection reason (at least 3 characters) is required.", "error")
        return redirect(url_for("admin.dashboard"))

    admin_email = session.get("super_admin_email", "super_admin")
    error = None

    with storage.storage_lock():
        payments = storage.load_json(storage.data_path("payments.json"), {})
        subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
        institutes = storage.load_json(storage.data_path("institutes.json"), {})

        payment = payments.get(payment_id)
        if not payment:
            error = "Payment record not found."
        elif payment.get("status") != "PENDING_VERIFICATION":
            error = f"Payment is already {payment.get('status')} and cannot be rejected."
        else:
            sub = subscriptions.get(payment.get("subscription_id"))
            inst = institutes.get(payment.get("institute_id"))
            ts = storage.now_str()

            payment["status"] = "REJECTED"
            payment["rejection_reason"] = reason
            payment["rejected_by"] = admin_email
            payment["rejected_at"] = ts

            if sub and sub.get("status") != "ACTIVE":
                sub["status"] = "REJECTED"
                sub["updated_at"] = ts
            if inst and inst.get("status") != "ACTIVE":
                inst["status"] = "REJECTED"
                inst["updated_at"] = ts

            storage.save_json(storage.data_path("payments.json"), payments)
            storage.save_json(storage.data_path("subscriptions.json"), subscriptions)
            storage.save_json(storage.data_path("institutes.json"), institutes)

    if error:
        flash(error, "error")
        return redirect(url_for("admin.dashboard"))

    storage.add_notification(
        payment["institute_id"],
        "Payment Verification Rejected",
        f"Payment (UTR: {payment['transaction_id']}) was rejected. Reason: {reason}. You may submit a corrected payment.",
        level="danger",
    )
    storage.append_audit_log(
        action="PAYMENT_REJECTED",
        actor_type="super_admin",
        actor_email=admin_email,
        institute_id=payment["institute_id"],
        subscription_id=payment["subscription_id"],
        payment_id=payment_id,
        transaction_id=payment["transaction_id"],
        amount=payment["amount_submitted"],
        details=f"Rejected UTR {payment['transaction_id']}. Reason: {reason}",
    )
    flash(f"Payment {payment['transaction_id']} rejected.", "info")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/institutes")
def institutes_list():
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    _refresh_all_expiries()
    institutes = storage.load_json(storage.data_path("institutes.json"), {})
    subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})

    rows = []
    for inst_id, inst in institutes.items():
        inst_subs = [s for s in subscriptions.values() if s.get("institute_id") == inst_id]
        inst_subs.sort(key=lambda s: s.get("created_at") or "", reverse=True)
        latest_sub = next((s for s in inst_subs if s.get("status") == "ACTIVE"), inst_subs[0] if inst_subs else None)
        student_count = storage.count_institute_students(inst)
        rows.append({
            **inst,
            "subscription": latest_sub,
            "student_count": student_count,
        })
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)

    return render_template(
        "super_admin_institutes.html",
        nav="institutes",
        institutes=rows,
        format_inr=storage.format_inr,
    )


@admin_bp.route("/subscriptions/<subscription_id>/quote", methods=["POST"])
def update_custom_quote(subscription_id):
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    raw_amount = (request.form.get("expected_amount") or "").strip()
    raw_limit = (request.form.get("student_limit") or "").strip()
    raw_days = (request.form.get("duration_days") or "").strip()

    parsed_amount = storage.parse_money(raw_amount)
    if parsed_amount is None:
        flash("Negotiated amount must be a positive number.", "error")
        return redirect(url_for("admin.institutes_list"))

    try:
        student_limit = int(raw_limit)
        duration_days = int(raw_days)
    except ValueError:
        flash("Student limit and duration days must be whole numbers.", "error")
        return redirect(url_for("admin.institutes_list"))

    if student_limit < 1 or duration_days < 1:
        flash("Student limit and duration days must be at least 1.", "error")
        return redirect(url_for("admin.institutes_list"))

    admin_email = session.get("super_admin_email", "super_admin")
    with storage.storage_lock():
        subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
        sub = subscriptions.get(subscription_id)
        if not sub:
            flash("Subscription not found.", "error")
            return redirect(url_for("admin.institutes_list"))

        sub["expected_amount"] = float(parsed_amount)
        sub["student_limit"] = student_limit
        sub["duration_days"] = duration_days
        sub["is_custom_quote"] = False
        sub["updated_at"] = storage.now_str()
        storage.save_json(storage.data_path("subscriptions.json"), subscriptions)

    storage.add_notification(
        sub["institute_id"],
        "Custom Quote Assigned",
        (
            f"Your {sub['plan_name']} quote is ready: {storage.format_inr(parsed_amount)} for "
            f"{duration_days} days with a limit of {student_limit} students. You can now pay via PhonePe QR."
        ),
        level="info",
    )
    storage.append_audit_log(
        action="ENTERPRISE_QUOTE_UPDATED",
        actor_type="super_admin",
        actor_email=admin_email,
        institute_id=sub["institute_id"],
        subscription_id=subscription_id,
        amount=float(parsed_amount),
        details=f"Set quote {storage.format_inr(parsed_amount)}, limit {student_limit} students, {duration_days} days.",
    )
    flash("Negotiated quote and student capacity updated.", "success")
    return redirect(url_for("admin.institutes_list"))


@admin_bp.route("/plans", methods=["GET", "POST"])
def manage_plans():
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    if request.method == "POST":
        plan_code = (request.form.get("plan_code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        description = (request.form.get("description") or "").strip()
        is_custom = request.form.get("is_custom") == "on"
        active = request.form.get("active") == "on"
        raw_monthly = (request.form.get("monthly_price") or "").strip()
        raw_yearly = (request.form.get("yearly_price") or "").strip()
        raw_m_days = (request.form.get("monthly_duration_days") or "").strip()
        raw_y_days = (request.form.get("yearly_duration_days") or "").strip()
        raw_limit = (request.form.get("student_limit") or "").strip()
        features_raw = request.form.get("features") or ""

        error = None
        if not name:
            error = "Plan name is required."

        monthly_price = None
        yearly_price = None
        if raw_monthly:
            parsed = storage.parse_money(raw_monthly)
            if parsed is None:
                error = "Monthly price must be a positive number."
            else:
                monthly_price = float(parsed)
        elif not is_custom:
            error = "Monthly price is required for non-custom plans."

        if not error:
            if raw_yearly:
                parsed = storage.parse_money(raw_yearly)
                if parsed is None:
                    error = "Yearly price must be a positive number."
                else:
                    yearly_price = float(parsed)
            elif not is_custom:
                error = "Yearly price is required for non-custom plans."

        student_limit = None
        if not error:
            if raw_limit:
                try:
                    student_limit = int(raw_limit)
                    if student_limit < 1:
                        error = "Student limit must be at least 1."
                except ValueError:
                    error = "Student limit must be a whole number."
            elif not is_custom:
                error = "Student limit is required for non-custom plans."

        if not error:
            try:
                monthly_days = int(raw_m_days)
                yearly_days = int(raw_y_days)
                if monthly_days < 1 or yearly_days < 1:
                    error = "Duration days must be at least 1."
            except ValueError:
                error = "Duration days must be whole numbers."

        if error:
            flash(error, "error")
            return redirect(url_for("admin.manage_plans"))

        features = [line.strip() for line in features_raw.splitlines() if line.strip()]

        with storage.storage_lock():
            plans = storage.load_json(storage.data_path("plans.json"), storage.DEFAULT_PLANS)
            if plan_code not in plans:
                flash("Unknown plan code.", "error")
                return redirect(url_for("admin.manage_plans"))
            plans[plan_code].update({
                "name": name,
                "description": description,
                "monthly_price": monthly_price,
                "yearly_price": yearly_price,
                "monthly_duration_days": monthly_days,
                "yearly_duration_days": yearly_days,
                "student_limit": student_limit,
                "is_custom": is_custom,
                "active": active,
                "features": features,
            })
            storage.save_json(storage.data_path("plans.json"), plans)

        storage.append_audit_log(
            action="PLAN_UPDATED",
            actor_type="super_admin",
            actor_email=session.get("super_admin_email", "super_admin"),
            details=f"Updated {plan_code}: monthly={monthly_price}, yearly={yearly_price}, limit={student_limit}, custom={is_custom}, active={active}.",
        )
        flash(f"{name} plan configuration saved.", "success")
        return redirect(url_for("admin.manage_plans"))

    return render_template(
        "super_admin_plans.html",
        nav="plans",
        plans=storage.get_plans(include_inactive=True),
        format_inr=storage.format_inr,
    )


@admin_bp.route("/qr-settings", methods=["GET", "POST"])
def qr_settings():
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    settings = storage.get_settings()

    if request.method == "POST":
        action = request.form.get("action") or "save_qr"
        admin_email = session.get("super_admin_email", "super_admin")

        if action == "remove_qr":
            old_name = settings.get("qr_filename")
            with storage.storage_lock():
                settings = storage.get_settings()
                settings["qr_filename"] = None
                settings["qr_original_name"] = None
                settings["qr_updated_at"] = storage.now_str()
                storage.save_json(storage.data_path("settings.json"), settings)
            if old_name:
                old_path = os.path.join(storage.qr_dir(), os.path.basename(old_name))
                if os.path.exists(old_path):
                    os.remove(old_path)
            storage.append_audit_log(
                action="QR_REMOVED",
                actor_type="super_admin",
                actor_email=admin_email,
                details="Removed PhonePe QR image.",
            )
            flash("PhonePe QR image removed.", "info")
            return redirect(url_for("admin.qr_settings"))

        merchant_name = (request.form.get("merchant_name") or "").strip() or "Coaching Institute Portal"
        upi_id = (request.form.get("upi_id") or "").strip()
        instructions = (request.form.get("instructions") or "").strip()
        qr_file = request.files.get("qr_image")

        if upi_id and not security.UPI_ID_RE.match(upi_id):
            flash("Enter a valid UPI ID (e.g. merchant@ybl) or leave it blank.", "error")
            return redirect(url_for("admin.qr_settings"))

        new_filename = None
        if qr_file and qr_file.filename:
            try:
                new_filename = storage.validate_and_save_image(
                    qr_file,
                    storage.qr_dir(),
                    prefix="phonepe_qr",
                )
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("admin.qr_settings"))

        old_filename = settings.get("qr_filename")
        with storage.storage_lock():
            settings = storage.get_settings()
            settings["merchant_name"] = merchant_name
            settings["upi_id"] = upi_id
            if instructions:
                settings["instructions"] = instructions
            if new_filename:
                settings["qr_filename"] = new_filename
                settings["qr_original_name"] = os.path.basename(qr_file.filename)
                settings["qr_updated_at"] = storage.now_str()
            storage.save_json(storage.data_path("settings.json"), settings)

        if new_filename and old_filename and old_filename != new_filename:
            old_path = os.path.join(storage.qr_dir(), os.path.basename(old_filename))
            if os.path.exists(old_path):
                os.remove(old_path)

        storage.append_audit_log(
            action="QR_UPDATED",
            actor_type="super_admin",
            actor_email=admin_email,
            details=f"Updated QR settings (new_image={bool(new_filename)}, upi_id={upi_id or 'none'}).",
        )
        flash("PhonePe QR settings saved successfully.", "success")
        return redirect(url_for("admin.qr_settings"))

    qr_available = bool(
        settings.get("qr_filename")
        and os.path.exists(os.path.join(storage.qr_dir(), settings["qr_filename"]))
    )
    return render_template(
        "super_admin_qr.html",
        nav="qr",
        settings=settings,
        qr_available=qr_available,
    )


@admin_bp.route("/audit-log")
def audit_log():
    blocked = security.require_super_admin()
    if blocked:
        return blocked

    history = storage.load_json(storage.data_path("verification_history.json"), [])
    action_filter = (request.args.get("action") or "ALL").strip().upper()
    q = (request.args.get("q") or "").strip().lower()

    rows = []
    for item in reversed(history):
        if action_filter != "ALL" and item.get("action") != action_filter:
            continue
        if q:
            text = " ".join([
                str(item.get("action") or ""),
                str(item.get("actor_email") or ""),
                str(item.get("institute_id") or ""),
                str(item.get("transaction_id") or ""),
                str(item.get("details") or ""),
            ]).lower()
            if q not in text:
                continue
        rows.append(item)

    actions = sorted({item.get("action") for item in history if item.get("action")})
    return render_template(
        "super_admin_audit.html",
        nav="audit",
        logs=rows,
        actions=actions,
        filters={"action": action_filter, "q": request.args.get("q") or ""},
        format_inr=storage.format_inr,
    )

