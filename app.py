import hmac
import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = Path(__file__).resolve().parent
ON_RENDER = bool(os.environ.get("RENDER"))  # Render sets this variable for you


def database_url():
    """SQLite file by default. Set DATABASE_URL to use Postgres (data then survives redeploys)."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        return "sqlite:///" + (BASE_DIR / "cafes.db").as_posix()
    return url.replace("postgres://", "postgresql://", 1)


app = Flask(__name__)
app.config.update(
    SQLALCHEMY_DATABASE_URI=database_url(),
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=ON_RENDER,  # cookies only over https once deployed
    MAX_CONTENT_LENGTH=64 * 1024,     # forms are tiny; refuse anything bigger
)
if ON_RENDER:  # behind Render's proxy: trust it for the visitor's real IP
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = secrets.token_urlsafe(9)
    print(f"\n * ADMIN_PASSWORD is not set. Temporary admin password for this run: {ADMIN_PASSWORD}\n")

db = SQLAlchemy(app)

# key: (database column, label when present, label when missing, icon)
FEATURES = {
    "wifi": ("has_wifi", "Wi-Fi", "No Wi-Fi", "📶"),
    "sockets": ("has_sockets", "Sockets", "No sockets", "🔌"),
    "toilet": ("has_toilet", "Toilet", "No toilet", "🚻"),
    "calls": ("can_take_calls", "Calls OK", "No calls", "📞"),
}
SEATS = ("0-10", "10-20", "20-30", "30-40", "40-50", "50+")
SORTS = (("name", "Name (A to Z)"), ("cheapest", "Cheapest coffee"), ("priciest", "Priciest coffee"), ("seats", "Most seats"))


class Cafe(db.Model):
    __tablename__ = "cafe"  # the table that already exists in cafes.db
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(250), unique=True, nullable=False)
    map_url = db.Column(db.String(500), nullable=False)
    img_url = db.Column(db.String(500), nullable=False)
    location = db.Column(db.String(250), nullable=False)
    has_sockets = db.Column(db.Boolean, nullable=False)
    has_toilet = db.Column(db.Boolean, nullable=False)
    has_wifi = db.Column(db.Boolean, nullable=False)
    can_take_calls = db.Column(db.Boolean, nullable=False)
    seats = db.Column(db.String(250))
    coffee_price = db.Column(db.String(250))

    @property
    def seats_label(self):  # the data has both "0-10" and "0 - 10": tidy it up for display
        return (self.seats or "").replace(" ", "").replace("-", "–") or "unknown"

    @property
    def seats_value(self):
        match = re.search(r"\d+", self.seats or "")
        return int(match.group()) if match else 0

    @property
    def price_value(self):
        match = re.search(r"\d+(?:\.\d+)?", self.coffee_price or "")
        return float(match.group()) if match else None

    @property
    def features(self):
        return [{"key": key, "on": getattr(self, col), "text": on if getattr(self, col) else off, "icon": icon}
                for key, (col, on, off, icon) in FEATURES.items()]

    def to_dict(self):
        return {column.name: getattr(self, column.name) for column in self.__table__.columns}


def seed_if_empty():
    """Fill an empty database (for example a brand-new Postgres one) from the shipped cafes.db."""
    source = BASE_DIR / "cafes.db"
    if db.session.scalar(db.select(func.count(Cafe.id))) or not source.exists():
        return
    con = sqlite3.connect(source)
    con.row_factory = sqlite3.Row
    columns = ("name", "map_url", "img_url", "location", "has_sockets", "has_toilet",
               "has_wifi", "can_take_calls", "seats", "coffee_price")
    for row in con.execute(f"SELECT {', '.join(columns)} FROM cafe"):
        data = dict(row)
        for key in ("has_sockets", "has_toilet", "has_wifi", "can_take_calls"):
            data[key] = bool(data[key])
        db.session.add(Cafe(**data))
    db.session.commit()
    con.close()


with app.app_context():
    db.create_all()
    seed_if_empty()


# ---------- searching ----------

def find_cafes(args):
    stmt = db.select(Cafe)
    q = args.get("q", "").strip()[:80]
    if q:
        stmt = stmt.where(or_(Cafe.name.icontains(q, autoescape=True), Cafe.location.icontains(q, autoescape=True)))
    if args.get("location"):
        stmt = stmt.where(Cafe.location == args["location"])
    for key, (column, *_rest) in FEATURES.items():
        if args.get(key) == "1":
            stmt = stmt.where(getattr(Cafe, column).is_(True))
    cafes = db.session.scalars(stmt).all()

    sort = args.get("sort", "name")
    if sort == "cheapest":
        cafes.sort(key=lambda c: (c.price_value is None, c.price_value or 0))
    elif sort == "priciest":
        cafes.sort(key=lambda c: (c.price_value is None, -(c.price_value or 0)))
    elif sort == "seats":
        cafes.sort(key=lambda c: -c.seats_value)
    else:
        cafes.sort(key=lambda c: c.name.lower())
    return cafes


# ---------- safety helpers ----------

def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


@app.before_request
def check_csrf():  # every form must carry the secret token from the visitor's own session
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400)


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' https: data:; style-src 'self' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; script-src 'self'; form-action 'self'; base-uri 'self'; frame-ancestors 'none'")
    return response


@app.context_processor
def inject_globals():
    return {"csrf_token": csrf_token, "is_admin": bool(session.get("admin"))}


_hits = defaultdict(deque)


def blocked(bucket, limit, seconds):
    """True if this visitor already used up `limit` tries in the last `seconds`."""
    now, hits = time.time(), _hits[(bucket, request.remote_addr)]
    while hits and now - hits[0] > seconds:
        hits.popleft()
    return len(hits) >= limit


def record(bucket):
    _hits[(bucket, request.remote_addr)].append(time.time())


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            flash("Log in as admin to do that.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapper


def safe_next(target):  # only ever redirect to a page on this site
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("index")


# ---------- validating the "add a café" form ----------

def is_https_url(value):
    parts = urlparse(value)
    return parts.scheme == "https" and bool(parts.netloc) and len(value) <= 500 and not re.search(r"\s", value)


def validate_cafe(form):
    data = {key: form.get(key, "").strip() for key in ("name", "location", "map_url", "img_url", "seats", "coffee_price")}
    errors = {}
    if not 2 <= len(data["name"]) <= 80:
        errors["name"] = "Enter the café's name (2 to 80 characters)."
    if not 2 <= len(data["location"]) <= 60:
        errors["location"] = "Enter the area, for example Shoreditch."
    if not is_https_url(data["map_url"]):
        errors["map_url"] = "Paste a full map link that starts with https://"
    if not is_https_url(data["img_url"]):
        errors["img_url"] = "Paste a full photo link that starts with https://"
    if data["seats"] not in SEATS:
        errors["seats"] = "Choose how many seats it has."
    try:
        price = Decimal(data["coffee_price"].lstrip("£").strip())
        if not 0 < price <= 20:
            raise InvalidOperation
        data["coffee_price"] = f"£{price:.2f}"
    except InvalidOperation:
        errors["coffee_price"] = "Enter the price of a coffee, for example 2.80."
    return data, errors


# ---------- pages ----------

@app.get("/")
def index():
    cafes = find_cafes(request.args)
    total = db.session.scalar(db.select(func.count(Cafe.id)))
    locations = db.session.scalars(db.select(Cafe.location).distinct().order_by(Cafe.location)).all()
    filtered = bool(request.args.get("q", "").strip() or request.args.get("location")
                    or any(request.args.get(key) == "1" for key in FEATURES))
    return render_template("index.html", cafes=cafes, total=total, locations=locations, filtered=filtered,
                           features=FEATURES, sorts=SORTS, args=request.args)


@app.get("/cafe/<int:cafe_id>")
def cafe_detail(cafe_id):
    return render_template("cafe.html", cafe=db.get_or_404(Cafe, cafe_id))


@app.route("/add", methods=["GET", "POST"])
def add_cafe():
    form, errors, checked = {}, {}, set()
    if request.method == "POST":
        if request.form.get("company"):  # hidden field only robots fill in
            return redirect(url_for("index"))
        form, errors = validate_cafe(request.form)
        checked = {key for key in FEATURES if request.form.get(key) == "1"}
        if not errors and db.session.scalar(db.select(Cafe).where(func.lower(Cafe.name) == form["name"].lower())):
            errors["name"] = "That café is already listed."
        if not errors and blocked("add", 5, 3600):
            flash("You have added a few cafés already. Please try again later.", "error")
            return render_template("add.html", form=form, errors=errors, checked=checked, seats=SEATS,
                                   features=FEATURES, locations=[]), 429
        if not errors:
            cafe = Cafe(**form, **{col: key in checked for key, (col, *_rest) in FEATURES.items()})
            db.session.add(cafe)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                errors["name"] = "That café is already listed."
            else:
                record("add")
                flash(f"Added {cafe.name}. Thank you!", "ok")
                return redirect(url_for("cafe_detail", cafe_id=cafe.id))
    locations = db.session.scalars(db.select(Cafe.location).distinct().order_by(Cafe.location)).all()
    return render_template("add.html", form=form, errors=errors, checked=checked, seats=SEATS,
                           features=FEATURES, locations=locations), (400 if errors else 200)


@app.post("/cafe/<int:cafe_id>/delete")
@admin_required
def delete_cafe(cafe_id):
    cafe = db.get_or_404(Cafe, cafe_id)
    name = cafe.name
    db.session.delete(cafe)
    db.session.commit()
    flash(f"Deleted {name}.", "ok")
    return redirect(url_for("index"))


@app.route("/admin", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if blocked("login", 5, 300):
            flash("Too many wrong passwords. Try again in a few minutes.", "error")
            return render_template("login.html"), 429
        if hmac.compare_digest(request.form.get("password", "").encode(), ADMIN_PASSWORD.encode()):
            session.clear()
            session["admin"] = True
            flash("You are logged in as admin. You can now delete cafés.", "ok")
            return redirect(safe_next(request.args.get("next")))
        record("login")
        flash("That password is not right.", "error")
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    flash("You are logged out.", "ok")
    return redirect(url_for("index"))


# ---------- a small JSON API (same filters as the website) ----------

@app.get("/api/cafes")
def api_cafes():
    return jsonify(cafes=[cafe.to_dict() for cafe in find_cafes(request.args)])


@app.get("/api/cafes/<int:cafe_id>")
def api_cafe(cafe_id):
    return jsonify(cafe=db.get_or_404(Cafe, cafe_id).to_dict())


# ---------- error pages ----------

@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(413)
def problem(error):
    messages = {400: "That request could not be processed. Go back, refresh the page and try again.",
                404: "We could not find that page. The café may have been removed.",
                413: "That submission is too large."}
    if request.path.startswith("/api/"):
        return jsonify(error=error.name), error.code
    return render_template("error.html", code=error.code, message=messages.get(error.code, error.name)), error.code


if __name__ == "__main__":
    app.run(debug=True)
