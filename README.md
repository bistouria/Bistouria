# Bistouria.ma

Bilingual (FR/EN) Flask e-commerce storefront for **Bistouria.ma** — surgical suture kits and 3-layer silicone practice pads for medical and nursing (ISPITS) students in Morocco.

## Stack & Structure

- `app.py` — Flask application, SEO endpoints (`/robots.txt`, `/sitemap.xml`), custom error handlers, and `POST /api/orders` logging (SQLite + UTF-8 BOM CSV) prior to WhatsApp redirection.
- `data.py` — Single source of truth for bilingual copy (`fr` / `en`), prices, Moroccan cities, and store metadata.
- `templates/` — Main storefront (`index.html`) and branded error pages (`404.html`, `500.html`).
- `static/` — Responsive clinical design system (`css/style.css`) and product/brand imagery (`images/`).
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

# 4. Run the local server (FLASK_DEBUG=1 enables auto-reload locally)
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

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
3. Go to the **Web** tab in the PythonAnywhere dashboard, ensure necessary environment variables (e.g., `BISTOURIA_WHATSAPP`, `FLASK_SECRET_KEY`) are configured in your WSGI file or environment, and click **Reload**.
