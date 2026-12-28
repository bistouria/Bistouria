import csv
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone

from flask import (
    Flask,
    Response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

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
MAIN_JS_PATH = os.path.join(BASE_DIR, "static", "js", "main.js")

PRODUCT_LABEL_KEYS = {
    "kit": "opt_kit",
    "pack2": "opt_pack",
    "pad1": "opt_pad1",
    "pad2": "opt_pad2",
    "group3": "opt_group3",
}
PRODUCT_PRICE_KEYS = {
    "kit": "kit",
    "pack2": "pack2",
    "pad1": "pad",
    "pad2": "pad",
    "group3": "group3",
}
THREADS_ADDON_LABELS = frozenset(
    {
        "threads",
        CONTENT["fr"]["addon_threads_title"],
        CONTENT["en"]["addon_threads_title"],
    }
)
PAD_ADDON_LABELS = frozenset(
    {
        "extra_pad",
        CONTENT["fr"]["addon_pad_title"],
        CONTENT["en"]["addon_pad_title"],
    }
)

ORDER_STATUS_LABELS = {
    "nouveau": "Nouveau",
    "confirme": "Confirmé",
    "livre": "Livré",
    "annule": "Annulé",
}
VALID_ORDER_STATUSES = frozenset(ORDER_STATUS_LABELS)
DELIVERY_MODE_LABELS = {
    "pickup": "Retrait Tanger",
    "home": "Domicile Tanger",
    "cod": "COD 24–48h",
    "": "À confirmer",
}
TANGIER_CITY_NAMES = frozenset({"tanger", "tangier"})

VALID_PRODUCT_KEYS = frozenset(PRODUCT_LABEL_KEYS)
VALID_CITIES = frozenset(city[key] for city in CITIES for key in ("value", "fr", "en"))
VALID_DELIVERY_MODES = frozenset({"", "pickup", "home", "cod"})
MOROCCAN_PHONE_RE = re.compile(r"^(?:(?:\+|00)?212|0)[5-7]\d{8}$")
FORMULA_PREFIXES = ("=", "+", "-", "@")

_RATE_LIMIT_LOCK = threading.Lock()
_ORDER_REQUEST_LOG = {}
_ADMIN_LOGIN_FAILURES = {}

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.urandom(32)
app.config.update(
    DATABASE_PATH=DATABASE_PATH,
    CSV_PATH=CSV_PATH,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    ORDER_RATE_LIMIT_MAX=10,
    ORDER_RATE_LIMIT_WINDOW=60.0,
    ADMIN_LOGIN_RATE_LIMIT_MAX=5,
    ADMIN_LOGIN_RATE_LIMIT_WINDOW=300.0,
)


def reset_rate_limits():
    with _RATE_LIMIT_LOCK:
        _ORDER_REQUEST_LOG.clear()
        _ADMIN_LOGIN_FAILURES.clear()


def get_client_ip():
    remote_addr = request.remote_addr or "127.0.0.1"
    if remote_addr.startswith("10."):
        real_ip = request.headers.get("X-Real-IP", "").strip()
        if real_ip:
            return real_ip
    return remote_addr


def _prune_timestamps(bucket_map, key, now, window):
    timestamps = [ts for ts in bucket_map.get(key, ()) if now - ts < window]
    if timestamps:
        bucket_map[key] = timestamps
    else:
        bucket_map.pop(key, None)
    if len(bucket_map) > 512:
        stale_keys = [
            ip
            for ip, ts_list in bucket_map.items()
            if not ts_list or now - ts_list[-1] >= window
        ]
        for ip in stale_keys:
            bucket_map.pop(ip, None)
    return timestamps


def consume_order_rate_limit(client_ip):
    max_requests = int(app.config["ORDER_RATE_LIMIT_MAX"])
    window = float(app.config["ORDER_RATE_LIMIT_WINDOW"])
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        timestamps = _prune_timestamps(_ORDER_REQUEST_LOG, client_ip, now, window)
        if len(timestamps) >= max_requests:
            return False
        timestamps.append(now)
        _ORDER_REQUEST_LOG[client_ip] = timestamps
        return True


def is_admin_login_rate_limited(client_ip):
    max_attempts = int(app.config["ADMIN_LOGIN_RATE_LIMIT_MAX"])
    window = float(app.config["ADMIN_LOGIN_RATE_LIMIT_WINDOW"])
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        timestamps = _prune_timestamps(_ADMIN_LOGIN_FAILURES, client_ip, now, window)
        return len(timestamps) >= max_attempts


def record_admin_login_failure(client_ip):
    window = float(app.config["ADMIN_LOGIN_RATE_LIMIT_WINDOW"])
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        timestamps = _prune_timestamps(_ADMIN_LOGIN_FAILURES, client_ip, now, window)
        timestamps.append(now)
        _ADMIN_LOGIN_FAILURES[client_ip] = timestamps


def clear_admin_login_failures(client_ip):
    with _RATE_LIMIT_LOCK:
        _ADMIN_LOGIN_FAILURES.pop(client_ip, None)


@app.context_processor
def inject_asset_versions():
    try:
        css_version = int(os.path.getmtime(STYLE_CSS_PATH))
    except OSError:
        css_version = 1
    try:
        js_version = int(os.path.getmtime(MAIN_JS_PATH))
    except OSError:
        js_version = 1
    return {"css_version": css_version, "js_version": js_version}


@app.after_request
def apply_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.path.startswith("/admin"):
        response.headers["Cache-Control"] = "no-store"
    return response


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
                delivery_mode TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'nouveau'
            )
            """
        )
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(orders)").fetchall()
        }
        if "status" not in columns:
            connection.execute(
                "ALTER TABLE orders ADD COLUMN status TEXT NOT NULL DEFAULT 'nouveau'"
            )


def is_valid_moroccan_phone(phone):
    cleaned = re.sub(r"[\s.\-()]+", "", phone)
    return bool(MOROCCAN_PHONE_RE.match(cleaned))


def calculate_order_amount(product_key, addons_list):
    price_key = PRODUCT_PRICE_KEYS.get(product_key)
    base_price = PRICES.get(price_key) if price_key else 0
    total = int(base_price or 0)
    for addon in addons_list:
        if addon in THREADS_ADDON_LABELS:
            total += int(PRICES.get("addon_threads") or 0)
        elif addon in PAD_ADDON_LABELS:
            total += int(PRICES.get("addon_pad") or 0)
    return total


def parse_addons_json(raw_addons):
    if not raw_addons:
        return []
    try:
        parsed = json.loads(raw_addons)
    except (TypeError, ValueError):
        return []
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return []


def format_order_timestamp(iso_str):
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError):
        return iso_str or ""


def get_admin_password():
    return os.getenv("BISTOURIA_ADMIN_PASSWORD", "").strip()


def ensure_csrf_token():
    token = session.get("csrf_token")
    if not isinstance(token, str) or not token:
        token = secrets.token_hex(32)
        session["csrf_token"] = token
    return token


def is_valid_csrf(submitted_token):
    expected = session.get("csrf_token", "")
    if not expected or not isinstance(submitted_token, str) or not submitted_token:
        return False
    return secrets.compare_digest(expected, submitted_token)


def render_admin_setup_missing():
    return render_template("admin_login.html", setup_missing=True), 503


def fetch_enriched_orders(db_path):
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT id, created_at, lang, name, phone, city,
                   product_key, product_label, addons, delivery_mode, status
            FROM orders
            ORDER BY id DESC
            """
        ).fetchall()

    enriched = []
    for row in rows:
        addons_list = parse_addons_json(row["addons"])
        status = row["status"] if row["status"] in VALID_ORDER_STATUSES else "nouveau"
        delivery_mode = row["delivery_mode"] or ""
        enriched.append(
            {
                "id": row["id"],
                "created_at": row["created_at"],
                "created_display": format_order_timestamp(row["created_at"]),
                "lang": row["lang"],
                "name": row["name"],
                "phone": row["phone"],
                "city": row["city"],
                "product_key": row["product_key"],
                "product_label": row["product_label"],
                "addons_list": addons_list,
                "delivery_mode": delivery_mode,
                "delivery_display": DELIVERY_MODE_LABELS.get(delivery_mode, delivery_mode),
                "status": status,
                "amount": calculate_order_amount(row["product_key"], addons_list),
            }
        )
    return enriched


def filter_orders(orders, status_filter, search_query):
    filtered = orders
    if status_filter in VALID_ORDER_STATUSES:
        filtered = [order for order in filtered if order["status"] == status_filter]
    if search_query:
        needle = search_query.lower()
        filtered = [
            order
            for order in filtered
            if needle in order["name"].lower()
            or needle in order["phone"].lower()
            or needle in order["city"].lower()
        ]
    return filtered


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
        "Disallow: /admin\n"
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
    if not consume_order_rate_limit(get_client_ip()):
        return {
            "status": "error",
            "message": "Too many order requests. Please wait a minute and try again.",
        }, 429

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
    status = "nouveau"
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
        status,
    )

    db_path = app.config["DATABASE_PATH"]
    csv_path = app.config["CSV_PATH"]
    initialize_database(db_path)

    with closing(sqlite3.connect(db_path)) as connection, connection:
        cursor = connection.execute(
            """
            INSERT INTO orders (
                created_at, lang, name, phone, city, product_key,
                product_label, addons, delivery_mode, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    "status",
                )
            )
        writer.writerow((order_id, *values))

    return {"status": "ok", "order_id": order_id}


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    admin_password = get_admin_password()
    if not admin_password:
        return render_admin_setup_missing()

    if session.get("admin_authenticated") is True and request.method == "GET":
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        client_ip = get_client_ip()
        if is_admin_login_rate_limited(client_ip):
            return (
                render_template(
                    "admin_login.html",
                    setup_missing=False,
                    csrf_token=ensure_csrf_token(),
                    error="Trop de tentatives de connexion. Veuillez réessayer dans quelques minutes.",
                ),
                429,
            )

        if not is_valid_csrf(request.form.get("csrf_token")):
            return (
                render_template(
                    "admin_login.html",
                    setup_missing=False,
                    csrf_token=ensure_csrf_token(),
                    error="Session expirée ou jeton CSRF invalide. Veuillez réessayer.",
                ),
                400,
            )

        submitted_password = request.form.get("password", "")
        if secrets.compare_digest(submitted_password, admin_password):
            clear_admin_login_failures(client_ip)
            session.clear()
            session["admin_authenticated"] = True
            ensure_csrf_token()
            return redirect(url_for("admin_dashboard"))

        record_admin_login_failure(client_ip)
        return (
            render_template(
                "admin_login.html",
                setup_missing=False,
                csrf_token=ensure_csrf_token(),
                error="Mot de passe incorrect.",
            ),
            401,
        )

    return render_template(
        "admin_login.html",
        setup_missing=False,
        csrf_token=ensure_csrf_token(),
        error=None,
    )


@app.route("/admin/logout", methods=["GET", "POST"])
def admin_logout():
    if not get_admin_password():
        return render_admin_setup_missing()
    if (
        request.method == "POST"
        and session.get("csrf_token")
        and not is_valid_csrf(request.form.get("csrf_token"))
    ):
        return {"status": "error", "message": "Invalid CSRF token."}, 400
    session.clear()
    return redirect(url_for("admin_login"))


@app.route("/admin")
def admin_dashboard():
    if not get_admin_password():
        return render_admin_setup_missing()
    if session.get("admin_authenticated") is not True:
        return redirect(url_for("admin_login"))

    all_orders = fetch_enriched_orders(app.config["DATABASE_PATH"])
    total_orders = len(all_orders)
    new_orders = sum(1 for order in all_orders if order["status"] == "nouveau")
    tangier_orders = sum(
        1
        for order in all_orders
        if order["city"].strip().lower() in TANGIER_CITY_NAMES
    )
    other_city_orders = total_orders - tangier_orders
    total_revenue = sum(
        order["amount"] for order in all_orders if order["status"] != "annule"
    )

    raw_status = request.args.get("status", "").strip()
    status_filter = raw_status if raw_status in VALID_ORDER_STATUSES else ""
    search_query = request.args.get("q", "").strip()

    visible_orders = filter_orders(all_orders, status_filter, search_query)

    return render_template(
        "admin.html",
        orders=visible_orders,
        kpis={
            "total_orders": total_orders,
            "new_orders": new_orders,
            "tangier_orders": tangier_orders,
            "other_city_orders": other_city_orders,
            "total_revenue": total_revenue,
        },
        status_labels=ORDER_STATUS_LABELS,
        status_filter=status_filter,
        search_query=search_query,
        csrf_token=ensure_csrf_token(),
    )


@app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
def admin_update_order_status(order_id):
    if not get_admin_password():
        return render_admin_setup_missing()
    if session.get("admin_authenticated") is not True:
        return redirect(url_for("admin_login"))
    if not is_valid_csrf(request.form.get("csrf_token")):
        return {"status": "error", "message": "Invalid CSRF token."}, 400

    new_status = request.form.get("status", "").strip()
    if new_status not in VALID_ORDER_STATUSES:
        return {"status": "error", "message": "Invalid order status."}, 400

    db_path = app.config["DATABASE_PATH"]
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as connection, connection:
        cursor = connection.execute(
            "UPDATE orders SET status = ? WHERE id = ?",
            (new_status, order_id),
        )
        if cursor.rowcount == 0:
            return render_template("404.html"), 404

    next_status = request.form.get("next_status", "").strip()
    next_q = request.form.get("next_q", "").strip()
    redirect_params = {}
    if next_status in VALID_ORDER_STATUSES:
        redirect_params["status"] = next_status
    if next_q:
        redirect_params["q"] = next_q
    return redirect(url_for("admin_dashboard", **redirect_params))


@app.route("/admin/export.csv")
def admin_export_csv():
    if not get_admin_password():
        return render_admin_setup_missing()
    if session.get("admin_authenticated") is not True:
        return redirect(url_for("admin_login"))

    all_orders = fetch_enriched_orders(app.config["DATABASE_PATH"])
    raw_status = request.args.get("status", "").strip()
    status_filter = raw_status if raw_status in VALID_ORDER_STATUSES else ""
    search_query = request.args.get("q", "").strip()
    exported_orders = filter_orders(all_orders, status_filter, search_query)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        (
            "id",
            "created_at",
            "status",
            "name",
            "phone",
            "city",
            "product_key",
            "product_label",
            "addons",
            "delivery_mode",
            "amount_mad",
            "lang",
        )
    )
    for order in exported_orders:
        writer.writerow(
            (
                order["id"],
                order["created_at"],
                order["status"],
                order["name"],
                order["phone"],
                order["city"],
                order["product_key"],
                order["product_label"],
                " + ".join(order["addons_list"]),
                order["delivery_mode"],
                order["amount"],
                order["lang"],
            )
        )

    csv_bytes = output.getvalue().encode("utf-8-sig")
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="bistouria_orders.csv"',
        },
    )


if __name__ == "__main__":
    debug_enabled = os.getenv("FLASK_DEBUG", "").strip().lower() in {"1", "true", "yes"}
    app.run(debug=debug_enabled)
