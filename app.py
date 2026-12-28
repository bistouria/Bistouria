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
INVENTORY_ITEMS = (
    ("kit", "Kit Complet de Suture"),
    ("pad1", "Coussinet Modèle 1 (Classique 14 plaies)"),
    ("pad2", "Coussinet Modèle 2 (Multi-angles V / X)"),
)
INVENTORY_KEYS = frozenset(key for key, _ in INVENTORY_ITEMS)
LOW_STOCK_THRESHOLD = 3
UTM_FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_content")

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
    "en_livraison": "En livraison",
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
ORDER_REF_RE = re.compile(r"^BST-\d{8}-\d{3,}$")
PIXEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
FORMULA_PREFIXES = ("=", "+", "-", "@")

_RATE_LIMIT_LOCK = threading.Lock()
_ORDER_REQUEST_LOG = {}
_TRACK_REQUEST_LOG = {}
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
    TRACK_RATE_LIMIT_MAX=15,
    TRACK_RATE_LIMIT_WINDOW=60.0,
    ADMIN_LOGIN_RATE_LIMIT_MAX=5,
    ADMIN_LOGIN_RATE_LIMIT_WINDOW=300.0,
    DEFAULT_INVENTORY_STOCK=int(os.getenv("BISTOURIA_DEFAULT_STOCK", "10")),
)


def reset_rate_limits():
    with _RATE_LIMIT_LOCK:
        _ORDER_REQUEST_LOG.clear()
        _TRACK_REQUEST_LOG.clear()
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


def _consume_sliding_window(bucket_map, client_ip, max_requests, window):
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        timestamps = _prune_timestamps(bucket_map, client_ip, now, window)
        if len(timestamps) >= max_requests:
            return False
        timestamps.append(now)
        bucket_map[client_ip] = timestamps
        return True


def consume_order_rate_limit(client_ip):
    return _consume_sliding_window(
        _ORDER_REQUEST_LOG,
        client_ip,
        int(app.config["ORDER_RATE_LIMIT_MAX"]),
        float(app.config["ORDER_RATE_LIMIT_WINDOW"]),
    )


def consume_track_rate_limit(client_ip):
    return _consume_sliding_window(
        _TRACK_REQUEST_LOG,
        client_ip,
        int(app.config["TRACK_RATE_LIMIT_MAX"]),
        float(app.config["TRACK_RATE_LIMIT_WINDOW"]),
    )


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


def get_configured_pixels():
    raw_meta = os.getenv("META_PIXEL_ID", "").strip()
    raw_tiktok = os.getenv("TIKTOK_PIXEL_ID", "").strip()
    return {
        "meta_pixel_id": raw_meta if PIXEL_ID_RE.match(raw_meta) else "",
        "tiktok_pixel_id": raw_tiktok if PIXEL_ID_RE.match(raw_tiktok) else "",
    }


@app.context_processor
def inject_asset_versions_and_pixels():
    try:
        css_version = int(os.path.getmtime(STYLE_CSS_PATH))
    except OSError:
        css_version = 1
    try:
        js_version = int(os.path.getmtime(MAIN_JS_PATH))
    except OSError:
        js_version = 1
    context = {"css_version": css_version, "js_version": js_version}
    context.update(get_configured_pixels())
    return context


@app.after_request
def apply_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.path.startswith("/admin") or request.path.startswith("/suivi"):
        response.headers["Cache-Control"] = "no-store"
    return response


def build_order_ref(created_at_iso, order_id):
    try:
        dt = datetime.fromisoformat(created_at_iso)
        date_part = dt.strftime("%Y%m%d")
    except (TypeError, ValueError):
        date_part = datetime.now(timezone.utc).strftime("%Y%m%d")  # noqa: UP017
    return f"BST-{date_part}-{int(order_id):03d}"


def sanitize_utm_value(raw_val):
    if raw_val is None:
        return ""
    if not isinstance(raw_val, str):
        return None
    cleaned = raw_val.strip()[:120]
    return cleaned.lstrip("=+-@\t\r\n").strip()


def initialize_database(db_path=None):
    target_db = db_path or app.config["DATABASE_PATH"]
    default_stock = max(0, int(app.config.get("DEFAULT_INVENTORY_STOCK", 10)))
    now_iso = datetime.now(timezone.utc).isoformat()  # noqa: UP017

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
                status TEXT NOT NULL DEFAULT 'nouveau',
                order_ref TEXT NOT NULL DEFAULT '',
                utm_source TEXT NOT NULL DEFAULT '',
                utm_medium TEXT NOT NULL DEFAULT '',
                utm_campaign TEXT NOT NULL DEFAULT '',
                utm_content TEXT NOT NULL DEFAULT ''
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
        if "order_ref" not in columns:
            connection.execute(
                "ALTER TABLE orders ADD COLUMN order_ref TEXT NOT NULL DEFAULT ''"
            )
        for utm_col in UTM_FIELDS:
            if utm_col not in columns:
                connection.execute(
                    f"ALTER TABLE orders ADD COLUMN {utm_col} TEXT NOT NULL DEFAULT ''"
                )

        missing_refs = connection.execute(
            "SELECT id, created_at FROM orders WHERE order_ref IS NULL OR order_ref = ''"
        ).fetchall()
        for row_id, row_created_at in missing_refs:
            connection.execute(
                "UPDATE orders SET order_ref = ? WHERE id = ?",
                (build_order_ref(row_created_at, row_id), row_id),
            )

        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_orders_order_ref ON orders(order_ref)"
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory (
                item_key TEXT PRIMARY KEY,
                stock_qty INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        for item_key, _label in INVENTORY_ITEMS:
            connection.execute(
                """
                INSERT OR IGNORE INTO inventory (item_key, stock_qty, updated_at)
                VALUES (?, ?, ?)
                """,
                (item_key, default_stock, now_iso),
            )


def is_valid_moroccan_phone(phone):
    cleaned = re.sub(r"[\s.\-()]+", "", phone)
    return bool(MOROCCAN_PHONE_RE.match(cleaned))


def extract_phone_digits(phone):
    return re.sub(r"\D", "", phone or "")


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


def build_order_line_items(product_key, product_label, addons_list):
    price_key = PRODUCT_PRICE_KEYS.get(product_key)
    base_price = int((PRICES.get(price_key) if price_key else 0) or 0)
    items = [
        {
            "sku": f"BST-{product_key.upper()}" if product_key else "BST-ITEM",
            "label": product_label,
            "qty": 1,
            "amount": base_price,
        }
    ]
    for addon in addons_list:
        if addon in THREADS_ADDON_LABELS:
            addon_price = int(PRICES.get("addon_threads") or 0)
            addon_sku = "BST-ADDON-FILS"
        elif addon in PAD_ADDON_LABELS:
            addon_price = int(PRICES.get("addon_pad") or 0)
            addon_sku = "BST-ADDON-PAD"
        else:
            addon_price = 0
            addon_sku = "BST-ADDON"
        items.append(
            {
                "sku": addon_sku,
                "label": addon,
                "qty": 1,
                "amount": addon_price,
            }
        )
    return items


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


def _enrich_order_row(row):
    addons_list = parse_addons_json(row["addons"])
    status = row["status"] if row["status"] in VALID_ORDER_STATUSES else "nouveau"
    delivery_mode = row["delivery_mode"] or ""
    order_ref = row["order_ref"] or build_order_ref(row["created_at"], row["id"])
    row_keys = row.keys()
    utm_source = (row["utm_source"] if "utm_source" in row_keys else "") or ""
    utm_medium = (row["utm_medium"] if "utm_medium" in row_keys else "") or ""
    utm_campaign = (row["utm_campaign"] if "utm_campaign" in row_keys else "") or ""
    utm_content = (row["utm_content"] if "utm_content" in row_keys else "") or ""
    return {
        "id": row["id"],
        "order_ref": order_ref,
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
        "utm_source": utm_source,
        "utm_medium": utm_medium,
        "utm_campaign": utm_campaign,
        "utm_content": utm_content,
    }


def fetch_enriched_orders(db_path):
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT id, order_ref, created_at, lang, name, phone, city,
                   product_key, product_label, addons, delivery_mode, status,
                   utm_source, utm_medium, utm_campaign, utm_content
            FROM orders
            ORDER BY id DESC
            """
        ).fetchall()
    return [_enrich_order_row(row) for row in rows]


def fetch_single_order(db_path, order_id):
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT id, order_ref, created_at, lang, name, phone, city,
                   product_key, product_label, addons, delivery_mode, status,
                   utm_source, utm_medium, utm_campaign, utm_content
            FROM orders
            WHERE id = ?
            """,
            (order_id,),
        ).fetchone()
    return _enrich_order_row(row) if row else None


def fetch_inventory_status(db_path):
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = {
            row["item_key"]: row
            for row in connection.execute(
                "SELECT item_key, stock_qty, updated_at FROM inventory"
            ).fetchall()
        }

    items = []
    low_stock_count = 0
    for item_key, label in INVENTORY_ITEMS:
        row = rows.get(item_key)
        qty = int(row["stock_qty"]) if row else 0
        is_low = qty <= LOW_STOCK_THRESHOLD
        if is_low:
            low_stock_count += 1
        items.append(
            {
                "key": item_key,
                "label": label,
                "qty": qty,
                "is_low": is_low,
                "is_out": qty == 0,
            }
        )
    return {"items": items, "low_stock_count": low_stock_count}


def compute_admin_analytics(all_orders):
    total = len(all_orders)
    confirmed_count = sum(1 for o in all_orders if o["status"] == "confirme")
    in_delivery_count = sum(1 for o in all_orders if o["status"] == "en_livraison")
    delivered_count = sum(1 for o in all_orders if o["status"] == "livre")
    cancelled_count = sum(1 for o in all_orders if o["status"] == "annule")

    confirmed_pipeline = confirmed_count + in_delivery_count + delivered_count
    confirmation_rate = round((confirmed_pipeline / total) * 100, 1) if total else 0.0
    delivery_rate = round((delivered_count / total) * 100, 1) if total else 0.0
    cancellation_rate = round((cancelled_count / total) * 100, 1) if total else 0.0

    confirme_revenue = sum(
        o["amount"] for o in all_orders if o["status"] in ("confirme", "en_livraison")
    )
    livre_revenue = sum(o["amount"] for o in all_orders if o["status"] == "livre")
    validated_revenue = confirme_revenue + livre_revenue

    tangier_count = sum(
        1 for o in all_orders if o["city"].strip().lower() in TANGIER_CITY_NAMES
    )
    other_cities_count = total - tangier_count
    tangier_pct = round((tangier_count / total) * 100, 1) if total else 0.0
    other_cities_pct = round(100.0 - tangier_pct, 1) if total else 0.0

    pack_counts = dict.fromkeys(PRODUCT_LABEL_KEYS, 0)
    active_orders = [o for o in all_orders if o["status"] != "annule"]
    active_total = len(active_orders)
    for order in active_orders:
        pkey = order["product_key"]
        if pkey in pack_counts:
            pack_counts[pkey] += 1

    max_pack_count = max(pack_counts.values()) if pack_counts else 0
    top_packs = []
    for pkey, label_key in PRODUCT_LABEL_KEYS.items():
        count = pack_counts[pkey]
        share_pct = round((count / active_total) * 100, 1) if active_total else 0.0
        bar_pct = round((count / max_pack_count) * 100, 1) if max_pack_count else 0.0
        top_packs.append(
            {
                "key": pkey,
                "label": CONTENT["fr"][label_key],
                "count": count,
                "share_pct": share_pct,
                "bar_pct": bar_pct,
            }
        )
    top_packs.sort(key=lambda item: (-item["count"], item["key"]))

    utm_counts = {}
    utm_labels = {}
    for order in all_orders:
        raw_src = (order.get("utm_source") or "").strip()
        norm_key = raw_src.lower() if raw_src else "direct"
        if norm_key not in utm_labels:
            utm_labels[norm_key] = raw_src if raw_src else "Direct / Organique"
        utm_counts[norm_key] = utm_counts.get(norm_key, 0) + 1

    max_utm_count = max(utm_counts.values()) if utm_counts else 0
    utm_sources = [
        {
            "key": norm_key,
            "label": utm_labels[norm_key],
            "count": cnt,
            "share_pct": round((cnt / total) * 100, 1) if total else 0.0,
            "bar_pct": round((cnt / max_utm_count) * 100, 1) if max_utm_count else 0.0,
        }
        for norm_key, cnt in utm_counts.items()
    ]
    utm_sources.sort(key=lambda item: (-item["count"], item["key"]))

    return {
        "total": total,
        "confirmed_count": confirmed_count,
        "in_delivery_count": in_delivery_count,
        "confirmed_pipeline": confirmed_pipeline,
        "delivered_count": delivered_count,
        "cancelled_count": cancelled_count,
        "confirmation_rate": confirmation_rate,
        "delivery_rate": delivery_rate,
        "cancellation_rate": cancellation_rate,
        "confirme_revenue": confirme_revenue,
        "livre_revenue": livre_revenue,
        "validated_revenue": validated_revenue,
        "tangier_count": tangier_count,
        "other_cities_count": other_cities_count,
        "tangier_pct": tangier_pct,
        "other_cities_pct": other_cities_pct,
        "top_packs": top_packs,
        "utm_sources": utm_sources,
    }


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
            or needle in order["order_ref"].lower()
            or needle in (order.get("utm_source") or "").lower()
            or needle in (order.get("utm_campaign") or "").lower()
        ]
    return filtered


def build_structured_data(lang):
    t = CONTENT[lang]
    base_url = SITE_URL.rstrip("/")
    org_id = f"{base_url}/#organization"
    locality = "Tangier" if lang == "en" else "Tanger"

    product_specs = (
        ("kit", t["kit_name"], t["kit_desc"], "Pack-1.jpg", PRICES.get("kit")),
        ("pack2", t["pack2_name"], t["pack2_desc"], "skill-2.jpg", PRICES.get("pack2")),
        ("pad1", t["pad1_name"], t["pad1_desc"], "skill-2.jpg", PRICES.get("pad")),
        ("pad2", t["pad2_name"], t["pad2_desc"], "skill-1.jpg", PRICES.get("pad")),
        ("group3", t["group_title"], t["group_desc"], "Pack-1.jpg", PRICES.get("group3")),
    )

    graph = [
        {
            "@type": "LocalBusiness",
            "@id": org_id,
            "name": "Bistouria.ma",
            "url": f"{base_url}/",
            "logo": f"{base_url}/static/images/favicon.svg",
            "image": f"{base_url}/static/images/Pack-1.jpg",
            "description": t["meta_desc"],
            "email": CONTACT_EMAIL,
            "sameAs": [INSTAGRAM_URL],
            "priceRange": "MAD",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": locality,
                "addressRegion": "Tanger-Tétouan-Al Hoceïma",
                "addressCountry": "MA",
            },
            "areaServed": {
                "@type": "Country",
                "name": "Morocco",
            },
        }
    ]

    for sku, prod_name, prod_desc, img_name, raw_price in product_specs:
        has_active_price = raw_price is not None and int(raw_price) > 0
        offer = {
            "@type": "Offer",
            "url": f"{base_url}/#products",
            "priceCurrency": "MAD",
            "availability": (
                "https://schema.org/InStock"
                if has_active_price
                else "https://schema.org/PreOrder"
            ),
            "seller": {"@id": org_id},
        }
        if raw_price is not None:
            offer["price"] = int(raw_price)

        graph.append(
            {
                "@type": "Product",
                "@id": f"{base_url}/#product-{sku}",
                "sku": f"BST-{sku.upper()}",
                "name": prod_name,
                "description": prod_desc,
                "image": f"{base_url}/static/images/{img_name}",
                "brand": {"@type": "Brand", "name": "Bistouria.ma"},
                "offers": offer,
            }
        )

    return {
        "@context": "https://schema.org",
        "@graph": graph,
    }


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
        structured_data=build_structured_data(lang),
    )


@app.route("/guide")
def guide_page():
    lang = request.args.get("lang", "fr")
    if lang not in CONTENT:
        lang = "fr"
    return render_template(
        "guide.html",
        t=CONTENT[lang],
        instagram=INSTAGRAM_URL,
        email=CONTACT_EMAIL,
        site_url=SITE_URL,
    )


@app.route("/politique")
def policy_page():
    lang = request.args.get("lang", "fr")
    if lang not in CONTENT:
        lang = "fr"
    return render_template(
        "policy.html",
        t=CONTENT[lang],
        instagram=INSTAGRAM_URL,
        email=CONTACT_EMAIL,
        site_url=SITE_URL,
    )


@app.route("/suivi", methods=["GET", "POST"])
def track_order():
    lang = request.args.get("lang") or request.form.get("lang") or "fr"
    if lang not in CONTENT:
        lang = "fr"
    t = CONTENT[lang]

    source = request.form if request.method == "POST" else request.args
    raw_ref = (source.get("order_ref") or source.get("ref") or "").strip().upper().lstrip("#")
    raw_last4_input = (source.get("phone_last4") or source.get("last4") or "").strip()
    cleaned_last4 = extract_phone_digits(raw_last4_input)

    # Pre-fill GET /suivi?ref=BST-... cleanly without triggering lookup/error until phone_last4 is submitted
    has_lookup = request.method == "POST" or bool(raw_last4_input)
    if not has_lookup:
        return render_template(
            "track.html",
            t=t,
            whatsapp=WHATSAPP_NUMBER,
            instagram=INSTAGRAM_URL,
            email=CONTACT_EMAIL,
            submitted_ref=raw_ref,
            tracked_order=None,
            lookup_error=None,
        )

    if not consume_track_rate_limit(get_client_ip()):
        return (
            render_template(
                "track.html",
                t=t,
                whatsapp=WHATSAPP_NUMBER,
                instagram=INSTAGRAM_URL,
                email=CONTACT_EMAIL,
                submitted_ref=raw_ref,
                tracked_order=None,
                lookup_error=t["track_rate_limited"],
            ),
            429,
        )

    if not ORDER_REF_RE.match(raw_ref) or len(cleaned_last4) != 4:
        return (
            render_template(
                "track.html",
                t=t,
                whatsapp=WHATSAPP_NUMBER,
                instagram=INSTAGRAM_URL,
                email=CONTACT_EMAIL,
                submitted_ref=raw_ref,
                tracked_order=None,
                lookup_error=t["track_not_found"],
            ),
            404,
        )

    db_path = app.config["DATABASE_PATH"]
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT id, order_ref, created_at, lang, name, phone, city,
                   product_key, product_label, addons, delivery_mode, status,
                   utm_source, utm_medium, utm_campaign, utm_content
            FROM orders
            WHERE UPPER(order_ref) = ?
            """,
            (raw_ref,),
        ).fetchone()

    stored_digits = extract_phone_digits(row["phone"]) if row else ""
    if not row or len(stored_digits) < 4 or not secrets.compare_digest(stored_digits[-4:], cleaned_last4):
        return (
            render_template(
                "track.html",
                t=t,
                whatsapp=WHATSAPP_NUMBER,
                instagram=INSTAGRAM_URL,
                email=CONTACT_EMAIL,
                submitted_ref=raw_ref,
                tracked_order=None,
                lookup_error=t["track_not_found"],
            ),
            404,
        )

    enriched = _enrich_order_row(row)
    status = enriched["status"]
    is_tangier_pickup = enriched["delivery_mode"] == "pickup"
    step3_label = t["track_step_3_tangier"] if is_tangier_pickup else t["track_step_3_delivery"]

    # Stepper states: 'done', 'active', or 'pending'
    if status == "nouveau":
        step_states = ("active", "pending", "pending", "pending")
    elif status == "confirme":
        step_states = ("done", "active", "pending", "pending")
    elif status == "en_livraison":
        step_states = ("done", "done", "active", "pending")
    elif status == "livre":
        step_states = ("done", "done", "done", "done")
    else:  # annule
        step_states = ("pending", "pending", "pending", "pending")

    safe_tracked_order = {
        "order_ref": enriched["order_ref"],
        "created_display": enriched["created_display"],
        "status": status,
        "is_cancelled": status == "annule",
        "city": enriched["city"],
        "product_label": CONTENT[lang].get(
            PRODUCT_LABEL_KEYS.get(enriched["product_key"], ""),
            enriched["product_label"],
        ),
        "addons_list": enriched["addons_list"],
        "amount": enriched["amount"],
        "steps": (
            {"label": t["track_step_1"], "state": step_states[0]},
            {"label": t["track_step_2"], "state": step_states[1]},
            {"label": step3_label, "state": step_states[2]},
            {"label": t["track_step_4"], "state": step_states[3]},
        ),
    }

    return render_template(
        "track.html",
        t=t,
        whatsapp=WHATSAPP_NUMBER,
        instagram=INSTAGRAM_URL,
        email=CONTACT_EMAIL,
        submitted_ref=raw_ref,
        tracked_order=safe_tracked_order,
        lookup_error=None,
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
    sitemap_entries = (
        (f"{base_url}/", "weekly", "1.0"),
        (f"{base_url}/?lang=en", "weekly", "0.9"),
        (f"{base_url}/guide", "monthly", "0.8"),
        (f"{base_url}/guide?lang=en", "monthly", "0.8"),
        (f"{base_url}/politique", "monthly", "0.6"),
        (f"{base_url}/politique?lang=en", "monthly", "0.6"),
        (f"{base_url}/suivi", "monthly", "0.5"),
        (f"{base_url}/suivi?lang=en", "monthly", "0.5"),
    )
    url_blocks = [
        "  <url>\n"
        f"    <loc>{loc}</loc>\n"
        f"    <changefreq>{freq}</changefreq>\n"
        f"    <priority>{prio}</priority>\n"
        "  </url>"
        for loc, freq, prio in sitemap_entries
    ]
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(url_blocks)
        + "\n</urlset>\n"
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

    utm_values = []
    for utm_field in UTM_FIELDS:
        cleaned_utm = sanitize_utm_value(order.get(utm_field))
        if cleaned_utm is None:
            return {"status": "error", "message": f"Invalid {utm_field} parameter."}, 400
        utm_values.append(cleaned_utm)

    created_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017
    status = "nouveau"
    amount_mad = calculate_order_amount(product_key, cleaned_addons)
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
        *utm_values,
    )

    db_path = app.config["DATABASE_PATH"]
    csv_path = app.config["CSV_PATH"]
    initialize_database(db_path)

    with closing(sqlite3.connect(db_path)) as connection, connection:
        cursor = connection.execute(
            """
            INSERT INTO orders (
                created_at, lang, name, phone, city, product_key,
                product_label, addons, delivery_mode, status,
                utm_source, utm_medium, utm_campaign, utm_content
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        order_id = cursor.lastrowid
        order_ref = build_order_ref(created_at, order_id)
        connection.execute(
            "UPDATE orders SET order_ref = ? WHERE id = ?",
            (order_ref, order_id),
        )

    csv_exists = os.path.exists(csv_path) and os.path.getsize(csv_path) > 0
    csv_encoding = "utf-8" if csv_exists else "utf-8-sig"
    with open(csv_path, "a", newline="", encoding=csv_encoding) as csv_file:
        writer = csv.writer(csv_file)
        if not csv_exists:
            writer.writerow(
                (
                    "id",
                    "order_ref",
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
                    *UTM_FIELDS,
                )
            )
        writer.writerow((order_id, order_ref, *values))

    return {
        "status": "ok",
        "order_id": order_id,
        "order_ref": order_ref,
        "amount_mad": amount_mad,
    }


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

    db_path = app.config["DATABASE_PATH"]
    all_orders = fetch_enriched_orders(db_path)
    inventory_data = fetch_inventory_status(db_path)
    analytics = compute_admin_analytics(all_orders)

    total_orders = len(all_orders)
    new_orders = sum(1 for order in all_orders if order["status"] == "nouveau")
    tangier_orders = analytics["tangier_count"]
    other_city_orders = analytics["other_cities_count"]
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
        inventory=inventory_data,
        analytics=analytics,
        low_stock_threshold=LOW_STOCK_THRESHOLD,
        status_labels=ORDER_STATUS_LABELS,
        status_filter=status_filter,
        search_query=search_query,
        csrf_token=ensure_csrf_token(),
    )


@app.route("/admin/inventory", methods=["POST"])
def admin_update_inventory():
    if not get_admin_password():
        return render_admin_setup_missing()
    if session.get("admin_authenticated") is not True:
        return redirect(url_for("admin_login"))
    if not is_valid_csrf(request.form.get("csrf_token")):
        return {"status": "error", "message": "Invalid CSRF token."}, 400

    new_quantities = {}
    for item_key in INVENTORY_KEYS:
        raw_val = request.form.get(f"stock_{item_key}", "").strip()
        try:
            qty = int(raw_val)
        except ValueError:
            return {"status": "error", "message": f"Invalid stock value for {item_key}."}, 400
        if qty < 0 or qty > 100000:
            return {"status": "error", "message": f"Stock out of bounds for {item_key}."}, 400
        new_quantities[item_key] = qty

    db_path = app.config["DATABASE_PATH"]
    initialize_database(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()  # noqa: UP017
    with closing(sqlite3.connect(db_path)) as connection, connection:
        for item_key, qty in new_quantities.items():
            connection.execute(
                """
                UPDATE inventory
                SET stock_qty = ?, updated_at = ?
                WHERE item_key = ?
                """,
                (qty, now_iso, item_key),
            )

    return redirect(url_for("admin_dashboard") + "#inventaire")


@app.route("/admin/orders/<int:order_id>/slip")
def admin_order_slip(order_id):
    if not get_admin_password():
        return render_admin_setup_missing()
    if session.get("admin_authenticated") is not True:
        return redirect(url_for("admin_login"))

    order = fetch_single_order(app.config["DATABASE_PATH"], order_id)
    if not order:
        return render_template("404.html"), 404

    is_tangier_pickup = order["delivery_mode"] == "pickup"
    delivery_badge = "RETRAIT TANGER - 0 DH" if is_tangier_pickup else "LIVRAISON COD"
    line_items = build_order_line_items(
        order["product_key"],
        order["product_label"],
        order["addons_list"],
    )

    return render_template(
        "admin_slip.html",
        order=order,
        delivery_badge=delivery_badge,
        is_tangier_pickup=is_tangier_pickup,
        line_items=line_items,
        status_label=ORDER_STATUS_LABELS.get(order["status"], order["status"]),
        edu_notice=CONTENT["fr"]["edu_notice"],
        contact_email=CONTACT_EMAIL,
        site_url=SITE_URL,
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
            "order_ref",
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
            *UTM_FIELDS,
        )
    )
    for order in exported_orders:
        writer.writerow(
            (
                order["id"],
                order["order_ref"],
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
                order.get("utm_source", ""),
                order.get("utm_medium", ""),
                order.get("utm_campaign", ""),
                order.get("utm_content", ""),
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
    initialize_database()
    debug_enabled = os.getenv("FLASK_DEBUG", "").strip().lower() in {"1", "true", "yes"}
    app.run(debug=debug_enabled)
