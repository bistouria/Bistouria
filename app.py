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

app = Flask(__name__)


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


if __name__ == "__main__":
    app.run(debug=True)
