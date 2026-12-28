import csv
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from flask import Flask, Response, render_template, request, send_from_directory

from data import (
    CITIES,
    CONTACT_EMAIL,
    CONTENT,
    INSTAGRAM_URL,
    PRICES,
    SITE_URL,
    WHATSAPP_NUMBER,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.getenv("BISTOURIA_DB_PATH", os.path.join(BASE_DIR, "orders.db"))
CSV_PATH = os.getenv("BISTOURIA_CSV_PATH", os.path.join(BASE_DIR, "orders.csv"))
STYLE_CSS_PATH = os.path.join(BASE_DIR, "static", "css", "style.css")

PRODUCT_LABEL_KEYS = {
    "kit": "opt_kit",
    "pack2": "opt_pack",
    "pad1": "opt_pad1",
    "pad2": "opt_pad2",
    "group3": "opt_group3",
}
VALID_PRODUCT_KEYS = frozenset(PRODUCT_LABEL_KEYS)
VALID_CITIES = frozenset(city[key] for city in CITIES for key in ("value", "fr", "en"))
VALID_DELIVERY_MODES = frozenset({"", "pickup", "home", "cod"})
MOROCCAN_PHONE_RE = re.compile(r"^(?:(?:\+|00)?212|0)[5-7]\d{8}$")
FORMULA_PREFIXES = ("=", "+", "-", "@")

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.urandom(32)
app.config["DATABASE_PATH"] = DATABASE_PATH
app.config["CSV_PATH"] = CSV_PATH


@app.context_processor
def inject_css_version():
    try:
        css_version = int(os.path.getmtime(STYLE_CSS_PATH))
    except OSError:
        css_version = 1
    return {"css_version": css_version}


def initialize_database(db_path=None):
    target_db = db_path or app.config["DATABASE_PATH"]
    with closing(sqlite3.connect(target_db)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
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


def is_valid_moroccan_phone(phone):
    cleaned = re.sub(r"[\s.\-()]+", "", phone)
    return bool(MOROCCAN_PHONE_RE.match(cleaned))


@app.route("/")
def index():
    lang = request.args.get("lang", "fr")
    if lang not in CONTENT:
        lang = "fr"
    return render_template(
        "index.html",
        t=CONTENT[lang],
        prices=PRICES,
        cities=CITIES,
        whatsapp=WHATSAPP_NUMBER,
        instagram=INSTAGRAM_URL,
        email=CONTACT_EMAIL,
        site_url=SITE_URL,
    )


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(
        os.path.join(app.root_path, "static", "images"),
        "favicon.svg",
        mimetype="image/svg+xml",
    )


@app.route("/robots.txt")
def robots_txt():
    base_url = SITE_URL.rstrip("/")
    content = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )
    return Response(content, mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    base_url = SITE_URL.rstrip("/")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <url>\n"
        f"    <loc>{base_url}/</loc>\n"
        "    <changefreq>weekly</changefreq>\n"
        "    <priority>1.0</priority>\n"
        "  </url>\n"
        "  <url>\n"
        f"    <loc>{base_url}/?lang=en</loc>\n"
        "    <changefreq>weekly</changefreq>\n"
        "    <priority>0.8</priority>\n"
        "  </url>\n"
        "</urlset>\n"
    )
    return Response(xml, mimetype="application/xml")


@app.errorhandler(404)
def page_not_found(_error):
    return render_template("404.html"), 404


@app.errorhandler(500)
def internal_server_error(_error):
    return render_template("500.html"), 500


@app.route("/api/orders", methods=["POST"])
def create_order():
    order = request.get_json(silent=True)
    if not isinstance(order, dict):
        return {"status": "error", "message": "A JSON object is required."}, 400

    honeypot = order.get("website", "")
    if not isinstance(honeypot, str):
        return {"status": "error", "message": "Invalid form payload."}, 400
    if honeypot.strip():
        return {"status": "ok", "ignored": True}, 200

    lang = order.get("lang", "fr")
    if not isinstance(lang, str) or lang not in CONTENT:
        return {"status": "error", "message": "Invalid language code."}, 400

    required_fields = ("name", "phone", "city", "product_key")
    if any(not isinstance(order.get(field), str) or not order[field].strip() for field in required_fields):
        return {"status": "error", "message": "Required order fields are missing."}, 400

    name = order["name"].strip()
    if len(name) < 2 or len(name) > 120 or name.startswith(FORMULA_PREFIXES):
        return {"status": "error", "message": "Invalid customer name."}, 400

    phone = order["phone"].strip()
    if not is_valid_moroccan_phone(phone):
        return {"status": "error", "message": "Invalid Moroccan phone number."}, 400

    city = order["city"].strip()
    if city not in VALID_CITIES:
        return {"status": "error", "message": "Invalid city selection."}, 400

    product_key = order["product_key"].strip()
    if product_key not in VALID_PRODUCT_KEYS:
        return {"status": "error", "message": "Invalid product selection."}, 400

    raw_label = order.get("product_label")
    if raw_label is None:
        product_label = CONTENT[lang][PRODUCT_LABEL_KEYS[product_key]]
    elif (
        not isinstance(raw_label, str)
        or not raw_label.strip()
        or len(raw_label.strip()) > 200
        or raw_label.strip().startswith(FORMULA_PREFIXES)
    ):
        return {"status": "error", "message": "Invalid product label."}, 400
    else:
        product_label = raw_label.strip()

    addons = order.get("addons", [])
    if (
        not isinstance(addons, list)
        or len(addons) > 5
        or any(
            not isinstance(addon, str)
            or not addon.strip()
            or len(addon.strip()) > 200
            or addon.strip().startswith(FORMULA_PREFIXES)
            for addon in addons
        )
    ):
        return {"status": "error", "message": "Addons must be a valid list of strings."}, 400
    cleaned_addons = [addon.strip() for addon in addons]

    delivery_mode = order.get("delivery_mode", "")
    if not isinstance(delivery_mode, str) or delivery_mode not in VALID_DELIVERY_MODES:
        return {"status": "error", "message": "Invalid delivery mode."}, 400

    created_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017
    values = (
        created_at,
        lang,
        name,
        phone,
        city,
        product_key,
        product_label,
        json.dumps(cleaned_addons, ensure_ascii=False),
        delivery_mode,
    )

    db_path = app.config["DATABASE_PATH"]
    csv_path = app.config["CSV_PATH"]
    initialize_database(db_path)

    with closing(sqlite3.connect(db_path)) as connection, connection:
        cursor = connection.execute(
            """
            INSERT INTO orders (
                created_at, lang, name, phone, city, product_key,
                product_label, addons, delivery_mode
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        order_id = cursor.lastrowid

    csv_exists = os.path.exists(csv_path) and os.path.getsize(csv_path) > 0
    csv_encoding = "utf-8" if csv_exists else "utf-8-sig"
    with open(csv_path, "a", newline="", encoding=csv_encoding) as csv_file:
        writer = csv.writer(csv_file)
        if not csv_exists:
            writer.writerow(
                (
                    "id",
                    "created_at",
                    "lang",
                    "name",
                    "phone",
                    "city",
                    "product_key",
                    "product_label",
                    "addons",
                    "delivery_mode",
                )
            )
        writer.writerow((order_id, *values))

    return {"status": "ok", "order_id": order_id}


if __name__ == "__main__":
    debug_enabled = os.getenv("FLASK_DEBUG", "").strip().lower() in {"1", "true", "yes"}
    app.run(debug=debug_enabled)
