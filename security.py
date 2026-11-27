"""Authentication, CSRF protection, and role/subscription access guards."""

import hmac
import os
import re
import secrets

from flask import abort, redirect, request, session, url_for
from werkzeug.security import check_password_hash

import storage

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
MOBILE_RE = re.compile(r"^(?:\+91[\-\s]?)?[6-9]\d{9}$")
UTR_RE = re.compile(r"^[A-Z0-9._\-]{6,50}$")
UPI_ID_RE = re.compile(r"^[A-Za-z0-9.\-_]{2,64}@[A-Za-z0-9.\-]{2,64}$")


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf():
    expected = session.get("_csrf_token")
    submitted = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
    if not expected or not submitted or not hmac.compare_digest(str(expected), str(submitted)):
        abort(400, description="Security validation failed (invalid or missing CSRF token). Please refresh and try again.")


def is_institute_logged_in():
    return bool(session.get("user_email") and session.get("institute_id"))


def is_super_admin():
    return bool(session.get("super_admin_authenticated") and session.get("super_admin_email"))


def verify_super_admin_credentials(email, password):
    """Verify Super Admin credentials strictly against environment variables."""
    expected_email = storage.normalize_email(os.environ.get("SUPER_ADMIN_EMAIL"))
    expected_hash = (os.environ.get("SUPER_ADMIN_PASSWORD_HASH") or "").strip()
    expected_plain = os.environ.get("SUPER_ADMIN_PASSWORD") or ""

    if not expected_email or (not expected_hash and not expected_plain):
        return False, "Super Admin credentials are not configured in environment variables."

    submitted_email = storage.normalize_email(email)
    email_ok = hmac.compare_digest(submitted_email, expected_email)

    if expected_hash:
        pass_ok = check_password_hash(expected_hash, password or "")
    else:
        pass_ok = hmac.compare_digest(password or "", expected_plain)

    if email_ok and pass_ok:
        return True, None
    return False, "Invalid Super Admin email or password."


def get_institute_session_context():
    """Return live (user, institute, subscription, latest_payment, effective_status) or Nones."""
    if not is_institute_logged_in():
        return None, None, None, None, None

    user = storage.get_user_by_email(session.get("user_email"))
    institute = storage.get_institute(session.get("institute_id"))
    if not user or not institute or user.get("institute_id") != institute.get("institute_id"):
        return None, None, None, None, None

    subscription = storage.refresh_and_get_subscription(institute["institute_id"])
    latest_payment = (
        storage.get_latest_payment_for_subscription(subscription["subscription_id"])
        if subscription
        else None
    )
    status = storage.effective_payment_status(subscription, latest_payment)
    return user, institute, subscription, latest_payment, status


def require_institute_session():
    """Ensure an institute user is authenticated (allows pre-activation payment/status/account pages)."""
    user, institute, subscription, latest_payment, status = get_institute_session_context()
    if not user or not institute:
        clear_institute_session()
        return redirect(url_for("login")), None
    return None, {
        "user": user,
        "institute": institute,
        "subscription": subscription,
        "latest_payment": latest_payment,
        "status": status,
    }


def require_active_institute():
    """Gate academic routes: only ACTIVE, non-expired subscriptions may pass."""
    blocked, ctx = require_institute_session()
    if blocked:
        return blocked, None

    sub = ctx["subscription"]
    status = ctx["status"]
    if not sub or sub.get("status") != "ACTIVE":
        if status == "PENDING_PAYMENT":
            return redirect(url_for("sub.payment_page")), None
        return redirect(url_for("sub.payment_status")), None
    return None, ctx


def require_super_admin():
    """Protect Super Admin routes completely from institute users and guests."""
    if is_super_admin():
        return None
    if is_institute_logged_in():
        abort(403, description="Access denied. Super Admin privileges are required.")
    return redirect(url_for("admin.super_admin_login"))


def clear_institute_session():
    for key in ("user_email", "user_id", "institute_id", "user_role", "course"):
        session.pop(key, None)


def clear_super_admin_session():
    for key in ("super_admin_authenticated", "super_admin_email", "super_admin_name"):
        session.pop(key, None)

