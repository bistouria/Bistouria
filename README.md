# Bistouria.ma

Bilingual (FR/EN) Flask e-commerce storefront for **Bistouria.ma** — surgical suture kits and 3-layer silicone practice pads for medical and nursing (ISPITS) students in Morocco.

## Stack & Structure

- `app.py` — Flask application, public routes (`/`, `/guide`, `/politique`, `/suivi`), SEO endpoints (`/robots.txt`, `/sitemap.xml`), security headers & IP rate limiting, `POST /api/orders` logging (SQLite + UTF-8 BOM CSV with UTM attribution), and protected `/admin` operations dashboard.
- `data.py` — Single source of truth for bilingual copy (`fr` / `en`), prices, Moroccan cities, and store metadata.
- `templates/` — Storefront (`index.html`), educational suture & ECOS hub (`guide.html`), delivery/compliance policy (`policy.html`), customer tracking (`track.html`), admin portal & printable delivery slip (`admin_login.html`, `admin.html`, `admin_slip.html`), and error pages (`404.html`, `500.html`).
- `static/` — Responsive clinical design system (`css/style.css`), storefront/UTM/checklist scripts (`js/main.js`, `js/slip.js`), and product/brand imagery (`images/`).
- `tests/` — Automated unit and integration tests (`test_app.py`).

## Local Setup

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 2. Install runtime dependencies
pip install -r requirements.txt

# 3. (Optional) Configure local environment variables
cp .env.example .env

# 4. Set an admin password to test the /admin orders dashboard locally (PowerShell example):
$env:BISTOURIA_ADMIN_PASSWORD="your-local-admin-password"

# 5. Run the local server (FLASK_DEBUG=1 enables auto-reload locally)
python app.py
```

- Storefront: `http://127.0.0.1:5000`
- Educational ECOS Guide: `http://127.0.0.1:5000/guide`
- Order Tracking: `http://127.0.0.1:5000/suivi`
- Delivery & Regulatory Policy: `http://127.0.0.1:5000/politique`
- Admin Dashboard: `http://127.0.0.1:5000/admin` (fails closed with HTTP `503` if `BISTOURIA_ADMIN_PASSWORD` is unset).

## Optional Marketing Pixels & UTM Attribution

- Incoming `utm_source`, `utm_medium`, `utm_campaign`, and `utm_content` parameters are captured automatically in `sessionStorage`, persisted with orders, exported in CSV, and summarized in `/admin`.
- Optional environment variables `META_PIXEL_ID` and `TIKTOK_PIXEL_ID` are disabled by default (rendering zero third-party scripts). When set, base pixel scripts load automatically and fire `InitiateCheckout` and `Purchase` / `SubmitForm` with dynamic `MAD` values.

## Linting & Automated Tests

Tests automatically isolate order writes to temporary paths and never touch local `orders.db` or `orders.csv`.

```bash
pip install ruff
ruff check .
python -m unittest discover -s tests -v
```

## Deployment (PythonAnywhere)

1. Push tested changes to the `main` branch on GitHub (`bistouria/Bistouria`).
2. Open a Bash console on PythonAnywhere and pull the latest changes:
   ```bash
   cd ~/mysite && git pull origin main
   pip install -r requirements.txt
   ```
3. Go to the **Web** tab in the PythonAnywhere dashboard, ensure your environment variables (`BISTOURIA_WHATSAPP`, `FLASK_SECRET_KEY`, `BISTOURIA_ADMIN_PASSWORD`, and optional `META_PIXEL_ID` / `TIKTOK_PIXEL_ID`) are configured in your WSGI file (`os.environ[...]`) or environment, and click **Reload**.
