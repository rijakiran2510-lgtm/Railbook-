import os
import psycopg
from psycopg.rows import dict_row

ROUTES = [
    ("Green Line Express", "Rawalpindi", "Lahore", "08:00", 2500, 40),
    ("Pakistan Express", "Rawalpindi", "Karachi", "16:30", 6500, 40),
    ("Khyber Mail", "Rawalpindi", "Hyderabad", "18:00", 5900, 40),
    ("Islamabad-Sialkot Express", "Islamabad", "Sialkot", "07:30", 1800, 30),
    ("Islamabad-Lahore Express", "Islamabad", "Lahore", "09:00", 2400, 40),
    ("Rawalpindi-Faisalabad Express", "Rawalpindi", "Faisalabad", "10:15", 2100, 30),
    ("Lahore-Multan Express", "Lahore", "Multan", "11:00", 2200, 40),
    ("Lahore-Gujranwala Express", "Lahore", "Gujranwala", "12:00", 900, 30),
    ("Lahore-Sialkot Express", "Lahore", "Sialkot", "13:15", 1300, 30),
    ("Rawalpindi-Jhelum Express", "Rawalpindi", "Jhelum", "14:00", 800, 30)
]

def db():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is missing.")
    return psycopg.connect(url, row_factory=dict_row, sslmode="require")

def init():
    with db() as c:
        c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id BIGSERIAL PRIMARY KEY,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            address TEXT NOT NULL,
            city TEXT NOT NULL,
            phone TEXT NOT NULL
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT REFERENCES users(id),
            token_hash TEXT UNIQUE,
            expires_at TEXT
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS trains (
            id BIGSERIAL PRIMARY KEY,
            name TEXT UNIQUE,
            origin TEXT,
            destination TEXT,
            departure_time TEXT,
            fare INTEGER,
            total_seats INTEGER,
            active INTEGER DEFAULT 1
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS bookings (
            id BIGSERIAL PRIMARY KEY,
            ticket_number TEXT UNIQUE,
            user_id BIGINT REFERENCES users(id),
            train_id BIGINT REFERENCES trains(id),
            journey_date TEXT,
            passenger_name TEXT,
            fare INTEGER,
            payment_status TEXT DEFAULT 'Unpaid',
            status TEXT,
            seat_number TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """)
        for route in ROUTES:
            c.execute("""
            INSERT INTO trains
            (name, origin, destination, departure_time, fare, total_seats)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (name) DO NOTHING
            """, route)