import hashlib
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from functools import wraps

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash

from backend.database import db, init

ROOT = Path(__file__).resolve().parent.parent

app = Flask(
    __name__,
    static_folder=str(ROOT / "frontend"),
    static_url_path="/static"
)

init()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def get_token():
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return request.cookies.get("token")


def current_user():
    token = get_token()
    if not token:
        return None

    c = db()
    try:
        row = c.execute("""
            SELECT u.id, u.full_name, u.email
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = %s AND s.expires_at > %s
        """, (token_hash(token), datetime.now(timezone.utc).isoformat())).fetchone()
        return row
    finally:
        c.close()


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify({"message": "Please login first."}), 401
        request.user = user
        return fn(*args, **kwargs)
    return wrapper


def make_ticket_number():
    return "RB" + secrets.token_hex(4).upper()


def promote_waiting(c, train_id, journey_date, seat_number):
    waiting = c.execute("""
        SELECT id FROM bookings
        WHERE train_id = %s AND journey_date = %s AND status = 'Waiting'
        ORDER BY created_at ASC, id ASC
        LIMIT 1
        FOR UPDATE
    """, (train_id, journey_date)).fetchone()

    if waiting:
        c.execute("""
            UPDATE bookings
            SET status = 'Confirmed', seat_number = %s
            WHERE id = %s
        """, (seat_number, waiting["id"]))
        return True

    return False


@app.route("/")
def home():
    return send_from_directory(ROOT / "frontend", "index.html")


@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "message": "RailBook API is running."})


@app.route("/api/signup", methods=["POST"])
def signup():
    data = request.get_json(silent=True) or {}

    required = ["full_name", "email", "password", "address", "city", "phone"]
    if any(not str(data.get(k, "")).strip() for k in required):
        return jsonify({"message": "Please fill all fields."}), 400

    c = db()
    try:
        c.execute("""
            INSERT INTO users
            (full_name, email, password_hash, address, city, phone)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            data["full_name"].strip(),
            data["email"].strip().lower(),
            generate_password_hash(data["password"]),
            data["address"].strip(),
            data["city"].strip(),
            data["phone"].strip()
        ))
        c.commit()
        return jsonify({"message": "Account created successfully."}), 201
    except Exception:
        c.rollback()
        return jsonify({"message": "Email already exists or signup failed."}), 400
    finally:
        c.close()


@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    c = db()
    try:
        user = c.execute(
            "SELECT * FROM users WHERE LOWER(email) = %s",
            (email,)
        ).fetchone()

        if not user or not check_password_hash(user["password_hash"], password):
            return jsonify({"message": "Invalid email or password."}), 401

        token = secrets.token_urlsafe(32)
        expiry = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()

        c.execute("""
            INSERT INTO sessions (user_id, token_hash, expires_at)
            VALUES (%s, %s, %s)
        """, (user["id"], token_hash(token), expiry))
        c.commit()

        return jsonify({
            "message": "Login successful.",
            "token": token,
            "user": {
                "id": user["id"],
                "full_name": user["full_name"],
                "email": user["email"]
            }
        })
    finally:
        c.close()


@app.route("/api/logout", methods=["POST"])
def logout():
    token = get_token()
    if token:
        c = db()
        try:
            c.execute(
                "DELETE FROM sessions WHERE token_hash = %s",
                (token_hash(token),)
            )
            c.commit()
        finally:
            c.close()

    return jsonify({"message": "Logged out successfully."})


@app.route("/api/me")
@login_required
def me():
    return jsonify({"user": dict(request.user)})


@app.route("/api/trains")
def trains():
    c = db()
    try:
        rows = c.execute("""
            SELECT t.id, t.name, t.origin, t.destination,
                   t.departure_time, t.fare, t.total_seats,
                   COUNT(b.id) FILTER (WHERE b.status = 'Confirmed') AS booked
            FROM trains t
            LEFT JOIN bookings b
              ON b.train_id = t.id
             AND b.journey_date >= %s
            WHERE t.active = 1
            GROUP BY t.id
            ORDER BY t.id
        """, (date.today().isoformat(),)).fetchall()

        result = []
        for row in rows:
            item = dict(row)
            item["available_seats"] = max(
                0, item["total_seats"] - item["booked"]
            )
            result.append(item)

        return jsonify(result)
    finally:
        c.close()


@app.route("/api/availability")
def availability():
    train_id = request.args.get("train_id")
    journey_date = request.args.get("journey_date")

    if not train_id or not journey_date:
        return jsonify({"message": "Train and journey date are required."}), 400

    c = db()
    try:
        train = c.execute(
            "SELECT total_seats FROM trains WHERE id = %s AND active = 1",
            (train_id,)
        ).fetchone()

        if not train:
            return jsonify({"message": "Train not found."}), 404

        counts = c.execute("""
            SELECT
              COUNT(*) FILTER (WHERE status = 'Confirmed') AS booked,
              COUNT(*) FILTER (WHERE status = 'Waiting') AS waiting
            FROM bookings
            WHERE train_id = %s AND journey_date = %s
        """, (train_id, journey_date)).fetchone()

        available = max(0, train["total_seats"] - counts["booked"])
        return jsonify({
            "available_seats": available,
            "waiting_list": counts["waiting"]
        })
    finally:
        c.close()


@app.route("/api/book", methods=["POST"])
@login_required
def book():
    data = request.get_json(silent=True) or {}
    train_id = data.get("train_id")
    journey_date = data.get("journey_date")
    passenger_name = str(data.get("passenger_name", "")).strip()

    if not train_id or not journey_date or not passenger_name:
        return jsonify({"message": "Train, journey date and passenger name are required."}), 400

    try:
        if date.fromisoformat(journey_date) < date.today():
            return jsonify({"message": "Journey date cannot be in the past."}), 400
    except ValueError:
        return jsonify({"message": "Invalid journey date."}), 400

    c = db()
    try:
        train = c.execute("""
            SELECT * FROM trains WHERE id = %s AND active = 1 FOR UPDATE
        """, (train_id,)).fetchone()

        if not train:
            return jsonify({"message": "Train not found."}), 404

        counts = c.execute("""
            SELECT COUNT(*) FILTER (WHERE status = 'Confirmed') AS booked
            FROM bookings
            WHERE train_id = %s AND journey_date = %s
        """, (train_id, journey_date)).fetchone()

        if counts["booked"] < train["total_seats"]:
            status = "Confirmed"
            used = c.execute("""
                SELECT seat_number FROM bookings
                WHERE train_id = %s AND journey_date = %s
                  AND status = 'Confirmed'
            """, (train_id, journey_date)).fetchall()

            used_seats = {r["seat_number"] for r in used}
            seat_number = next(
                (f"S{i}" for i in range(1, train["total_seats"] + 1)
                 if f"S{i}" not in used_seats),
                None
            )
        else:
            status = "Waiting"
            seat_number = None

        ticket = make_ticket_number()
        inserted = c.execute("""
            INSERT INTO bookings
            (ticket_number, user_id, train_id, journey_date,
             passenger_name, fare, status, seat_number)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (
            ticket, request.user["id"], train_id, journey_date,
            passenger_name, train["fare"], status, seat_number
        )).fetchone()

        c.commit()
        return jsonify({
            "message": "Booking created successfully.",
            "ticket_number": ticket,
            "booking_id": inserted["id"],
            "status": status,
            "seat_number": seat_number
        }), 201
    except Exception as e:
        c.rollback()
        return jsonify({"message": "Booking failed. Please try again."}), 500
    finally:
        c.close()


@app.route("/api/my-tickets")
@app.route("/api/bookings")
@login_required
def my_tickets():
    c = db()
    try:
        rows = c.execute("""
            SELECT b.id, b.ticket_number, b.passenger_name, b.journey_date,
                   b.fare, b.payment_status, b.status, b.seat_number,
                   t.name AS train_name, t.origin, t.destination,
                   t.departure_time
            FROM bookings b
            JOIN trains t ON t.id = b.train_id
            WHERE b.user_id = %s
            ORDER BY b.id DESC
        """, (request.user["id"],)).fetchall()

        return jsonify([dict(r) for r in rows])
    finally:
        c.close()


@app.route("/api/cancel", methods=["POST"])
@login_required
def cancel():
    data = request.get_json(silent=True) or {}
    booking_id = data.get("booking_id") or data.get("ticket_number")

    if not booking_id:
        return jsonify({"message": "Booking ID is required."}), 400

    c = db()
    try:
        booking = c.execute("""
            SELECT * FROM bookings
            WHERE (id::text = %s OR ticket_number = %s)
              AND user_id = %s
            FOR UPDATE
        """, (str(booking_id), str(booking_id), request.user["id"])).fetchone()

        if not booking:
            return jsonify({"message": "Booking not found."}), 404

        if booking["status"] not in ("Confirmed", "Waiting"):
            return jsonify({"message": "This booking cannot be cancelled."}), 400

        was_confirmed = booking["status"] == "Confirmed"
        old_seat = booking["seat_number"]

        c.execute("""
            UPDATE bookings
            SET status = 'Cancelled', seat_number = NULL
            WHERE id = %s
        """, (booking["id"],))

        promoted = False
        if was_confirmed:
            promoted = promote_waiting(
                c, booking["train_id"], booking["journey_date"], old_seat
            )

        c.commit()
        message = "Booking cancelled successfully."
        if promoted:
            message += " The next waiting passenger has been confirmed."

        return jsonify({"message": message})
    except Exception:
        c.rollback()
        return jsonify({"message": "Cancellation failed."}), 500
    finally:
        c.close()


@app.route("/api/public-status")
def public_status():
    c = db()
    try:
        rows = c.execute("""
            SELECT b.ticket_number, b.passenger_name, b.journey_date,
                   b.status, b.seat_number, t.name AS train_name
            FROM bookings b
            JOIN trains t ON t.id = b.train_id
            ORDER BY b.id DESC
            LIMIT 100
        """).fetchall()
        return jsonify([dict(r) for r in rows])
    finally:
        c.close()


if __name__ == "__main__":
    app.run(debug=False)