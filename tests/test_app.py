import csv
import html
import io
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import closing
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app, initialize_database, reset_rate_limits
from data import CONTENT, SITE_URL


class BistouriaAppTestCase(unittest.TestCase):
    def setUp(self):
        reset_rate_limits()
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
        reset_rate_limits()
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

    def _extract_csrf_token(self, html_body):
        match = re.search(r'name="csrf_token"\s+value="([a-f0-9]+)"', html_body)
        self.assertIsNotNone(match, "CSRF token input not found in HTML")
        return match.group(1)

    def _login_admin(self, password="test-admin-secret"):
        login_page = self.client.get("/admin/login")
        self.assertEqual(login_page.status_code, 200)
        csrf_token = self._extract_csrf_token(login_page.get_data(as_text=True))
        return self.client.post(
            "/admin/login",
            data={"password": password, "csrf_token": csrf_token},
        )

    def test_home_route_external_main_js_and_security_headers(self):
        fr_resp = self.client.get("/")
        self.assertEqual(fr_resp.status_code, 200)
        fr_html = fr_resp.get_data(as_text=True)
        self.assertIn(CONTENT["fr"]["hero_title"], fr_html)
        self.assertIn("images/favicon.svg", fr_html)
        self.assertRegex(fr_html, r'<script src="/static/js/main\.js\?v=\d+" defer></script>')
        self.assertNotIn("onclick=", fr_html)
        self.assertNotIn("onsubmit=", fr_html)

        self.assertEqual(fr_resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(fr_resp.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(
            fr_resp.headers.get("Referrer-Policy"),
            "strict-origin-when-cross-origin",
        )

        js_resp = self.client.get("/static/js/main.js")
        self.assertEqual(js_resp.status_code, 200)
        self.assertIn("sendWhatsAppOrder", js_resp.get_data(as_text=True))
        js_resp.close()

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

    def test_backward_compatible_sqlite_status_migration(self):
        with closing(sqlite3.connect(self.test_db_path)) as conn, conn:
            conn.execute(
                """
                CREATE TABLE orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    lang TEXT NOT NULL,
                    name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    city TEXT NOT NULL,
                    product_key TEXT NOT NULL,
                    product_label TEXT NOT NULL,
                    addons TEXT NOT NULL,
                    delivery_mode TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO orders (
                    created_at, lang, name, phone, city,
                    product_key, product_label, addons, delivery_mode
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "2026-12-01T10:00:00+00:00",
                    "fr",
                    "Salma Benali",
                    "0611223344",
                    "Rabat",
                    "kit",
                    "Kit Complet de Suture",
                    "[]",
                    "cod",
                ),
            )

        initialize_database(self.test_db_path)

        with closing(sqlite3.connect(self.test_db_path)) as conn:
            row = conn.execute("SELECT name, city, status FROM orders WHERE id = 1").fetchone()
        self.assertEqual(row, ("Salma Benali", "Rabat", "nouveau"))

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
            rows = conn.execute(
                "SELECT id, name, city, product_key, status FROM orders ORDER BY id"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], (1, "Youssef Alami", "Tanger", "kit", "nouveau"))
        self.assertEqual(rows[1], (2, "Youssef Alami", "Casablanca", "pack2", "nouveau"))

        with open(self.test_csv_path, encoding="utf-8-sig", newline="") as csv_file:
            csv_rows = list(csv.reader(csv_file))
        self.assertEqual(len(csv_rows), 3)
        self.assertEqual(csv_rows[0][0], "id")
        self.assertEqual(csv_rows[0][-1], "status")
        self.assertEqual(csv_rows[1][3], "Youssef Alami")
        self.assertEqual(csv_rows[1][-1], "nouveau")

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
                reset_rate_limits()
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

    def test_order_api_rate_limiting_returns_429(self):
        limit = app.config["ORDER_RATE_LIMIT_MAX"]
        for _ in range(limit):
            resp = self.client.post(
                "/api/orders",
                json=self._valid_payload(),
                environ_base={"REMOTE_ADDR": "198.51.100.10"},
            )
            self.assertEqual(resp.status_code, 200)

        blocked_resp = self.client.post(
            "/api/orders",
            json=self._valid_payload(),
            environ_base={"REMOTE_ADDR": "198.51.100.10"},
        )
        self.assertEqual(blocked_resp.status_code, 429)
        self.assertEqual(blocked_resp.get_json()["status"], "error")

        other_ip_resp = self.client.post(
            "/api/orders",
            json=self._valid_payload(),
            environ_base={"REMOTE_ADDR": "198.51.100.99"},
        )
        self.assertEqual(other_ip_resp.status_code, 200)

    def test_admin_fails_closed_with_503_when_password_unset(self):
        with patch.dict(os.environ, {"BISTOURIA_ADMIN_PASSWORD": ""}, clear=False):
            for path in ("/admin", "/admin/login", "/admin/export.csv"):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 503)
                self.assertIn("BISTOURIA_ADMIN_PASSWORD", resp.get_data(as_text=True))

            post_resp = self.client.post("/admin/orders/1/status", data={"status": "confirme"})
            self.assertEqual(post_resp.status_code, 503)

    def test_admin_denies_unauthenticated_access_and_rate_limits_login(self):
        with patch.dict(os.environ, {"BISTOURIA_ADMIN_PASSWORD": "test-admin-secret"}):
            for path in ("/admin", "/admin/export.csv"):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 302)
                self.assertIn("/admin/login", resp.headers["Location"])

            status_resp = self.client.post("/admin/orders/1/status", data={"status": "confirme"})
            self.assertEqual(status_resp.status_code, 302)
            self.assertIn("/admin/login", status_resp.headers["Location"])

            login_get = self.client.get("/admin/login")
            csrf_token = self._extract_csrf_token(login_get.get_data(as_text=True))

            for _ in range(app.config["ADMIN_LOGIN_RATE_LIMIT_MAX"]):
                bad_login = self.client.post(
                    "/admin/login",
                    data={"password": "wrong-password", "csrf_token": csrf_token},
                )
                self.assertEqual(bad_login.status_code, 401)

            locked_resp = self.client.post(
                "/admin/login",
                data={"password": "test-admin-secret", "csrf_token": csrf_token},
            )
            self.assertEqual(locked_resp.status_code, 429)

    def test_admin_login_status_update_filters_export_and_logout(self):
        self.client.post(
            "/api/orders",
            json=self._valid_payload(name="Amine Tazi", city="Tanger", phone="0611111111"),
        )
        self.client.post(
            "/api/orders",
            json=self._valid_payload(name="Nadia Idrissi", city="Fès", phone="0622222222"),
        )

        with patch.dict(os.environ, {"BISTOURIA_ADMIN_PASSWORD": "test-admin-secret"}):
            login_resp = self._login_admin("test-admin-secret")
            self.assertEqual(login_resp.status_code, 302)
            self.assertIn("/admin", login_resp.headers["Location"])

            dash_resp = self.client.get("/admin")
            self.assertEqual(dash_resp.status_code, 200)
            self.assertEqual(dash_resp.headers.get("Cache-Control"), "no-store")
            dash_html = dash_resp.get_data(as_text=True)
            self.assertIn("Amine Tazi", dash_html)
            self.assertIn("Nadia Idrissi", dash_html)
            self.assertIn("1 / 1", dash_html)  # 1 Tangier / 1 Other city

            csrf_token = self._extract_csrf_token(dash_html)

            # Reject status update without valid CSRF token
            bad_csrf_resp = self.client.post(
                "/admin/orders/1/status",
                data={"status": "confirme", "csrf_token": "invalid"},
            )
            self.assertEqual(bad_csrf_resp.status_code, 400)

            # Valid status update
            update_resp = self.client.post(
                "/admin/orders/1/status",
                data={"status": "livre", "csrf_token": csrf_token},
            )
            self.assertEqual(update_resp.status_code, 302)

            filtered_resp = self.client.get("/admin?status=livre")
            filtered_html = filtered_resp.get_data(as_text=True)
            self.assertIn("Amine Tazi", filtered_html)
            self.assertNotIn("Nadia Idrissi", filtered_html)

            search_resp = self.client.get("/admin?q=Fès")
            search_html = search_resp.get_data(as_text=True)
            self.assertIn("Nadia Idrissi", search_html)
            self.assertNotIn("Amine Tazi", search_html)

            # Export UTF-8-SIG CSV for Excel
            csv_resp = self.client.get("/admin/export.csv")
            self.assertEqual(csv_resp.status_code, 200)
            self.assertIn("attachment;", csv_resp.headers.get("Content-Disposition", ""))
            raw_bytes = csv_resp.get_data()
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"), "Missing UTF-8 BOM for Excel")
            parsed_csv = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8-sig"))))
            self.assertEqual(len(parsed_csv), 3)
            self.assertEqual(parsed_csv[0][2], "status")
            statuses_by_name = {row[3]: row[2] for row in parsed_csv[1:]}
            self.assertEqual(statuses_by_name["Amine Tazi"], "livre")
            self.assertEqual(statuses_by_name["Nadia Idrissi"], "nouveau")

            # Logout clears session
            logout_resp = self.client.post("/admin/logout", data={"csrf_token": csrf_token})
            self.assertEqual(logout_resp.status_code, 302)
            after_logout = self.client.get("/admin")
            self.assertEqual(after_logout.status_code, 302)
            self.assertIn("/admin/login", after_logout.headers["Location"])

    def test_seo_favicon_and_404_routes(self):
        robots_resp = self.client.get("/robots.txt")
        self.assertEqual(robots_resp.status_code, 200)
        self.assertIn("text/plain", robots_resp.content_type)
        robots_text = robots_resp.get_data(as_text=True)
        self.assertIn("User-agent: *", robots_text)
        self.assertIn("Disallow: /admin", robots_text)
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
        favicon_resp.close()

        not_found_resp = self.client.get("/route-qui-nexiste-pas")
        self.assertEqual(not_found_resp.status_code, 404)
        not_found_html = not_found_resp.get_data(as_text=True)
        self.assertIn("404", not_found_html)
        self.assertIn("Retour à l'accueil", not_found_html)


if __name__ == "__main__":
    unittest.main()
