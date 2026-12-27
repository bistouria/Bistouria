import csv
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from flask import Flask, render_template, request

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
DATABASE_PATH = os.path.join(BASE_DIR, "orders.db")
CSV_PATH = os.path.join(BASE_DIR, "orders.csv")
STYLE_CSS_PATH = os.path.join(BASE_DIR, "static", "css", "style.css")

app = Flask(__name__)


@app.context_processor
def inject_css_version():
    try:
        css_version = int(os.path.getmtime(STYLE_CSS_PATH))
    except OSError:
        css_version = 1
    return {"css_version": css_version}


def initialize_database():
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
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


initialize_database()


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


@app.route("/api/orders", methods=["POST"])
def create_order():
    order = request.get_json(silent=True)
    if not isinstance(order, dict):
        return {"status": "error", "message": "A JSON object is required."}, 400

    required_fields = ("name", "phone", "city", "product_label")
    if any(not isinstance(order.get(field), str) or not order[field].strip() for field in required_fields):
        return {"status": "error", "message": "Required order fields are missing."}, 400

    addons = order.get("addons", [])
    if not isinstance(addons, list) or any(not isinstance(addon, str) for addon in addons):
        return {"status": "error", "message": "Addons must be a list of strings."}, 400

    optional_fields = ("lang", "product_key", "delivery_mode")
    if any(field in order and not isinstance(order[field], str) for field in optional_fields):
        return {"status": "error", "message": "Optional order fields must be strings."}, 400

    created_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017
    values = (
        created_at,
        order.get("lang", "fr"),
        order["name"].strip(),
        order["phone"].strip(),
        order["city"].strip(),
        order.get("product_key", ""),
        order["product_label"].strip(),
        json.dumps(addons, ensure_ascii=False),
        order.get("delivery_mode", ""),
    )

    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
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

    csv_exists = os.path.exists(CSV_PATH) and os.path.getsize(CSV_PATH) > 0
    csv_encoding = "utf-8" if csv_exists else "utf-8-sig"
    with open(CSV_PATH, "a", newline="", encoding=csv_encoding) as csv_file:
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
    app.run(debug=True)
