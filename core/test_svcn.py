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
