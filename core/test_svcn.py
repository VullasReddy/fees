from django.core.management import call_command
from django.test import TestCase
from core.models import College, Plan, Student
import json, os, re

class SvcnTest(TestCase):
    def test_add_and_api(self):
        Plan.objects.create(name="Big", price_month=1, max_students=5000)
        call_command("add_svcn_college", email="office@svcn.test", phone="9876543210")
        c = College.objects.get(slug="svcn")
        self.assertEqual(c.students.count(), 0); self.assertEqual(c.fees.count(), 0)
        key = re.search(r"FEENEST_API_KEY=(\S+)", open("svcn_api_key.txt").read()).group(1)
        h = {"HTTP_AUTHORIZATION": "Bearer " + key}
        r = self.client.post("/api/v1/students/", json.dumps({"reg_no": "23JN1A0501", "name": "A. Sai Charan", "course": "B.Tech CSE", "year": 3, "section": "A", "phone": "9121055006"}), content_type="application/json", **h)
        self.assertEqual(r.status_code, 201, r.content)
        r = self.client.get("/api/v1/students/23JN1A0501/", **h)
        self.assertIn("/c/svcn/p/", r.json()["pay_url"])
        call_command("add_svcn_college", email="office@svcn.test", phone="9876543210")
        self.assertEqual(College.objects.filter(slug="svcn").count(), 1)
        os.remove("svcn_api_key.txt")

    def test_no_details(self):
        Plan.objects.create(name="Big", price_month=1, max_students=5000)
        call_command("add_svcn_college")
        self.assertTrue(College.objects.filter(slug="svcn").exists())
        os.remove("svcn_api_key.txt")


class ErpPayTest(TestCase):
    def test_pay_inside_erp(self):
        from decimal import Decimal
        from core import services as sv
        from core.models import Course, Fee, Payment
        Plan.objects.create(name="Big", price_month=1, max_students=5000)
        call_command("add_svcn_college", email="office@svcn.test", phone="9876543210")
        c = College.objects.get(slug="svcn")
        College.objects.filter(pk=c.pk).update(upi_id="svcn@sbi", upi_name="SVCN")
        key = re.search(r"FEENEST_API_KEY=(\S+)", open("svcn_api_key.txt").read()).group(1)
        os.remove("svcn_api_key.txt")
        h = {"HTTP_AUTHORIZATION": "Bearer " + key}
        self.client.post("/api/v1/students/", json.dumps({"reg_no": "23JN1A0501", "name": "A", "course": "B.Tech CSE", "year": 3}), content_type="application/json", **h)
        import datetime
        f = Fee.objects.create(college=c, name="Tuition fee", amount=Decimal("68000"), applies_to="all", instalments=1, first_due=datetime.date.today())
        sv.make_dues(f, c.students.all())
        st = self.client.get("/api/v1/students/23JN1A0501/", **h).json()
        self.assertTrue(st["can_pay"]["upi"]); due = st["dues"][0]
        r = self.client.post("/api/v1/students/23JN1A0501/pay/", json.dumps({"method": "upi", "dues": {str(due["id"]): "68000"}}), content_type="application/json", **h)
        self.assertEqual(r.status_code, 201, r.content); p = r.json()
        self.assertIn("upi://pay?pa=svcn@sbi", p["upi_link"]); self.assertIn("<svg", p["qr_svg"])
        bad = self.client.post(f"/api/v1/students/23JN1A0501/payments/{p['id']}/", json.dumps({"utr": "12"}), content_type="application/json", **h)
        self.assertEqual(bad.status_code, 400)
        ok = self.client.post(f"/api/v1/students/23JN1A0501/payments/{p['id']}/", json.dumps({"utr": "123456789012"}), content_type="application/json", **h)
        self.assertEqual(ok.json()["status"], "submitted")
        self.assertEqual(self.client.get("/api/v1/students/23JN1A0501/", **h).json()["dues"][0]["checking"], "68000.00")
        self.assertEqual(self.client.get(f"/api/v1/students/23JN1A0501/payments/{p['id']}/receipt/", **h).status_code, 404)
        w = self.client.get("/api/v1/payments/waiting/", **h).json()["payments"]
        self.assertEqual(w[0]["reg_no"], "23JN1A0501")
        r = self.client.post(f"/api/v1/payments/{p['id']}/check/", json.dumps({"action": "confirm", "by": "Accounts"}), content_type="application/json", **h)
        self.assertEqual(r.json()["status"], "paid", r.content)
        self.assertEqual(self.client.get(f"/api/v1/students/23JN1A0501/payments/{p['id']}/receipt/", **h)["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get("/api/v1/students/23JN1A0501/payments/", **h).json()["payments"][0]["status"], "paid")
        # another student's payment id is not visible
        self.assertEqual(self.client.get(f"/api/v1/students/OTHER1/payments/{p['id']}/", **h).status_code, 404)
