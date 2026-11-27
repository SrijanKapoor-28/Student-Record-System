"""Comprehensive automated tests covering all 15 scenarios, security, limits, Enterprise quotes, and legacy compatibility."""

from datetime import timedelta
import io
import os
import re
import shutil
import tempfile
import unittest

from PIL import Image

import main
import storage


def make_png_bytes(color=(11, 31, 58)):
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=color)
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


def extract_csrf(html_text):
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    if not match:
        raise AssertionError("CSRF token not found in HTML response")
    return match.group(1)


class ManualPhonePePaymentTestSuite(unittest.TestCase):
    def setUp(self):
        self.temp_root = tempfile.mkdtemp(prefix="srs_test_")
        self.data_dir = os.path.join(self.temp_root, "data")
        self.uploads_dir = os.path.join(self.temp_root, "uploads")
        self.legacy_file = os.path.join(self.temp_root, "idpass.json")
        shutil.copy2(
            os.path.join(storage.BASE_DIR, "static", "idpass.json"),
            self.legacy_file,
        )
        os.environ["SUPER_ADMIN_EMAIL"] = "superadmin@test.local"
        os.environ["SUPER_ADMIN_PASSWORD"] = "TestSuperPass!2026"
        os.environ["SUPER_ADMIN_PASSWORD_HASH"] = ""

        storage.configure_storage(
            data_dir=self.data_dir,
            uploads_dir=self.uploads_dir,
            legacy_users_file=self.legacy_file,
        )
        main.app.config["TESTING"] = True

    def tearDown(self):
        shutil.rmtree(self.temp_root, ignore_errors=True)

    def _new_client(self):
        return main.app.test_client()

    def _super_admin_login(self, client):
        resp = client.get("/super-admin/login")
        self.assertEqual(resp.status_code, 200)
        token = extract_csrf(resp.get_data(as_text=True))
        resp = client.post(
            "/super-admin/login",
            data={
                "csrf_token": token,
                "email": "superadmin@test.local",
                "password": "TestSuperPass!2026",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Payment Verification", resp.get_data(as_text=True))
        return resp

    def _upload_qr(self, admin_client):
        qr_page = admin_client.get("/super-admin/qr-settings")
        qr_bytes = make_png_bytes((95, 37, 159))
        resp = admin_client.post(
            "/super-admin/qr-settings",
            data={
                "csrf_token": extract_csrf(qr_page.get_data(as_text=True)),
                "action": "save_qr",
                "merchant_name": "Srijan Edu Tech",
                "upi_id": "srijan@ybl",
                "instructions": "Scan with PhonePe and enter UTR.",
                "qr_image": (io.BytesIO(qr_bytes), "my_phonepe_qr.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        return qr_bytes

    def _register_institute(self, client, email, inst_name, owner_name, plan="BASIC", cycle="monthly"):
        resp = client.get(f"/register?plan={plan}&billing_cycle={cycle}")
        self.assertEqual(resp.status_code, 200)
        token = extract_csrf(resp.get_data(as_text=True))
        return client.post(
            "/register",
            data={
                "csrf_token": token,
                "institute_name": inst_name,
                "owner_name": owner_name,
                "email": email,
                "mobile": "9876543210",
                "password": "Password123",
                "confirm_password": "Password123",
                "address": "123 Coaching Lane, Kota, Rajasthan",
                "plan_code": plan,
                "billing_cycle": cycle,
            },
            follow_redirects=False,
        )

    def test_01_to_15_core_payment_verification_isolation_and_security(self):
        # Verify plans display correctly before registration
        inst1 = self._new_client()
        plans_html = inst1.get("/plans").get_data(as_text=True)
        self.assertIn("₹999", plans_html)
        self.assertIn("Maximum 100 students", plans_html)
        self.assertIn("₹1,999", plans_html)
        self.assertIn("Maximum 500 students", plans_html)
        self.assertIn("Custom Pricing", plans_html)

        # Ensure no fake QR code exists before Super Admin uploads one
        self.assertEqual(inst1.get("/payment-qr-image").status_code, 404)

        # Super Admin uploads actual PhonePe QR image
        admin = self._new_client()
        self._super_admin_login(admin)
        qr_bytes = self._upload_qr(admin)

        # Scenarios 1 & 2: Institute 1 registers and selects Basic plan
        reg_resp = self._register_institute(
            inst1, "owner1@apex.com", "Apex JEE Academy", "Rohan Verma", plan="BASIC", cycle="monthly"
        )
        self.assertEqual(reg_resp.status_code, 302)
        self.assertIn("/payment", reg_resp.location)

        # Scenario 3: Correct amount and actual uploaded QR appear
        pay_html = inst1.get("/payment").get_data(as_text=True)
        self.assertIn("Apex JEE Academy", pay_html)
        self.assertIn("₹999", pay_html)
        self.assertIn("30 days", pay_html)
        self.assertIn("PAY-", pay_html)
        self.assertIn("/payment-qr-image", pay_html)
        qr_fetch = inst1.get("/payment-qr-image")
        self.assertEqual(qr_fetch.status_code, 200)
        self.assertEqual(qr_fetch.data, qr_bytes)
        qr_fetch.close()

        # Scenario 6 (before payment submission): Cannot access academic dashboard
        for blocked_url in ("/courses", "/analysis", "/sendmarks", "/all-students", "/class-performance"):
            r = inst1.get(blocked_url, follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/payment", r.location)

        # Allowed pre-verification routes work
        self.assertEqual(inst1.get("/account").status_code, 200)
        self.assertEqual(inst1.get("/payment/status").status_code, 200)

        # Security: Institute owner blocked from Super Admin routes
        self.assertEqual(inst1.get("/super-admin/").status_code, 403)
        self.assertEqual(inst1.get("/super-admin/plans").status_code, 403)

        # Scenario 14: Wrong payment amounts are rejected
        sub_page = inst1.get("/payment/submit")
        bad_amt = inst1.post(
            "/payment/submit",
            data={
                "csrf_token": extract_csrf(sub_page.get_data(as_text=True)),
                "transaction_id": "431600001111",
                "amount_paid": "500",
                "payment_date": "2026-11-11",
                "payment_time": "10:15",
                "payer_name": "Rohan Verma",
            },
            follow_redirects=True,
        )
        self.assertIn("does not match the required plan amount", bad_amt.get_data(as_text=True))

        # Security: Invalid non-image disguised as PNG is rejected
        bad_img = inst1.post(
            "/payment/submit",
            data={
                "csrf_token": extract_csrf(bad_amt.get_data(as_text=True)),
                "transaction_id": "431600001111",
                "amount_paid": "999",
                "payment_date": "2026-11-11",
                "payment_time": "10:15",
                "payer_name": "Rohan Verma",
                "screenshot": (io.BytesIO(b"<script>alert(1)</script>"), "fake.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn("not a valid or readable image", bad_img.get_data(as_text=True))

        # Scenarios 4 & 5: Valid payment submission sets PENDING_VERIFICATION
        ok_sub = inst1.post(
            "/payment/submit",
            data={
                "csrf_token": extract_csrf(bad_img.get_data(as_text=True)),
                "transaction_id": "431600001111",
                "amount_paid": "999",
                "payment_date": "2026-11-11",
                "payment_time": "10:15",
                "payer_name": "Rohan Verma",
                "payer_upi_id": "rohan@ybl",
                "screenshot": (io.BytesIO(make_png_bytes((29, 78, 137))), "receipt.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        ok_html = ok_sub.get_data(as_text=True)
        self.assertIn(
            "Your payment details have been submitted successfully. "
            "Our administration team will verify your transaction. "
            "Your account will be activated once payment is confirmed.",
            ok_html,
        )
        self.assertIn("PENDING_VERIFICATION", ok_html)

        # Scenario 6 (while pending verification): Academic dashboard still blocked
        self.assertEqual(inst1.get("/courses", follow_redirects=False).status_code, 302)
        self.assertEqual(inst1.get("/analysis", follow_redirects=False).status_code, 302)

        # Scenario 7: Super Admin sees the pending payment
        admin_html = admin.get("/super-admin/").get_data(as_text=True)
        self.assertIn("Apex JEE Academy", admin_html)
        self.assertIn("431600001111", admin_html)
        self.assertIn("PENDING_VERIFICATION", admin_html)

        # Institute 2 registers on Professional plan (yearly)
        inst2 = self._new_client()
        self._register_institute(
            inst2, "owner2@med.com", "MedExcel NEET", "Priya Nair", plan="PROFESSIONAL", cycle="monthly"
        )
        inst2_sub_token = extract_csrf(inst2.get("/payment/submit").get_data(as_text=True))

        # Scenario 13: Duplicate UTR submission rejected
        dup_resp = inst2.post(
            "/payment/submit",
            data={
                "csrf_token": inst2_sub_token,
                "transaction_id": " 431600001111 ",
                "amount_paid": "1999",
                "payment_date": "2026-11-11",
                "payment_time": "10:20",
                "payer_name": "Priya Nair",
            },
            follow_redirects=True,
        )
        self.assertIn("Duplicate UTR submissions are not allowed", dup_resp.get_data(as_text=True))

        # Institute 2 submits unique UTR
        inst2.post(
            "/payment/submit",
            data={
                "csrf_token": extract_csrf(dup_resp.get_data(as_text=True)),
                "transaction_id": "431600002222",
                "amount_paid": "1999",
                "payment_date": "2026-11-11",
                "payment_time": "10:22",
                "payer_name": "Priya Nair",
            },
            follow_redirects=True,
        )

        # Screenshot access isolation check
        payments_data = storage.load_json(storage.data_path("payments.json"), {})
        pmt1_id = next(pid for pid, p in payments_data.items() if p["transaction_id"] == "431600001111")
        pmt2_id = next(pid for pid, p in payments_data.items() if p["transaction_id"] == "431600002222")
        self.assertEqual(inst2.get(f"/payment/screenshot/{pmt1_id}").status_code, 403)
        s1_resp = inst1.get(f"/payment/screenshot/{pmt1_id}")
        self.assertEqual(s1_resp.status_code, 200)
        s1_resp.close()
        sa_resp = admin.get(f"/payment/screenshot/{pmt1_id}")
        self.assertEqual(sa_resp.status_code, 200)
        sa_resp.close()

        # Scenarios 8 & 9: Super Admin approves Institute 1
        admin_token = extract_csrf(admin.get("/super-admin/").get_data(as_text=True))
        approve_resp = admin.post(
            f"/super-admin/payments/{pmt1_id}/approve",
            data={"csrf_token": admin_token},
            follow_redirects=True,
        )
        self.assertIn("approved", approve_resp.get_data(as_text=True))

        # Scenario 10: Institute 1 accesses JEE and NEET
        self.assertIn("VERIFIED", inst1.get("/payment/status").get_data(as_text=True))
        courses_resp = inst1.get("/courses")
        self.assertEqual(courses_resp.status_code, 200)
        inst1.post(
            "/select-course",
            data={"csrf_token": extract_csrf(courses_resp.get_data(as_text=True)), "course": "JEE"},
            follow_redirects=True,
        )
        marks_page = inst1.get("/sendmarks")
        add_mark = inst1.post(
            "/sendmarks",
            data={
                "csrf_token": extract_csrf(marks_page.get_data(as_text=True)),
                "student_name": "Aarav",
                "roll_no": "101",
                "physics": "92",
                "chemistry": "88",
                "mathematics": "95",
            },
            follow_redirects=True,
        )
        self.assertIn("Aarav", add_mark.get_data(as_text=True))

        # Chart isolation check
        chart_r = inst1.get("/institute-charts/jee_analysis.png")
        self.assertEqual(chart_r.status_code, 200)
        chart_r.close()

        neet_resp = inst1.post(
            "/select-course",
            data={"csrf_token": extract_csrf(inst1.get("/courses").get_data(as_text=True)), "course": "NEET"},
            follow_redirects=True,
        )
        self.assertEqual(neet_resp.status_code, 200)
        self.assertNotIn("Aarav", neet_resp.get_data(as_text=True))

        # Scenario 11: Super Admin rejects Institute 2 (empty reason rejected)
        empty_rej = admin.post(
            f"/super-admin/payments/{pmt2_id}/reject",
            data={"csrf_token": extract_csrf(admin.get("/super-admin/").get_data(as_text=True)), "rejection_reason": ""},
            follow_redirects=True,
        )
        self.assertIn("rejection reason", empty_rej.get_data(as_text=True).lower())

        reject_resp = admin.post(
            f"/super-admin/payments/{pmt2_id}/reject",
            data={
                "csrf_token": extract_csrf(empty_rej.get_data(as_text=True)),
                "rejection_reason": "UTR not found in PhonePe bank statement.",
            },
            follow_redirects=True,
        )
        self.assertIn("rejected", reject_resp.get_data(as_text=True).lower())

        # Scenario 12: Rejected Institute 2 cannot access paid features
        status2_html = inst2.get("/payment/status").get_data(as_text=True)
        self.assertIn("REJECTED", status2_html)
        self.assertIn("UTR not found in PhonePe bank statement.", status2_html)
        self.assertEqual(inst2.get("/courses", follow_redirects=False).status_code, 302)
        self.assertEqual(inst2.get("/analysis", follow_redirects=False).status_code, 302)

        # Rejected Institute 2 retries and gets approved -> Scenario 15 isolation check
        retry_page = inst2.get("/payment/submit")
        inst2.post(
            "/payment/submit",
            data={
                "csrf_token": extract_csrf(retry_page.get_data(as_text=True)),
                "transaction_id": "431600003333",
                "amount_paid": "1999",
                "payment_date": "2026-11-11",
                "payment_time": "10:30",
                "payer_name": "Priya Nair",
            },
            follow_redirects=True,
        )
        payments_data = storage.load_json(storage.data_path("payments.json"), {})
        pmt3_id = next(pid for pid, p in payments_data.items() if p["transaction_id"] == "431600003333")
        admin.post(
            f"/super-admin/payments/{pmt3_id}/approve",
            data={"csrf_token": extract_csrf(admin.get("/super-admin/").get_data(as_text=True))},
            follow_redirects=True,
        )

        # Scenario 15: Institute 2 cannot see Institute 1's records or charts
        inst2.post(
            "/select-course",
            data={"csrf_token": extract_csrf(inst2.get("/courses").get_data(as_text=True)), "course": "JEE"},
            follow_redirects=True,
        )
        self.assertNotIn("Aarav", inst2.get("/all-students").get_data(as_text=True))
        self.assertNotIn("Aarav", inst2.get("/student/101", follow_redirects=True).get_data(as_text=True))
        self.assertEqual(inst2.get("/institute-charts/jee_analysis.png").status_code, 404)

        # Super Admin revenue & filters check
        self.assertIn("₹2,998", admin.get("/super-admin/").get_data(as_text=True))
        filtered = admin.get("/super-admin/?q=MedExcel&status=VERIFIED&plan=PROFESSIONAL").get_data(as_text=True)
        self.assertIn("431600003333", filtered)
        self.assertNotIn("431600001111", filtered)

        # Audit log check
        audit_html = admin.get("/super-admin/audit-log").get_data(as_text=True)
        self.assertIn("PAYMENT_APPROVED", audit_html)
        self.assertIn("PAYMENT_REJECTED", audit_html)
        self.assertIn("PAYMENT_SUBMITTED", audit_html)

        # CSRF check
        self.assertEqual(inst1.post("/select-course", data={"course": "JEE"}).status_code, 400)

    def test_enterprise_quote_student_limit_expiry_and_legacy_login(self):
        admin = self._new_client()
        self._super_admin_login(admin)
        self._upload_qr(admin)

        # Register Enterprise institute
        ent = self._new_client()
        self._register_institute(ent, "ent@network.com", "Mega Coaching Network", "Vikram Singh", plan="ENTERPRISE", cycle="yearly")
        pay_html = ent.get("/payment").get_data(as_text=True)
        self.assertIn("Custom Quote Pending", pay_html)

        # Find Enterprise subscription ID and assign negotiated quote (₹5000, limit=1 student, 365 days)
        subs = storage.load_json(storage.data_path("subscriptions.json"), {})
        ent_sub_id = next(sid for sid, s in subs.items() if s["plan_code"] == "ENTERPRISE")
        inst_page = admin.get("/super-admin/institutes")
        admin.post(
            f"/super-admin/subscriptions/{ent_sub_id}/quote",
            data={
                "csrf_token": extract_csrf(inst_page.get_data(as_text=True)),
                "expected_amount": "5000",
                "student_limit": "1",
                "duration_days": "365",
            },
            follow_redirects=True,
        )

        # Now Enterprise sees exact ₹5,000 amount, submits UTR, Super Admin approves
        self.assertIn("₹5,000", ent.get("/payment").get_data(as_text=True))
        ent_sub = ent.get("/payment/submit")
        ent.post(
            "/payment/submit",
            data={
                "csrf_token": extract_csrf(ent_sub.get_data(as_text=True)),
                "transaction_id": "431699998888",
                "amount_paid": "5000",
                "payment_date": "2026-11-11",
                "payment_time": "11:00",
                "payer_name": "Vikram Singh",
            },
            follow_redirects=True,
        )
        payments_data = storage.load_json(storage.data_path("payments.json"), {})
        ent_pmt_id = next(pid for pid, p in payments_data.items() if p["transaction_id"] == "431699998888")
        admin.post(
            f"/super-admin/payments/{ent_pmt_id}/approve",
            data={"csrf_token": extract_csrf(admin.get("/super-admin/").get_data(as_text=True))},
            follow_redirects=True,
        )

        # Enforce student limit = 1: first student succeeds, second new student is blocked, re-testing roll 01 succeeds
        ent.post(
            "/select-course",
            data={"csrf_token": extract_csrf(ent.get("/courses").get_data(as_text=True)), "course": "JEE"},
        )
        m1 = ent.post(
            "/sendmarks",
            data={
                "csrf_token": extract_csrf(ent.get("/sendmarks").get_data(as_text=True)),
                "student_name": "Student One",
                "roll_no": "01",
                "physics": "80",
                "chemistry": "85",
                "mathematics": "90",
            },
            follow_redirects=True,
        )
        self.assertIn("Student one", m1.get_data(as_text=True))

        # Second distinct student blocked by student_limit=1
        m2 = ent.post(
            "/sendmarks",
            data={
                "csrf_token": extract_csrf(ent.get("/sendmarks").get_data(as_text=True)),
                "student_name": "Student Two",
                "roll_no": "02",
                "physics": "75",
                "chemistry": "75",
                "mathematics": "75",
            },
            follow_redirects=True,
        )
        self.assertIn("Student limit reached (1/1)", m2.get_data(as_text=True))

        # Existing student roll 01 can still add another test
        m1_again = ent.post(
            "/sendmarks",
            data={
                "csrf_token": extract_csrf(m2.get_data(as_text=True)),
                "student_name": "Student One",
                "roll_no": "01",
                "physics": "90",
                "chemistry": "91",
                "mathematics": "92",
            },
            follow_redirects=True,
        )
        self.assertNotIn("Student limit reached", m1_again.get_data(as_text=True))

        # Expiry enforcement: simulate subscription expiry in past -> locks out of /courses & /analysis
        subs = storage.load_json(storage.data_path("subscriptions.json"), {})
        subs[ent_sub_id]["expiry_date"] = (storage.now_dt() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        storage.save_json(storage.data_path("subscriptions.json"), subs)

        expired_req = ent.get("/courses", follow_redirects=False)
        self.assertEqual(expired_req.status_code, 302)
        self.assertIn("/payment/status", expired_req.location)
        self.assertIn("EXPIRED", ent.get("/payment/status").get_data(as_text=True))

        # Legacy admin@gmail.com compatibility
        legacy_client = self._new_client()
        login_html = legacy_client.get("/").get_data(as_text=True)
        legacy_login = legacy_client.post(
            "/submit-form",
            data={
                "csrf_token": extract_csrf(login_html),
                "email": "admin@gmail.com",
                "password": "admin@123",
            },
            follow_redirects=False,
        )
        self.assertEqual(legacy_login.status_code, 302)
        self.assertIn("/courses", legacy_login.location)
        legacy_jee = legacy_client.post(
            "/select-course",
            data={"csrf_token": extract_csrf(legacy_client.get("/courses").get_data(as_text=True)), "course": "JEE"},
            follow_redirects=True,
        )
        self.assertIn("Srijan", legacy_jee.get_data(as_text=True))
        self.assertIn("Kapoor", legacy_jee.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
