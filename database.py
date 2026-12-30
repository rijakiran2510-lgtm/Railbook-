import sqlite3
from pathlib import Path
DB = Path(__file__).resolve().parent / "railway.db"
ROUTES = [
("Green Line Express","Rawalpindi","Lahore","08:00",2500,40),
("Pakistan Express","Rawalpindi","Karachi","16:30",6500,40),
("Khyber Mail","Rawalpindi","Hyderabad","18:00",5900,40),
("Islamabad-Sialkot Express","Islamabad","Sialkot","07:30",1800,30),
("Islamabad-Lahore Express","Islamabad","Lahore","09:00",2400,40),
("Rawalpindi-Faisalabad Express","Rawalpindi","Faisalabad","10:15",2100,30),
("Lahore-Multan Express","Lahore","Multan","11:00",2200,40),
("Lahore-Gujranwala Express","Lahore","Gujranwala","12:00",900,30),
("Lahore-Sialkot Express","Lahore","Sialkot","13:15",1300,30),
("Rawalpindi-Jhelum Express","Rawalpindi","Jhelum","14:00",800,30)]
def db():
    c=sqlite3.connect(DB, timeout=20); c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON"); return c
def init():
    c=db(); q=c.cursor()
    q.execute("""CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,full_name TEXT NOT NULL,email TEXT UNIQUE NOT NULL COLLATE NOCASE,password_hash TEXT NOT NULL,address TEXT NOT NULL,city TEXT NOT NULL,phone TEXT NOT NULL)""")
    q.execute("""CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),token_hash TEXT UNIQUE,expires_at TEXT)""")
    q.execute("""CREATE TABLE IF NOT EXISTS trains(id INTEGER PRIMARY KEY,name TEXT,origin TEXT,destination TEXT,departure_time TEXT,fare INTEGER,total_seats INTEGER,active INTEGER DEFAULT 1)""")
    q.execute("""CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY,ticket_number TEXT UNIQUE,user_id INTEGER REFERENCES users(id),train_id INTEGER REFERENCES trains(id),journey_date TEXT,passenger_name TEXT,fare INTEGER,payment_status TEXT DEFAULT 'Unpaid',status TEXT,seat_number TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    # Add columns when upgrading an older local database.
    for table, defs in {"trains":{"origin":"TEXT","destination":"TEXT","departure_time":"TEXT DEFAULT '09:00'","fare":"INTEGER DEFAULT 1500","active":"INTEGER DEFAULT 1"},"bookings":{"ticket_number":"TEXT","journey_date":"TEXT","passenger_name":"TEXT","fare":"INTEGER DEFAULT 0","payment_status":"TEXT DEFAULT 'Unpaid'","seat_number":"TEXT","user_id":"INTEGER"}}.items():
        have={r["name"] for r in q.execute(f"PRAGMA table_info({table})")}
        for col,typ in defs.items():
            if col not in have: q.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    if q.execute("SELECT COUNT(*) n FROM trains").fetchone()["n"]==0:
        q.executemany("INSERT INTO trains(name,origin,destination,departure_time,fare,total_seats) VALUES(?,?,?,?,?,?)",ROUTES)
    else:
        for row in ROUTES:
            if not q.execute("SELECT id FROM trains WHERE name=?",(row[0],)).fetchone():
                q.execute("INSERT INTO trains(name,origin,destination,departure_time,fare,total_seats) VALUES(?,?,?,?,?,?)",row)
    c.commit(); c.close()
