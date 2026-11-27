"""Public plans, institute registration, PhonePe QR payment, submission, status, and account routes."""

from datetime import datetime
import os
import re

from flask import (
    Blueprint,
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import security
import storage

sub_bp = Blueprint("sub", __name__)

SUBMISSION_SUCCESS_MSG = (
    "Your payment details have been submitted successfully. "
    "Our administration team will verify your transaction. "
    "Your account will be activated once payment is confirmed."
)


def _active_qr_exists(settings):
    qr_name = settings.get("qr_filename")
    if not qr_name:
        return False
    return os.path.exists(os.path.join(storage.qr_dir(), qr_name))


def _set_institute_session(user, institute):
    security.clear_institute_session()
    session["user_email"] = user["email"]
    session["user_id"] = user["user_id"]
    session["institute_id"] = institute["institute_id"]
    session["user_role"] = user.get("role", "institute_owner")


@sub_bp.route("/plans")
def plans():
    plans_list = storage.get_plans(include_inactive=False)
    billing_cycle = request.args.get("billing_cycle", "monthly").lower()
    if billing_cycle not in ("monthly", "yearly"):
        billing_cycle = "monthly"
    return render_template(
        "plans.html",
        plans=plans_list,
        billing_cycle=billing_cycle,
        format_inr=storage.format_inr,
    )


@sub_bp.route("/create-account")
def legacy_create_account():
    return redirect(url_for("sub.plans"))


@sub_bp.route("/save-user", methods=["POST"])
def legacy_save_user():
    flash("Please select a subscription plan and complete institute registration.", "info")
    return redirect(url_for("sub.plans"))


@sub_bp.route("/register", methods=["GET", "POST"])
def register():
    plans_list = storage.get_plans(include_inactive=False)
    selected_plan = (request.values.get("plan") or request.form.get("plan_code") or "BASIC").strip().upper()
    valid_codes = {p["code"] for p in plans_list}
    if selected_plan not in valid_codes and plans_list:
        selected_plan = plans_list[0]["code"]

    selected_cycle = (request.values.get("billing_cycle") or "monthly").strip().lower()
    if selected_cycle not in ("monthly", "yearly"):
        selected_cycle = "monthly"

    form_data = {
        "institute_name": "",
        "owner_name": "",
        "email": "",
        "mobile": "",
        "address": "",
        "plan_code": selected_plan,
        "billing_cycle": selected_cycle,
    }

    if request.method == "POST":
        form_data = {
            "institute_name": (request.form.get("institute_name") or "").strip(),
            "owner_name": (request.form.get("owner_name") or "").strip(),
            "email": storage.normalize_email(request.form.get("email")),
            "mobile": re.sub(r"\s+", "", (request.form.get("mobile") or "").strip()),
            "address": (request.form.get("address") or "").strip(),
            "plan_code": (request.form.get("plan_code") or "").strip().upper(),
            "billing_cycle": (request.form.get("billing_cycle") or "").strip().lower(),
        }
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        error = None
        if not form_data["institute_name"] or len(form_data["institute_name"]) < 2:
            error = "Please enter a valid institute name."
        elif not form_data["owner_name"] or len(form_data["owner_name"]) < 2:
            error = "Please enter the institute owner's full name."
        elif not security.EMAIL_RE.match(form_data["email"]):
            error = "Please enter a valid email address."
        elif not security.MOBILE_RE.match(form_data["mobile"]):
            error = "Please enter a valid 10-digit Indian mobile number."
        elif len(password) < 6:
            error = "Password must be at least 6 characters long."
        elif password != confirm_password:
            error = "Password and Confirm Password do not match."
        elif not form_data["address"] or len(form_data["address"]) < 5:
            error = "Please enter the complete institute address."

        quote = None
        if not error:
            try:
                quote = storage.calculate_plan_quote(form_data["plan_code"], form_data["billing_cycle"])
            except ValueError as exc:
                error = str(exc)

        if not error:
            with storage.storage_lock():
                if storage.get_user_by_email(form_data["email"]):
                    error = "An account with this email address already exists."
                else:
                    institutes = storage.load_json(storage.data_path("institutes.json"), {})
                    users = storage.load_json(storage.data_path("users.json"), {})
                    subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})

                    inst_id = storage.generate_institute_id(institutes)
                    user_id = storage.generate_record_id("USR", users)
                    sub_id = storage.generate_record_id("SUB", subscriptions)
                    pay_ref = storage.generate_payment_reference(subscriptions)
                    ts = storage.now_str()

                    institute_record = {
                        "institute_id": inst_id,
                        "institute_name": form_data["institute_name"],
                        "owner_name": form_data["owner_name"],
                        "email": form_data["email"],
                        "mobile": form_data["mobile"],
                        "address": form_data["address"],
                        "status": "PENDING_PAYMENT",
                        "is_legacy": False,
                        "legacy_folder": None,
                        "created_at": ts,
                        "updated_at": ts,
                    }
                    user_record = {
                        "user_id": user_id,
                        "institute_id": inst_id,
                        "name": form_data["owner_name"],
                        "email": form_data["email"],
                        "mobile": form_data["mobile"],
                        "password_hash": generate_password_hash(password),
                        "role": "institute_owner",
                        "created_at": ts,
                    }
                    sub_record = {
                        "subscription_id": sub_id,
                        "institute_id": inst_id,
                        "plan_code": quote["plan_code"],
                        "plan_name": quote["plan_name"],
                        "billing_cycle": quote["billing_cycle"],
                        "expected_amount": quote["expected_amount"],
                        "duration_days": quote["duration_days"],
                        "student_limit": quote["student_limit"],
                        "is_custom_quote": quote["is_custom_quote"],
                        "payment_reference": pay_ref,
                        "status": "PENDING_PAYMENT",
                        "start_date": None,
                        "expiry_date": None,
                        "activated_at": None,
                        "activated_by": None,
                        "created_at": ts,
                        "updated_at": ts,
                    }

                    institutes[inst_id] = institute_record
                    users[user_id] = user_record
                    subscriptions[sub_id] = sub_record

                    storage.save_json(storage.data_path("institutes.json"), institutes)
                    storage.save_json(storage.data_path("users.json"), users)
                    storage.save_json(storage.data_path("subscriptions.json"), subscriptions)

            if not error:
                storage.add_notification(
                    inst_id,
                    "Institute Registered",
                    f"Welcome {form_data['owner_name']}. Complete your PhonePe payment for reference {pay_ref} to activate your {quote['plan_name']} plan.",
                    level="info",
                )
                storage.append_audit_log(
                    action="INSTITUTE_REGISTERED",
                    actor_type="institute_owner",
                    actor_email=form_data["email"],
                    institute_id=inst_id,
                    subscription_id=sub_id,
                    amount=quote["expected_amount"],
                    details=f"Registered {form_data['institute_name']} on {quote['plan_code']} ({quote['billing_cycle']}).",
                )
                _set_institute_session(user_record, institute_record)
                return redirect(url_for("sub.payment_page"))

        return render_template(
            "register.html",
            plans=plans_list,
            form_data=form_data,
            error=error,
            format_inr=storage.format_inr,
        )

    return render_template(
        "register.html",
        plans=plans_list,
        form_data=form_data,
        format_inr=storage.format_inr,
    )


@sub_bp.route("/payment")
def payment_page():
    blocked, ctx = security.require_institute_session()
    if blocked:
        return blocked

    settings = storage.get_settings()
    sub = ctx["subscription"]
    latest_payment = ctx["latest_payment"]
    status = ctx["status"]

    if sub and sub.get("status") == "ACTIVE":
        return redirect(url_for("sub.payment_status"))
    if status == "PENDING_VERIFICATION":
        return redirect(url_for("sub.payment_status"))

    return render_template(
        "payment.html",
        institute=ctx["institute"],
        subscription=sub,
        latest_payment=latest_payment,
        effective_status=status,
        settings=settings,
        qr_available=_active_qr_exists(settings),
        format_inr=storage.format_inr,
    )


@sub_bp.route("/payment-qr-image")
def serve_qr_image():
    settings = storage.get_settings()
    qr_name = settings.get("qr_filename")
    if not qr_name or not os.path.exists(os.path.join(storage.qr_dir(), qr_name)):
        abort(404)
    response = make_response(send_from_directory(storage.qr_dir(), qr_name))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@sub_bp.route("/payment/submit", methods=["GET", "POST"])
def payment_submit():
    blocked, ctx = security.require_institute_session()
    if blocked:
        return blocked

    institute = ctx["institute"]
    sub = ctx["subscription"]
    latest_payment = ctx["latest_payment"]
    status = ctx["status"]

    if not sub:
        flash("No active subscription request found. Please select a plan.", "error")
        return redirect(url_for("sub.plans"))

    if sub.get("status") == "ACTIVE":
        flash("Your subscription is already active.", "info")
        return redirect(url_for("sub.payment_status"))

    if status == "PENDING_VERIFICATION":
        flash("A payment is already awaiting Super Admin verification.", "info")
        return redirect(url_for("sub.payment_status"))

    if sub.get("status") == "EXPIRED":
        flash("Your subscription has expired. Please start a renewal payment first.", "info")
        return redirect(url_for("sub.payment_status"))

    form_data = {
        "transaction_id": "",
        "amount_paid": str(int(sub["expected_amount"])) if sub.get("expected_amount") is not None and float(sub["expected_amount"]).is_integer() else (str(sub["expected_amount"]) if sub.get("expected_amount") is not None else ""),
        "payment_date": storage.now_dt().strftime("%Y-%m-%d"),
        "payment_time": storage.now_dt().strftime("%H:%M"),
        "payer_name": institute.get("owner_name", ""),
        "payer_upi_id": "",
    }

    if request.method == "POST":
        if sub.get("expected_amount") is None:
            return render_template(
                "payment_submit.html",
                institute=institute,
                subscription=sub,
                latest_payment=latest_payment,
                form_data=form_data,
                error="Your Enterprise plan requires a custom quote from the Super Admin before submitting payment.",
                format_inr=storage.format_inr,
            )

        raw_utr = request.form.get("transaction_id") or ""
        norm_utr = storage.normalize_utr(raw_utr)
        raw_amount = request.form.get("amount_paid") or ""
        payment_date = (request.form.get("payment_date") or "").strip()
        payment_time = (request.form.get("payment_time") or "").strip()
        payer_name = (request.form.get("payer_name") or "").strip()
        payer_upi_id = (request.form.get("payer_upi_id") or "").strip()
        screenshot_file = request.files.get("screenshot")

        form_data = {
            "transaction_id": norm_utr,
            "amount_paid": raw_amount,
            "payment_date": payment_date,
            "payment_time": payment_time,
            "payer_name": payer_name,
            "payer_upi_id": payer_upi_id,
        }

        error = None
        parsed_amount = storage.parse_money(raw_amount)

        if not norm_utr or not security.UTR_RE.match(norm_utr):
            error = "Enter a valid UPI Transaction ID / UTR number (6 to 50 alphanumeric characters)."
        elif parsed_amount is None:
            error = "Enter a valid positive numeric payment amount."
        elif not storage.money_equal(parsed_amount, sub["expected_amount"]):
            error = (
                f"Submitted amount ({storage.format_inr(parsed_amount)}) does not match the "
                f"required plan amount ({storage.format_inr(sub['expected_amount'])})."
            )
        elif not payer_name or len(payer_name) < 2 or len(payer_name) > 100:
            error = "Enter the payer's full name (2 to 100 characters)."
        elif payer_upi_id and not security.UPI_ID_RE.match(payer_upi_id):
            error = "Enter a valid Payer UPI ID (for example, name@ybl) or leave it blank."

        if not error:
            try:
                p_date = datetime.strptime(payment_date, "%Y-%m-%d").date()
                if p_date > storage.now_dt().date():
                    error = "Payment date cannot be in the future."
            except ValueError:
                error = "Enter a valid payment date (YYYY-MM-DD)."

        if not error:
            try:
                datetime.strptime(payment_time, "%H:%M")
            except ValueError:
                error = "Enter a valid payment time (HH:MM)."

        screenshot_filename = None
        if not error:
            with storage.storage_lock():
                payments = storage.load_json(storage.data_path("payments.json"), {})
                subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
                institutes = storage.load_json(storage.data_path("institutes.json"), {})

                current_sub = subscriptions.get(sub["subscription_id"])
                if not current_sub or current_sub.get("institute_id") != institute["institute_id"]:
                    error = "Subscription mismatch. Please reload and try again."
                elif current_sub.get("status") not in ("PENDING_PAYMENT", "REJECTED"):
                    error = "This subscription is not awaiting a new payment submission."
                else:
                    duplicate = any(
                        storage.normalize_utr(p.get("transaction_id")) == norm_utr
                        for p in payments.values()
                    )
                    if duplicate:
                        error = "This UTR / Transaction ID has already been submitted. Duplicate UTR submissions are not allowed."

                if not error and screenshot_file and screenshot_file.filename:
                    try:
                        screenshot_filename = storage.validate_and_save_image(
                            screenshot_file,
                            storage.screenshots_dir(),
                            prefix=f"pay_{institute['institute_id']}",
                        )
                    except ValueError as img_err:
                        error = str(img_err)

                if not error:
                    payment_id = storage.generate_record_id("PMT", payments)
                    ts = storage.now_str()
                    payments[payment_id] = {
                        "payment_id": payment_id,
                        "institute_id": institute["institute_id"],
                        "subscription_id": current_sub["subscription_id"],
                        "payment_reference": current_sub["payment_reference"],
                        "plan_code": current_sub["plan_code"],
                        "plan_name": current_sub["plan_name"],
                        "billing_cycle": current_sub["billing_cycle"],
                        "expected_amount": float(current_sub["expected_amount"]),
                        "amount_submitted": float(parsed_amount),
                        "transaction_id": norm_utr,
                        "payment_date": payment_date,
                        "payment_time": payment_time,
                        "payer_name": payer_name,
                        "payer_upi_id": payer_upi_id or None,
                        "screenshot_filename": screenshot_filename,
                        "status": "PENDING_VERIFICATION",
                        "rejection_reason": None,
                        "submitted_at": ts,
                        "verified_by": None,
                        "verified_at": None,
                        "rejected_by": None,
                        "rejected_at": None,
                    }
                    current_sub["status"] = "PENDING_VERIFICATION"
                    current_sub["updated_at"] = ts
                    if institute["institute_id"] in institutes:
                        institutes[institute["institute_id"]]["status"] = "PENDING_VERIFICATION"
                        institutes[institute["institute_id"]]["updated_at"] = ts

                    storage.save_json(storage.data_path("payments.json"), payments)
                    storage.save_json(storage.data_path("subscriptions.json"), subscriptions)
                    storage.save_json(storage.data_path("institutes.json"), institutes)

            if not error:
                storage.add_notification(
                    institute["institute_id"],
                    "Payment Submitted",
                    SUBMISSION_SUCCESS_MSG,
                    level="info",
                )
                storage.append_audit_log(
                    action="PAYMENT_SUBMITTED",
                    actor_type="institute_owner",
                    actor_email=ctx["user"]["email"],
                    institute_id=institute["institute_id"],
                    subscription_id=sub["subscription_id"],
                    payment_id=payment_id,
                    transaction_id=norm_utr,
                    amount=float(parsed_amount),
                    details=f"UTR {norm_utr} submitted for {sub['plan_code']} ({sub['billing_cycle']}).",
                )
                flash(SUBMISSION_SUCCESS_MSG, "success")
                return redirect(url_for("sub.payment_status"))

        return render_template(
            "payment_submit.html",
            institute=institute,
            subscription=sub,
            latest_payment=latest_payment,
            form_data=form_data,
            error=error,
            format_inr=storage.format_inr,
        )

    return render_template(
        "payment_submit.html",
        institute=institute,
        subscription=sub,
        latest_payment=latest_payment,
        form_data=form_data,
        format_inr=storage.format_inr,
    )


@sub_bp.route("/payment/status")
def payment_status():
    blocked, ctx = security.require_institute_session()
    if blocked:
        return blocked

    institute = ctx["institute"]
    sub = ctx["subscription"]
    latest_payment = ctx["latest_payment"]
    status = ctx["status"]
    all_payments = storage.get_institute_payments(institute["institute_id"])
    notifications = storage.get_institute_notifications(institute["institute_id"], limit=8)
    plans_list = storage.get_plans(include_inactive=False)

    return render_template(
        "payment_status.html",
        institute=institute,
        subscription=sub,
        latest_payment=latest_payment,
        effective_status=status,
        payments=all_payments,
        notifications=notifications,
        plans=plans_list,
        format_inr=storage.format_inr,
    )


@sub_bp.route("/subscription/renew", methods=["POST"])
def renew_or_change_plan():
    blocked, ctx = security.require_institute_session()
    if blocked:
        return blocked

    institute = ctx["institute"]
    sub = ctx["subscription"]
    if sub and sub.get("status") == "PENDING_VERIFICATION":
        flash("A payment is already awaiting verification for your current subscription.", "info")
        return redirect(url_for("sub.payment_status"))

    plan_code = (request.form.get("plan_code") or "").strip().upper()
    billing_cycle = (request.form.get("billing_cycle") or "monthly").strip().lower()
    try:
        quote = storage.calculate_plan_quote(plan_code, billing_cycle)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("sub.payment_status"))

    with storage.storage_lock():
        subscriptions = storage.load_json(storage.data_path("subscriptions.json"), {})
        institutes = storage.load_json(storage.data_path("institutes.json"), {})
        ts = storage.now_str()

        if sub and sub.get("status") in ("PENDING_PAYMENT", "REJECTED"):
            target = subscriptions[sub["subscription_id"]]
            target["plan_code"] = quote["plan_code"]
            target["plan_name"] = quote["plan_name"]
            target["billing_cycle"] = quote["billing_cycle"]
            target["expected_amount"] = quote["expected_amount"]
            target["duration_days"] = quote["duration_days"]
            target["student_limit"] = quote["student_limit"]
            target["is_custom_quote"] = quote["is_custom_quote"]
            target["status"] = "PENDING_PAYMENT"
            target["updated_at"] = ts
            sub_id = target["subscription_id"]
            pay_ref = target["payment_reference"]
        else:
            sub_id = storage.generate_record_id("SUB", subscriptions)
            pay_ref = storage.generate_payment_reference(subscriptions)
            subscriptions[sub_id] = {
                "subscription_id": sub_id,
                "institute_id": institute["institute_id"],
                "plan_code": quote["plan_code"],
                "plan_name": quote["plan_name"],
                "billing_cycle": quote["billing_cycle"],
                "expected_amount": quote["expected_amount"],
                "duration_days": quote["duration_days"],
                "student_limit": quote["student_limit"],
                "is_custom_quote": quote["is_custom_quote"],
                "payment_reference": pay_ref,
                "status": "PENDING_PAYMENT",
                "start_date": None,
                "expiry_date": None,
                "activated_at": None,
                "activated_by": None,
                "created_at": ts,
                "updated_at": ts,
            }

        if institute["institute_id"] in institutes and (not sub or sub.get("status") != "ACTIVE"):
            institutes[institute["institute_id"]]["status"] = "PENDING_PAYMENT"
            institutes[institute["institute_id"]]["updated_at"] = ts

        storage.save_json(storage.data_path("subscriptions.json"), subscriptions)
        storage.save_json(storage.data_path("institutes.json"), institutes)

    storage.append_audit_log(
        action="SUBSCRIPTION_PLAN_SELECTED",
        actor_type="institute_owner",
        actor_email=ctx["user"]["email"],
        institute_id=institute["institute_id"],
        subscription_id=sub_id,
        amount=quote["expected_amount"],
        details=f"Selected {quote['plan_code']} ({quote['billing_cycle']}) ref {pay_ref}.",
    )
    return redirect(url_for("sub.payment_page"))


@sub_bp.route("/payment/screenshot/<payment_id>")
def serve_payment_screenshot(payment_id):
    """Serve payment screenshot strictly to Super Admin or the owning institute."""
    is_admin = security.is_super_admin()
    ctx = None
    if not is_admin:
        blocked, ctx = security.require_institute_session()
        if blocked:
            return blocked

    payments = storage.load_json(storage.data_path("payments.json"), {})
    payment = payments.get(payment_id)
    if not payment or not payment.get("screenshot_filename"):
        abort(404)

    if not is_admin and payment.get("institute_id") != ctx["institute"]["institute_id"]:
        abort(403)

    filename = os.path.basename(payment["screenshot_filename"])
    full_path = os.path.join(storage.screenshots_dir(), filename)
    if not os.path.exists(full_path):
        abort(404)
    return send_from_directory(storage.screenshots_dir(), filename)


@sub_bp.route("/account", methods=["GET", "POST"])
def account_settings():
    blocked, ctx = security.require_institute_session()
    if blocked:
        return blocked

    institute = ctx["institute"]
    user = ctx["user"]
    sub = ctx["subscription"]
    status = ctx["status"]
    student_count = storage.count_institute_students(institute)
    notifications = storage.get_institute_notifications(institute["institute_id"], limit=10)

    error = None
    success = None

    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_profile":
            mobile = re.sub(r"\s+", "", (request.form.get("mobile") or "").strip())
            address = (request.form.get("address") or "").strip()
            owner_name = (request.form.get("owner_name") or "").strip()
            if not owner_name or len(owner_name) < 2:
                error = "Owner name must be at least 2 characters."
            elif not security.MOBILE_RE.match(mobile):
                error = "Enter a valid 10-digit Indian mobile number."
            elif not address or len(address) < 5:
                error = "Enter a valid institute address."
            else:
                with storage.storage_lock():
                    institutes = storage.load_json(storage.data_path("institutes.json"), {})
                    users = storage.load_json(storage.data_path("users.json"), {})
                    if institute["institute_id"] in institutes:
                        institutes[institute["institute_id"]]["owner_name"] = owner_name
                        institutes[institute["institute_id"]]["mobile"] = mobile
                        institutes[institute["institute_id"]]["address"] = address
                        institutes[institute["institute_id"]]["updated_at"] = storage.now_str()
                    if user["user_id"] in users:
                        users[user["user_id"]]["name"] = owner_name
                        users[user["user_id"]]["mobile"] = mobile
                    storage.save_json(storage.data_path("institutes.json"), institutes)
                    storage.save_json(storage.data_path("users.json"), users)
                success = "Account details updated successfully."
                _, ctx = security.require_institute_session()
                institute = ctx["institute"]
                user = ctx["user"]

        elif action == "change_password":
            current_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            confirm_pw = request.form.get("confirm_password") or ""
            if not check_password_hash(user["password_hash"], current_pw):
                error = "Current password is incorrect."
            elif len(new_pw) < 6:
                error = "New password must be at least 6 characters."
            elif new_pw != confirm_pw:
                error = "New passwords do not match."
            else:
                with storage.storage_lock():
                    users = storage.load_json(storage.data_path("users.json"), {})
                    if user["user_id"] in users:
                        users[user["user_id"]]["password_hash"] = generate_password_hash(new_pw)
                        storage.save_json(storage.data_path("users.json"), users)
                success = "Password changed successfully."

    return render_template(
        "account.html",
        institute=institute,
        user=user,
        subscription=sub,
        effective_status=status,
        student_count=student_count,
        notifications=notifications,
        error=error,
        success=success,
        format_inr=storage.format_inr,
    )

