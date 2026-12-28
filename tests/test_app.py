import csv
import html
import os
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import closing

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app
from data import CONTENT, SITE_URL


class BistouriaAppTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_db_path = os.path.join(self.temp_dir.name, "test_orders.db")
        self.test_csv_path = os.path.join(self.temp_dir.name, "test_orders.csv")

        self.prev_db_path = app.config["DATABASE_PATH"]
        self.prev_csv_path = app.config["CSV_PATH"]
        self.prev_testing = app.config.get("TESTING", False)

        app.config.update(
            TESTING=True,
            DATABASE_PATH=self.test_db_path,
            CSV_PATH=self.test_csv_path,
        )
        self.client = app.test_client()

    def tearDown(self):
        app.config.update(
            TESTING=self.prev_testing,
            DATABASE_PATH=self.prev_db_path,
            CSV_PATH=self.prev_csv_path,
        )
        self.temp_dir.cleanup()

    def _valid_payload(self, **overrides):
        payload = {
            "lang": "fr",
            "name": "Youssef Alami",
            "phone": "0612345678",
            "city": "Tanger",
            "product_key": "kit",
            "product_label": CONTENT["fr"]["opt_kit"],
            "addons": [CONTENT["fr"]["addon_threads_title"]],
            "delivery_mode": "pickup",
            "website": "",
        }
        payload.update(overrides)
        return payload

    def test_home_route_returns_200_for_fr_and_en(self):
        fr_resp = self.client.get("/")
        self.assertEqual(fr_resp.status_code, 200)
        fr_html = fr_resp.get_data(as_text=True)
        self.assertIn(CONTENT["fr"]["hero_title"], fr_html)
        self.assertIn("images/favicon.svg", fr_html)

        en_resp = self.client.get("/?lang=en")
        self.assertEqual(en_resp.status_code, 200)
        self.assertIn(html.escape(CONTENT["en"]["hero_title"]), en_resp.get_data(as_text=True))

        fallback_resp = self.client.get("/?lang=es")
        self.assertEqual(fallback_resp.status_code, 200)
        self.assertIn(CONTENT["fr"]["hero_title"], fallback_resp.get_data(as_text=True))

    def test_translation_keys_match_100_percent(self):
        self.assertEqual(set(CONTENT.keys()), {"fr", "en"})
        fr_keys = set(CONTENT["fr"].keys())
        en_keys = set(CONTENT["en"].keys())

        missing_in_en = fr_keys - en_keys
        missing_in_fr = en_keys - fr_keys
        self.assertEqual(missing_in_en, set(), f"Missing keys in EN: {missing_in_en}")
        self.assertEqual(missing_in_fr, set(), f"Missing keys in FR: {missing_in_fr}")

        for key in fr_keys:
            fr_val = CONTENT["fr"][key]
            en_val = CONTENT["en"][key]
            self.assertIs(type(fr_val), type(en_val), f"Type mismatch for key '{key}'")
            if isinstance(fr_val, str):
                self.assertTrue(fr_val.strip(), f"Empty FR translation for '{key}'")
                self.assertTrue(en_val.strip(), f"Empty EN translation for '{key}'")
            elif isinstance(fr_val, list):
                self.assertEqual(
                    len(fr_val),
                    len(en_val),
                    f"List length mismatch for key '{key}'",
                )

    def test_create_order_accepts_valid_orders(self):
        resp1 = self.client.post("/api/orders", json=self._valid_payload())
        self.assertEqual(resp1.status_code, 200)
        data1 = resp1.get_json()
        self.assertEqual(data1["status"], "ok")
        self.assertEqual(data1["order_id"], 1)

        resp2 = self.client.post(
            "/api/orders",
            json=self._valid_payload(
                lang="en",
                phone="+212 7 12-34-56-78",
                city="Casablanca",
                product_key="pack2",
                product_label=CONTENT["en"]["opt_pack"],
                addons=[],
                delivery_mode="cod",
            ),
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.get_json()["order_id"], 2)

        with closing(sqlite3.connect(self.test_db_path)) as conn:
            rows = conn.execute("SELECT id, name, city, product_key FROM orders ORDER BY id").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], (1, "Youssef Alami", "Tanger", "kit"))
        self.assertEqual(rows[1], (2, "Youssef Alami", "Casablanca", "pack2"))

        with open(self.test_csv_path, encoding="utf-8-sig", newline="") as csv_file:
            csv_rows = list(csv.reader(csv_file))
        self.assertEqual(len(csv_rows), 3)  # header + 2 orders
        self.assertEqual(csv_rows[0][0], "id")
        self.assertEqual(csv_rows[1][3], "Youssef Alami")

    def test_create_order_rejects_malformed_payloads(self):
        non_json = self.client.post("/api/orders", data="invalid", content_type="text/plain")
        self.assertEqual(non_json.status_code, 400)

        invalid_cases = [
            self._valid_payload(name=""),
            self._valid_payload(name="=CMD()"),
            self._valid_payload(phone="12345"),
            self._valid_payload(phone="+33612345678"),
            self._valid_payload(phone="0123456789"),
            self._valid_payload(city=""),
            self._valid_payload(city="Paris"),
            self._valid_payload(product_key=""),
            self._valid_payload(product_key="unknown_kit"),
            self._valid_payload(addons="not-a-list"),
            self._valid_payload(delivery_mode="express_drone"),
            self._valid_payload(lang="de"),
        ]
        for bad_payload in invalid_cases:
            with self.subTest(payload=bad_payload):
                resp = self.client.post("/api/orders", json=bad_payload)
                self.assertEqual(resp.status_code, 400)

        self.assertFalse(os.path.exists(self.test_db_path))
        self.assertFalse(os.path.exists(self.test_csv_path))

    def test_create_order_ignores_honeypot_spam(self):
        spam_payload = self._valid_payload(website="https://spam-bot.example")
        resp = self.client.post("/api/orders", json=spam_payload)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body.get("ignored"))

        self.assertFalse(os.path.exists(self.test_db_path))
        self.assertFalse(os.path.exists(self.test_csv_path))

    def test_seo_favicon_and_404_routes(self):
        robots_resp = self.client.get("/robots.txt")
        self.assertEqual(robots_resp.status_code, 200)
        self.assertIn("text/plain", robots_resp.content_type)
        robots_text = robots_resp.get_data(as_text=True)
        self.assertIn("User-agent: *", robots_text)
        self.assertIn(f"Sitemap: {SITE_URL.rstrip('/')}/sitemap.xml", robots_text)

        sitemap_resp = self.client.get("/sitemap.xml")
        self.assertEqual(sitemap_resp.status_code, 200)
        self.assertIn("xml", sitemap_resp.content_type)
        sitemap_text = sitemap_resp.get_data(as_text=True)
        root = ET.fromstring(sitemap_text)
        self.assertTrue(root.tag.endswith("urlset"))
        self.assertIn(f"{SITE_URL.rstrip('/')}/", sitemap_text)

        favicon_resp = self.client.get("/favicon.ico")
        self.assertEqual(favicon_resp.status_code, 200)
        self.assertIn("image/svg+xml", favicon_resp.content_type)

        not_found_resp = self.client.get("/route-qui-nexiste-pas")
        self.assertEqual(not_found_resp.status_code, 404)
        not_found_html = not_found_resp.get_data(as_text=True)
        self.assertIn("404", not_found_html)
        self.assertIn("Retour à l'accueil", not_found_html)


if __name__ == "__main__":
    unittest.main()
