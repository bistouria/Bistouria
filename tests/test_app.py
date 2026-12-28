import csv
import html
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import closing
from unittest.mock import patch

from flask import Flask
from markupsafe import escape

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app, compute_admin_analytics, initialize_database, reset_rate_limits
from data import CONTENT, PRICES, SITE_URL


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
        self.assertIn('href="/suivi"', fr_html)
        self.assertIn('href="/guide"', fr_html)
        self.assertIn('href="/politique"', fr_html)
        self.assertIn('id="modal-track-link"', fr_html)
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
        js_body = js_resp.get_data(as_text=True)
        self.assertIn("openConfirmationModal", js_body)
        self.assertIn("copyTextWithFallback", js_body)
        self.assertIn("payload.order_ref", js_body)
        self.assertIn("captureIncomingUtms", js_body)
        self.assertIn("InitiateCheckout", js_body)
        self.assertIn("SubmitForm", js_body)
        js_resp.close()

        en_resp = self.client.get("/?lang=en")
        self.assertEqual(en_resp.status_code, 200)
        en_html = en_resp.get_data(as_text=True)
        self.assertIn(html.escape(CONTENT["en"]["hero_title"]), en_html)
        self.assertIn('href="/suivi?lang=en"', en_html)
        self.assertIn('href="/guide?lang=en"', en_html)
        self.assertIn('href="/politique?lang=en"', en_html)

        fallback_resp = self.client.get("/?lang=es")
        self.assertEqual(fallback_resp.status_code, 200)
        self.assertIn(CONTENT["fr"]["hero_title"], fallback_resp.get_data(as_text=True))

    def test_environment_gated_meta_and_tiktok_pixels(self):
        # Default (unset): zero pixel scripts rendered
        with patch.dict(os.environ, {"META_PIXEL_ID": "", "TIKTOK_PIXEL_ID": ""}, clear=False):
            clean_html = self.client.get("/").get_data(as_text=True)
            self.assertNotIn("connect.facebook.net", clean_html)
            self.assertNotIn("analytics.tiktok.com", clean_html)
            self.assertNotIn("fbq('init'", clean_html)
            self.assertNotIn("ttq.load(", clean_html)

        # Configured: standard Meta & TikTok base snippets injected cleanly
        with patch.dict(
            os.environ,
            {"META_PIXEL_ID": "123456789012345", "TIKTOK_PIXEL_ID": "C9BISTOURIA123"},
            clear=False,
        ):
            pixel_html = self.client.get("/").get_data(as_text=True)
            self.assertIn("connect.facebook.net/en_US/fbevents.js", pixel_html)
            self.assertIn("fbq('init', '123456789012345')", pixel_html)
            self.assertIn("analytics.tiktok.com/i18n/pixel/events.js", pixel_html)
            self.assertIn("ttq.load('C9BISTOURIA123')", pixel_html)

    def test_bilingual_guide_and_politique_pages(self):
        with patch.dict(os.environ, {"META_PIXEL_ID": "", "TIKTOK_PIXEL_ID": ""}, clear=False):
            guide_fr = self.client.get("/guide")
            self.assertEqual(guide_fr.status_code, 200)
            guide_fr_html = guide_fr.get_data(as_text=True)
            self.assertIn(str(escape(CONTENT["fr"]["technique_simple_name"])), guide_fr_html)
            self.assertIn(str(escape(CONTENT["fr"]["technique_blair_name"])), guide_fr_html)
            self.assertIn(str(escape(CONTENT["fr"]["technique_continuous_name"])), guide_fr_html)
            self.assertIn(str(escape(CONTENT["fr"]["technique_knot_name"])), guide_fr_html)
            self.assertIn('id="ecos-checklist"', guide_fr_html)
            self.assertNotIn("<script>", guide_fr_html)

            guide_en = self.client.get("/guide?lang=en")
            self.assertEqual(guide_en.status_code, 200)
            guide_en_html = guide_en.get_data(as_text=True)
            self.assertIn(str(escape(CONTENT["en"]["guide_title"])), guide_en_html)
            self.assertIn('id="ecos-checklist"', guide_en_html)

            policy_fr = self.client.get("/politique")
            self.assertEqual(policy_fr.status_code, 200)
            policy_fr_html = policy_fr.get_data(as_text=True)
            self.assertIn("84-12", policy_fr_html)
            self.assertIn("9023.00", policy_fr_html)
            self.assertIn("0 MAD", policy_fr_html)

            policy_en = self.client.get("/politique?lang=en")
            self.assertEqual(policy_en.status_code, 200)
            policy_en_html = policy_en.get_data(as_text=True)
            self.assertIn("84-12", policy_en_html)
            self.assertIn("9023.00", policy_en_html)
            self.assertIn(str(escape(CONTENT["en"]["policy_title"])), policy_en_html)

    def test_homepage_json_ld_seo_and_mobile_ux_markup(self):
        for lang_code, expected_city in (("fr", "Tanger"), ("en", "Tangier")):
            url = "/" if lang_code == "fr" else "/?lang=en"
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)
            page_html = resp.get_data(as_text=True)

            ld_match = re.search(
                r'<script type="application/ld\+json">(.*?)</script>',
                page_html,
                re.DOTALL,
            )
            self.assertIsNotNone(ld_match, f"Missing JSON-LD script for lang={lang_code}")
            ld_data = json.loads(ld_match.group(1))
            self.assertEqual(ld_data["@context"], "https://schema.org")
            graph = ld_data["@graph"]

            businesses = [item for item in graph if item.get("@type") == "LocalBusiness"]
            self.assertEqual(len(businesses), 1)
            self.assertEqual(businesses[0]["address"]["addressLocality"], expected_city)
            self.assertEqual(businesses[0]["address"]["addressCountry"], "MA")

            products = [item for item in graph if item.get("@type") == "Product"]
            self.assertEqual(len(products), 5)
            kit_node = next(item for item in products if item["sku"] == "BST-KIT")
            self.assertEqual(kit_node["offers"]["priceCurrency"], "MAD")
            if PRICES["kit"] is not None:
                self.assertEqual(kit_node["offers"]["price"], int(PRICES["kit"]))

            self.assertIn('fetchpriority="high"', page_html)
            self.assertIn('loading="lazy"', page_html)
            self.assertIn('decoding="async"', page_html)
            self.assertIn('aria-expanded="true"', page_html)
            self.assertIn('aria-controls="faq-panel-1"', page_html)
            self.assertIn('id="order-modal"', page_html)
            self.assertIn('id="modal-copy-btn"', page_html)
            self.assertIn('id="back-to-top"', page_html)
            self.assertIn('id="error-phone"', page_html)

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

    def test_backward_compatible_sqlite_status_order_ref_and_utm_migration(self):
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
            row = conn.execute(
                "SELECT name, city, status, order_ref, utm_source, utm_campaign FROM orders WHERE id = 1"
            ).fetchone()
            inv_rows = conn.execute(
                "SELECT item_key, stock_qty FROM inventory ORDER BY item_key"
            ).fetchall()

        self.assertEqual(
            row,
            ("Salma Benali", "Rabat", "nouveau", "BST-20261201-001", "", ""),
        )
        self.assertEqual([r[0] for r in inv_rows], ["kit", "pad1", "pad2"])

    def test_create_order_generates_order_ref_persists_utms_and_saves_csv(self):
        resp1 = self.client.post(
            "/api/orders",
            json=self._valid_payload(
                utm_source="instagram",
                utm_medium="story",
                utm_campaign="ecos_2027",
                utm_content="video_demo_1",
            ),
        )
        self.assertEqual(resp1.status_code, 200)
        data1 = resp1.get_json()
        self.assertEqual(data1["status"], "ok")
        self.assertEqual(data1["order_id"], 1)
        self.assertRegex(data1["order_ref"], r"^BST-\d{8}-001$")
        self.assertIsInstance(data1["amount_mad"], int)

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
        data2 = resp2.get_json()
        self.assertEqual(data2["order_id"], 2)
        self.assertRegex(data2["order_ref"], r"^BST-\d{8}-002$")

        with closing(sqlite3.connect(self.test_db_path)) as conn:
            rows = conn.execute(
                """
                SELECT id, order_ref, utm_source, utm_medium, utm_campaign, utm_content
                FROM orders ORDER BY id
                """
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[0],
            (1, data1["order_ref"], "instagram", "story", "ecos_2027", "video_demo_1"),
        )
        self.assertEqual(rows[1], (2, data2["order_ref"], "", "", "", ""))

        with open(self.test_csv_path, encoding="utf-8-sig", newline="") as csv_file:
            csv_rows = list(csv.reader(csv_file))
        self.assertEqual(len(csv_rows), 3)
        self.assertEqual(csv_rows[0][0], "id")
        self.assertEqual(csv_rows[0][1], "order_ref")
        self.assertEqual(csv_rows[0][-4:], ["utm_source", "utm_medium", "utm_campaign", "utm_content"])
        self.assertEqual(csv_rows[1][1], data1["order_ref"])
        self.assertEqual(csv_rows[1][4], "Youssef Alami")
        self.assertEqual(csv_rows[1][-4:], ["instagram", "story", "ecos_2027", "video_demo_1"])

    def test_customer_tracking_suivi_prefill_en_livraison_privacy_and_rate_limit(self):
        create_resp = self.client.post(
            "/api/orders",
            json=self._valid_payload(
                name="Hajar Bennani",
                phone="0698765432",
                city="Tanger",
                product_key="kit",
                delivery_mode="pickup",
            ),
        )
        order_ref = create_resp.get_json()["order_ref"]

        # Initial GET /suivi and pre-filled GET /suivi?ref=BST-... render cleanly with HTTP 200 and no error
        self.assertIsInstance(app, Flask)
        page_resp = self.client.get("/suivi")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn(str(escape(CONTENT["fr"]["track_title"])), page_resp.get_data(as_text=True))

        prefill_resp = self.client.get(f"/suivi?ref={order_ref}")
        self.assertEqual(prefill_resp.status_code, 200)
        prefill_html = prefill_resp.get_data(as_text=True)
        self.assertIn(f'value="{order_ref}"', prefill_html)
        self.assertNotIn(CONTENT["fr"]["track_not_found"], prefill_html)

        # Wrong last 4 digits must be rejected (404) without leaking order details
        wrong_resp = self.client.post(
            "/suivi",
            data={"order_ref": order_ref, "phone_last4": "0000"},
        )
        self.assertEqual(wrong_resp.status_code, 404)
        wrong_html = wrong_resp.get_data(as_text=True)
        self.assertIn(CONTENT["fr"]["track_not_found"], wrong_html)
        self.assertNotIn("Hajar Bennani", wrong_html)
        self.assertNotIn("0698765432", wrong_html)

        # Update status in /admin to en_livraison and verify 3rd step becomes active in /suivi
        with patch.dict(os.environ, {"BISTOURIA_ADMIN_PASSWORD": "test-admin-secret"}):
            self._login_admin("test-admin-secret")
            dash_html = self.client.get("/admin").get_data(as_text=True)
            csrf_token = self._extract_csrf_token(dash_html)
            upd = self.client.post(
                "/admin/orders/1/status",
                data={"status": "en_livraison", "csrf_token": csrf_token},
            )
            self.assertEqual(upd.status_code, 302)

        ok_resp = self.client.post(
            "/suivi",
            data={"order_ref": f"#{order_ref.lower()}", "phone_last4": "5432"},
        )
        self.assertEqual(ok_resp.status_code, 200)
        ok_html = ok_resp.get_data(as_text=True)
        self.assertIn(order_ref, ok_html)
        self.assertIn(CONTENT["fr"]["track_step_3_tangier"], ok_html)
        self.assertRegex(
            ok_html,
            r'class="step-item step-active">\s*<span class="step-dot"[^>]*>\s*3\s*</span>',
        )
        self.assertNotIn("0698765432", ok_html)
        self.assertNotIn("Hajar Bennani", ok_html)

        # English tracking view works as well
        en_ok = self.client.get(f"/suivi?lang=en&order_ref={order_ref}&phone_last4=5432")
        self.assertEqual(en_ok.status_code, 200)
        en_track_html = en_ok.get_data(as_text=True)
        self.assertIn(CONTENT["en"]["track_step_3_tangier"], en_track_html)

        # Rate limit on /suivi lookup attempts
        reset_rate_limits()
        for _ in range(app.config["TRACK_RATE_LIMIT_MAX"]):
            r = self.client.post(
                "/suivi",
                data={"order_ref": order_ref, "phone_last4": "9999"},
                environ_base={"REMOTE_ADDR": "198.51.100.77"},
            )
            self.assertEqual(r.status_code, 404)

        limited = self.client.post(
            "/suivi",
            data={"order_ref": order_ref, "phone_last4": "5432"},
            environ_base={"REMOTE_ADDR": "198.51.100.77"},
        )
        self.assertEqual(limited.status_code, 429)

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
            self._valid_payload(utm_source=["invalid"]),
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
            for path in ("/admin", "/admin/login", "/admin/export.csv", "/admin/orders/1/slip"):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 503)
                self.assertIn("BISTOURIA_ADMIN_PASSWORD", resp.get_data(as_text=True))

            post_resp = self.client.post("/admin/orders/1/status", data={"status": "confirme"})
            self.assertEqual(post_resp.status_code, 503)

            inv_resp = self.client.post("/admin/inventory", data={"stock_kit": "5"})
            self.assertEqual(inv_resp.status_code, 503)

    def test_admin_denies_unauthenticated_access_and_rate_limits_login(self):
        with patch.dict(os.environ, {"BISTOURIA_ADMIN_PASSWORD": "test-admin-secret"}):
            for path in ("/admin", "/admin/export.csv", "/admin/orders/1/slip"):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 302)
                self.assertIn("/admin/login", resp.headers["Location"])

            status_resp = self.client.post("/admin/orders/1/status", data={"status": "confirme"})
            self.assertEqual(status_resp.status_code, 302)
            self.assertIn("/admin/login", status_resp.headers["Location"])

            inv_resp = self.client.post("/admin/inventory", data={"stock_kit": "5"})
            self.assertEqual(inv_resp.status_code, 302)
            self.assertIn("/admin/login", inv_resp.headers["Location"])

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

    def test_admin_slip_inventory_analytics_utm_and_export(self):
        o1 = self.client.post(
            "/api/orders",
            json=self._valid_payload(
                name="Amine Tazi",
                city="Tanger",
                phone="0611111111",
                product_key="kit",
                delivery_mode="pickup",
                utm_source="instagram",
                utm_medium="bio",
                utm_campaign="launch_tanger",
            ),
        ).get_json()
        o2 = self.client.post(
            "/api/orders",
            json=self._valid_payload(
                name="Nadia Idrissi",
                city="Fès",
                phone="0622222222",
                product_key="kit",
                delivery_mode="cod",
                utm_source="tiktok",
                utm_campaign="osce_prep",
            ),
        ).get_json()
        self.client.post(
            "/api/orders",
            json=self._valid_payload(
                name="Omar Alaoui",
                city="Rabat",
                phone="0633333333",
                product_key="pack2",
                addons=[],
                delivery_mode="cod",
            ),
        )
        self.client.post(
            "/api/orders",
            json=self._valid_payload(
                name="Sara Chraibi",
                city="Tanger",
                phone="0644444444",
                product_key="pad1",
                addons=[],
                delivery_mode="home",
            ),
        )

        with patch.dict(os.environ, {"BISTOURIA_ADMIN_PASSWORD": "test-admin-secret"}):
            login_resp = self._login_admin("test-admin-secret")
            self.assertEqual(login_resp.status_code, 302)

            dash_resp = self.client.get("/admin")
            self.assertEqual(dash_resp.status_code, 200)
            dash_html = dash_resp.get_data(as_text=True)
            self.assertIn("en_livraison", dash_html)
            self.assertIn("Sources d'acquisition (UTM)", dash_html)
            self.assertIn("instagram", dash_html)
            csrf_token = self._extract_csrf_token(dash_html)

            # Set statuses: order 1 -> livre, order 2 -> en_livraison, order 3 -> annule, order 4 -> nouveau
            self.client.post(
                "/admin/orders/1/status",
                data={"status": "livre", "csrf_token": csrf_token},
            )
            self.client.post(
                "/admin/orders/2/status",
                data={"status": "en_livraison", "csrf_token": csrf_token},
            )
            self.client.post(
                "/admin/orders/3/status",
                data={"status": "annule", "csrf_token": csrf_token},
            )

            # Verify Printable Delivery Slip
            slip1 = self.client.get("/admin/orders/1/slip")
            self.assertEqual(slip1.status_code, 200)
            slip1_html = slip1.get_data(as_text=True)
            self.assertIn(o1["order_ref"], slip1_html)
            self.assertIn("RETRAIT TANGER - 0 DH", slip1_html)

            slip2 = self.client.get("/admin/orders/2/slip")
            self.assertEqual(slip2.status_code, 200)
            slip2_html = slip2.get_data(as_text=True)
            self.assertIn(o2["order_ref"], slip2_html)
            self.assertIn("LIVRAISON COD", slip2_html)

            # Update Inventory
            inv_update = self.client.post(
                "/admin/inventory",
                data={
                    "stock_kit": "2",
                    "stock_pad1": "0",
                    "stock_pad2": "12",
                    "csrf_token": csrf_token,
                },
            )
            self.assertEqual(inv_update.status_code, 302)

            # Verify Analytics (livre + en_livraison = 2/4 confirmed pipeline = 50.0%)
            updated_html = self.client.get("/admin").get_data(as_text=True)
            self.assertIn("Alerte stock faible : 2 article(s)", updated_html)
            self.assertIn("50.0%", updated_html)
            self.assertIn("25.0%", updated_html)

            sample_orders = [
                {"status": "livre", "amount": 250, "city": "Tanger", "product_key": "kit", "utm_source": "instagram"},
                {"status": "en_livraison", "amount": 250, "city": "Fès", "product_key": "kit", "utm_source": "instagram"},
                {"status": "annule", "amount": 150, "city": "Rabat", "product_key": "pack2", "utm_source": ""},
                {"status": "nouveau", "amount": 85, "city": "Tangier", "product_key": "pad1", "utm_source": "tiktok"},
            ]
            stats = compute_admin_analytics(sample_orders)
            self.assertEqual(stats["confirmation_rate"], 50.0)
            self.assertEqual(stats["delivery_rate"], 25.0)
            self.assertEqual(stats["cancellation_rate"], 25.0)
            self.assertEqual(stats["validated_revenue"], 500)
            self.assertEqual(stats["utm_sources"][0]["label"], "instagram")
            self.assertEqual(stats["utm_sources"][0]["count"], 2)

            # Verify Export CSV includes order_ref, updated statuses, and UTM columns
            csv_resp = self.client.get("/admin/export.csv")
            self.assertEqual(csv_resp.status_code, 200)
            raw_bytes = csv_resp.get_data()
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))
            parsed_csv = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8-sig"))))
            self.assertEqual(parsed_csv[0][1], "order_ref")
            self.assertEqual(parsed_csv[0][-4:], ["utm_source", "utm_medium", "utm_campaign", "utm_content"])
            rows_by_name = {row[4]: row for row in parsed_csv[1:]}
            self.assertEqual(rows_by_name["Amine Tazi"][3], "livre")
            self.assertEqual(rows_by_name["Amine Tazi"][-4:], ["instagram", "bio", "launch_tanger", ""])
            self.assertEqual(rows_by_name["Nadia Idrissi"][3], "en_livraison")

    def test_seo_favicon_sitemap_and_404_routes(self):
        robots_resp = self.client.get("/robots.txt")
        self.assertEqual(robots_resp.status_code, 200)
        robots_text = robots_resp.get_data(as_text=True)
        self.assertIn("Disallow: /admin", robots_text)
        self.assertIn(f"Sitemap: {SITE_URL.rstrip('/')}/sitemap.xml", robots_text)

        sitemap_resp = self.client.get("/sitemap.xml")
        self.assertEqual(sitemap_resp.status_code, 200)
        sitemap_text = sitemap_resp.get_data(as_text=True)
        root = ET.fromstring(sitemap_text)
        self.assertTrue(root.tag.endswith("urlset"))
        base = SITE_URL.rstrip("/")
        for expected_url in (
            f"{base}/",
            f"{base}/?lang=en",
            f"{base}/guide",
            f"{base}/guide?lang=en",
            f"{base}/politique",
            f"{base}/politique?lang=en",
            f"{base}/suivi",
            f"{base}/suivi?lang=en",
        ):
            self.assertIn(expected_url, sitemap_text)

        favicon_resp = self.client.get("/favicon.ico")
        self.assertEqual(favicon_resp.status_code, 200)
        favicon_resp.close()

        not_found_resp = self.client.get("/route-qui-nexiste-pas")
        self.assertEqual(not_found_resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
