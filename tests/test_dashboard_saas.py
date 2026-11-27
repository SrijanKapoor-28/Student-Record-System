"""Comprehensive test suite for the Enterprise SaaS Dashboard and Academic Operations."""

from datetime import datetime, timedelta
import io
import json
import os
import re
import shutil
import tempfile
import unittest

from werkzeug.security import generate_password_hash

import main
import security
import storage


def extract_csrf(html_text):
    match = re.search(r'name=["\']csrf_token["\']\s+value=["\']([^"\']+)["\']', html_text)
    if not match:
        match = re.search(r'value=["\']([^"\']+)["\']\s+name=["\']csrf_token["\']', html_text)
    if not match:
        match = re.search(r'data-csrf=["\']([^"\']+)["\']', html_text)
    return match.group(1) if match else ""


class EnterpriseSaaSDashboardTestSuite(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="saas_dashboard_test_")
        self.data_dir = os.path.join(self.temp_dir, "data")
        self.uploads_dir = os.path.join(self.temp_dir, "uploads")
        self.legacy_users_file = os.path.join(self.temp_dir, "legacy_idpass.json")
        os.makedirs(self.data_dir, exist_ok=True)
        os.makedirs(self.uploads_dir, exist_ok=True)

        storage.configure_storage(
            data_dir=self.data_dir,
            uploads_dir=self.uploads_dir,
            legacy_users_file=self.legacy_users_file,
        )

        main.app.config["TESTING"] = True
        main.app.config["WTF_CSRF_ENABLED"] = False
        self.app = main.app

        # Seed two active institutes for isolation testing
        self.inst1_id = "INST-TEST-0001"
        self.inst2_id = "INST-TEST-0002"

        institutes = {
            self.inst1_id: {
                "institute_id": self.inst1_id,
                "institute_name": "Apex JEE Academy",
                "owner_name": "Rajesh Sharma",
                "email": "rajesh@apexjee.com",
                "mobile": "9876543210",
                "address": "123 Kota Tech Park",
                "status": "ACTIVE",
                "is_legacy": False,
                "created_at": "2026-01-01 10:00:00",
                "updated_at": "2026-01-01 10:00:00",
            },
            self.inst2_id: {
                "institute_id": self.inst2_id,
                "institute_name": "Zenith Medical Hub",
                "owner_name": "Dr. Sunita Patel",
                "email": "sunita@zenithmed.com",
                "mobile": "9876543211",
                "address": "456 AIIMS Road Delhi",
                "status": "ACTIVE",
                "is_legacy": False,
                "created_at": "2026-01-01 10:00:00",
                "updated_at": "2026-01-01 10:00:00",
            },
        }
        storage.save_json(storage.data_path("institutes.json"), institutes)

        users = {
            "USR-0001": {
                "user_id": "USR-0001",
                "institute_id": self.inst1_id,
                "name": "Rajesh Sharma",
                "email": "rajesh@apexjee.com",
                "password_hash": generate_password_hash("ApexPass@123"),
                "role": "institute_owner",
                "mobile": "9876543210",
                "is_super_admin": False,
                "active": True,
                "created_at": "2026-01-01 10:00:00",
            },
            "USR-0002": {
                "user_id": "USR-0002",
                "institute_id": self.inst2_id,
                "name": "Dr. Sunita Patel",
                "email": "sunita@zenithmed.com",
                "password_hash": generate_password_hash("ZenithPass@123"),
                "role": "institute_owner",
                "mobile": "9876543211",
                "is_super_admin": False,
                "active": True,
                "created_at": "2026-01-01 10:00:00",
            },
        }
        storage.save_json(storage.data_path("users.json"), users)

        subscriptions = {
            "SUB-0001": {
                "subscription_id": "SUB-0001",
                "institute_id": self.inst1_id,
                "plan_code": "PROFESSIONAL",
                "plan_name": "Professional",
                "billing_cycle": "monthly",
                "price": 1999.0,
                "student_limit": 500,
                "status": "ACTIVE",
                "start_date": "2026-01-01 10:00:00",
                "expiry_date": (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),
                "payment_reference": "PAY-REF-001",
                "created_at": "2026-01-01 10:00:00",
                "updated_at": "2026-01-01 10:00:00",
            },
            "SUB-0002": {
                "subscription_id": "SUB-0002",
                "institute_id": self.inst2_id,
                "plan_code": "BASIC",
                "plan_name": "Basic",
                "billing_cycle": "monthly",
                "price": 999.0,
                "student_limit": 100,
                "status": "ACTIVE",
                "start_date": "2026-01-01 10:00:00",
                "expiry_date": (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),
                "payment_reference": "PAY-REF-002",
                "created_at": "2026-01-01 10:00:00",
                "updated_at": "2026-01-01 10:00:00",
            },
        }
        storage.save_json(storage.data_path("subscriptions.json"), subscriptions)

        # Seed sample marks for Institute 1
        inst1_folder = storage.records_dir(self.inst1_id)
        os.makedirs(inst1_folder, exist_ok=True)
        inst1_records = [
            {
                "name": "Rohan gupta",
                "roll_no": "JEE-101",
                "course": "JEE",
                "physics": 90.0,
                "chemistry": 85.0,
                "mathematics": 95.0,
                "total": 270.0,
                "avg": 90.0,
                "recorded_at": "2026-01-10",
            },
            {
                "name": "Ananya sen",
                "roll_no": "NEET-201",
                "course": "NEET",
                "physics": 82.0,
                "chemistry": 88.0,
                "biology": 94.0,
                "total": 264.0,
                "avg": 88.0,
                "recorded_at": "2026-01-12",
            },
        ]
        with open(os.path.join(inst1_folder, "students_marks.json"), "w", encoding="utf-8") as f:
            json.dump(inst1_records, f, indent=2)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _login_institute(self, email, password):
        client = self.app.test_client()
        login_page = client.get("/login").get_data(as_text=True)
        csrf = extract_csrf(login_page)
        login_resp = client.post(
            "/submit-form",
            data={"csrf_token": csrf, "email": email, "password": password},
            follow_redirects=True,
        )
        self.assertEqual(login_resp.status_code, 200)
        return client

    def test_executive_dashboard_overview_and_charts(self):
        """Test executive dashboard displays all 4 cards, Chart.js datasets, and recent activities."""
        client = self._login_institute("rajesh@apexjee.com", "ApexPass@123")
        resp = client.get("/dashboard")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # 4 Primary metric cards
        self.assertIn("Total Students", html)
        self.assertIn("Faculty &amp; Teachers", html)
        self.assertIn("Active Streams", html)
        self.assertIn("Academic Performance", html)

        # Enrolled student count (2 students seeded)
        self.assertIn("Rohan gupta", html)
        self.assertIn("Ananya sen", html)

        # Chart sections
        self.assertIn("enrollmentTrendChart", html)
        self.assertIn("streamDistributionChart", html)
        self.assertIn("subjectPerformanceChart", html)
        self.assertIn("examPerformanceChart", html)
        self.assertNotIn("attendanceOverviewChart", html)
        self.assertIn("paymentStatusChart", html)
        self.assertNotIn("Mark Attendance", html)

    def test_student_directory_filtering_csv_export_and_add(self):
        """Test student directory table, stream filters, CSV export, and adding student."""
        client = self._login_institute("rajesh@apexjee.com", "ApexPass@123")
        
        # Directory view
        resp = client.get("/students")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Rohan gupta", html)
        self.assertIn("JEE-101", html)
        self.assertIn("Ananya sen", html)
        self.assertIn("NEET-201", html)

        # Filter by JEE stream
        jee_resp = client.get("/students?stream=JEE")
        jee_html = jee_resp.get_data(as_text=True)
        self.assertIn("Rohan gupta", jee_html)
        self.assertNotIn("NEET-201", jee_html)

        # Filter by NEET stream
        neet_resp = client.get("/students?stream=NEET")
        neet_html = neet_resp.get_data(as_text=True)
        self.assertIn("Ananya sen", neet_html)
        self.assertNotIn("JEE-101", neet_html)

        # Search filter
        search_resp = client.get("/students?q=Rohan")
        search_html = search_resp.get_data(as_text=True)
        self.assertIn("Rohan gupta", search_html)
        self.assertNotIn("Ananya sen", search_html)

        # Export CSV
        csv_resp = client.get("/students/export-csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertEqual(csv_resp.mimetype, "text/csv")
        csv_text = csv_resp.get_data(as_text=True)
        self.assertIn("Roll Number,Student Name,Course Stream", csv_text)
        self.assertIn("JEE-101,Rohan gupta,JEE", csv_text)
        self.assertIn("NEET-201,Ananya sen,NEET", csv_text)

        # Add new student
        csrf = extract_csrf(html)
        add_resp = client.post(
            "/students/add",
            data={
                "csrf_token": csrf,
                "student_name": "Vikram Rathore",
                "roll_no": "JEE-102",
                "course": "JEE",
                "physics": "88",
                "chemistry": "84",
                "mathematics": "91",
            },
            follow_redirects=True,
        )
        self.assertEqual(add_resp.status_code, 200)
        new_html = add_resp.get_data(as_text=True)
        self.assertIn("Vikram rathore", new_html)
        self.assertIn("JEE-102", new_html)

    def test_teachers_directory_crud(self):
        """Test teacher directory listing, filtering, adding, editing, and deleting."""
        client = self._login_institute("rajesh@apexjee.com", "ApexPass@123")
        resp = client.get("/teachers")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Faculty &amp; Teachers", html)
        self.assertIn("Dr. Rajesh Sharma", html)

        # Subject filter
        phy_resp = client.get("/teachers?subject=Physics")
        phy_html = phy_resp.get_data(as_text=True)
        self.assertIn("Physics", phy_html)

        # Add Teacher
        csrf = extract_csrf(html)
        add_resp = client.post(
            "/teachers/add",
            data={
                "csrf_token": csrf,
                "name": "Prof. Alok Verma",
                "subject": "Mathematics",
                "course": "JEE",
                "email": "alok@apexjee.com",
                "mobile": "9876599999",
                "status": "Active",
            },
            follow_redirects=True,
        )
        self.assertEqual(add_resp.status_code, 200)
        self.assertIn("Prof. Alok Verma", add_resp.get_data(as_text=True))

        # Delete Teacher
        inst_teachers = storage.load_institute_teachers(self.inst1_id)
        alok_teacher = [t for t in inst_teachers if t["name"] == "Prof. Alok Verma"][0]
        del_resp = client.post(
            f"/teachers/delete/{alok_teacher['teacher_id']}",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertNotIn("Prof. Alok Verma", del_resp.get_data(as_text=True))

    def test_examinations_scheduling_and_attendance_removed(self):
        """Test examination scheduling and verify attendance is cleanly removed from navigation and dashboard."""
        client = self._login_institute("rajesh@apexjee.com", "ApexPass@123")

        # Examinations View
        exam_resp = client.get("/examinations")
        self.assertEqual(exam_resp.status_code, 200)
        exam_html = exam_resp.get_data(as_text=True)
        self.assertIn("Examinations &amp; Tests", exam_html)

        # Schedule new exam
        csrf = extract_csrf(exam_html)
        sched_resp = client.post(
            "/examinations/add",
            data={
                "csrf_token": csrf,
                "title": "JEE Physics Chapter Test - Mechanics",
                "course": "JEE",
                "date": "2026-02-15",
                "total_marks": "100",
            },
            follow_redirects=True,
        )
        self.assertEqual(sched_resp.status_code, 200)
        self.assertIn("Mechanics", sched_resp.get_data(as_text=True))

        # Verify Attendance is completely removed from navigation and dashboard
        dash_resp = client.get("/dashboard")
        dash_html = dash_resp.get_data(as_text=True)
        self.assertNotIn('href="/attendance"', dash_html)
        self.assertNotIn('data-label="Attendance"', dash_html)
        self.assertNotIn('Mark Attendance', dash_html)

    def test_super_admin_enterprise_dashboard(self):
        """Verify the super user admin dashboard is updated with Zoho-style SaaS layout and verification queue."""
        admin_client = self.app.test_client()
        with admin_client.session_transaction() as sess:
            sess["super_admin_authenticated"] = True
            sess["super_admin_id"] = "SUPERADMIN_1"
            sess["super_admin_email"] = "superadmin@instituteportal.local"
            sess["super_admin_name"] = "Super Admin"

        resp = admin_client.get("/super-admin/dashboard")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Payment Verification Console", html)
        self.assertIn("Transaction Review Queue", html)
        self.assertIn("Total Revenue", html)
        self.assertIn("Pending Review", html)
        self.assertIn("approveModal", html)
        self.assertIn("rejectModal", html)
        self.assertIn("screenshotModal", html)

    def test_subjects_separation_and_reports_hub(self):
        """Test subjects separation (no math in NEET, no bio in JEE) and merit ranking."""
        client = self._login_institute("rajesh@apexjee.com", "ApexPass@123")

        # Subjects curriculum separation
        subj_resp = client.get("/subjects")
        self.assertEqual(subj_resp.status_code, 200)
        subj_html = subj_resp.get_data(as_text=True)
        self.assertIn("JEE Engineering Curriculum", subj_html)
        self.assertIn("NEET Medical Curriculum", subj_html)
        self.assertIn("Biology is strictly excluded", subj_html)
        self.assertIn("Mathematics is strictly excluded", subj_html)

        # Reports & Merit List
        rep_resp = client.get("/reports")
        self.assertEqual(rep_resp.status_code, 200)
        rep_html = rep_resp.get_data(as_text=True)
        self.assertIn("Academic Reports &amp; Merit Lists", rep_html)
        self.assertIn("Rohan gupta", rep_html)
        self.assertIn("Ananya sen", rep_html)

        # Official Printable Report Card
        rc_resp = client.get("/report-card/JEE-101")
        self.assertEqual(rc_resp.status_code, 200)
        rc_html = rc_resp.get_data(as_text=True)
        self.assertIn("Apex JEE Academy", rc_html)
        self.assertIn("Rohan gupta", rc_html)
        self.assertIn("JEE-101", rc_html)

        # Performance Analytics view (must return 200 without TypeError)
        perf_jee = client.get("/performance-analytics?stream=JEE")
        self.assertEqual(perf_jee.status_code, 200)
        self.assertIn("Performance Analytics", perf_jee.get_data(as_text=True))

        perf_neet = client.get("/performance-analytics?stream=NEET")
        self.assertEqual(perf_neet.status_code, 200)
        self.assertIn("Performance Analytics", perf_neet.get_data(as_text=True))

        # Courses view with white background boxes
        courses_resp = client.get("/courses")
        self.assertEqual(courses_resp.status_code, 200)
        c_html = courses_resp.get_data(as_text=True)
        self.assertIn("Choose Your Programme", c_html)
        self.assertIn("bg-white", c_html)
        self.assertIn("JEE Stream", c_html)
        self.assertIn("NEET Stream", c_html)

    def test_multi_tenant_institute_data_isolation(self):
        """Ensure Institute 1 and Institute 2 cannot see each other's data."""
        client1 = self._login_institute("rajesh@apexjee.com", "ApexPass@123")
        client2 = self._login_institute("sunita@zenithmed.com", "ZenithPass@123")

        # Institute 1 has Rohan gupta (JEE-101)
        r1 = client1.get("/students").get_data(as_text=True)
        self.assertIn("Rohan gupta", r1)

        # Institute 2 must NOT see Rohan gupta
        r2 = client2.get("/students").get_data(as_text=True)
        self.assertNotIn("Rohan gupta", r2)
        self.assertNotIn("JEE-101", r2)


    def test_strict_course_isolation_jee_and_neet(self):
        """Test strict course isolation: selecting JEE scopes all data, subjects, faculty, and reports to JEE with zero NEET options, and vice versa."""
        client = self._login_institute("rajesh@apexjee.com", "ApexPass@123")

        # 1. Lock stream to JEE
        with client.session_transaction() as sess:
            sess["course"] = "JEE"

        # Check Teachers page in JEE context
        t_resp = client.get("/teachers")
        t_html = t_resp.get_data(as_text=True)
        self.assertIn("JEE Stream", t_html)
        self.assertIn("Er. Amit Gupta", t_html)
        self.assertNotIn("Dr. Neha Patel", t_html)  # Biology faculty must NOT appear
        self.assertNotIn("Biology", t_html)

        # Check Subjects page in JEE context
        s_resp = client.get("/subjects")
        s_html = s_resp.get_data(as_text=True)
        self.assertIn("JEE Engineering Curriculum", s_html)
        self.assertNotIn("NEET Medical Curriculum", s_html)

        # Check Students page in JEE context
        stu_resp = client.get("/students")
        stu_html = stu_resp.get_data(as_text=True)
        self.assertIn("JEE Engineering", stu_html)
        self.assertNotIn("NEET Medical (", stu_html)

        # 2. Switch stream to NEET
        with client.session_transaction() as sess:
            sess["course"] = "NEET"

        # Check Teachers page in NEET context
        t_resp_neet = client.get("/teachers")
        t_html_neet = t_resp_neet.get_data(as_text=True)
        self.assertIn("NEET Stream", t_html_neet)
        self.assertIn("Dr. Neha Patel", t_html_neet)
        self.assertNotIn("Er. Amit Gupta", t_html_neet)  # Math faculty must NOT appear
        self.assertNotIn("Mathematics", t_html_neet)

        # Check Subjects page in NEET context
        s_resp_neet = client.get("/subjects")
        s_html_neet = s_resp_neet.get_data(as_text=True)
        self.assertIn("NEET Medical Curriculum", s_html_neet)
        self.assertNotIn("JEE Engineering Curriculum", s_html_neet)


if __name__ == "__main__":
    unittest.main(verbosity=2)
