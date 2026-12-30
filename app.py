import hashlib,secrets,re
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from functools import wraps
from flask import Flask,jsonify,request,send_from_directory
from werkzeug.security import generate_password_hash,check_password_hash
from database import db,init
from queue_system import Queue
ROOT=Path(__file__).resolve().parent.parent
app=Flask(__name__,static_folder=str(ROOT/"frontend"),static_url_path="/static")
init()
attempts={}
def err(m,s=400): return jsonify({"message":m}),s
def digest(t): return hashlib.sha256(t.encode()).hexdigest()
@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"]="nosniff"; r.headers["X-Frame-Options"]="DENY"
    r.headers["Referrer-Policy"]="strict-origin-when-cross-origin"; r.headers["Cache-Control"]="no-store"
    return r
def user():
    a=request.headers.get("Authorization","")
    if not a.startswith("Bearer "): return None
    c=db(); x=c.execute("""SELECT u.id,u.full_name,u.email,u.address,u.city,u.phone FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?""",(digest(a[7:]),datetime.now(timezone.utc).isoformat())).fetchone(); c.close()
    return dict(x) if x else None
def auth(f):
    @wraps(f)
    def w(*a,**k):
        request.me=user()
        if not request.me:return err("Please log in first.",401)
        return f(*a,**k)
    return w
def expire():
    c=db(); c.execute("UPDATE bookings SET status='Expired',seat_number=NULL WHERE journey_date<? AND status IN ('Confirmed','Waiting')",(date.today().isoformat(),)); c.commit(); c.close()
def promote(q,train,day,seat):
    x=q.execute("SELECT id,ticket_number FROM bookings WHERE train_id=? AND journey_date=? AND status='Waiting' ORDER BY id LIMIT 1",(train,day)).fetchone()
    if x:q.execute("UPDATE bookings SET status='Confirmed',seat_number=? WHERE id=?",(seat,x["id"]))
    return x["ticket_number"] if x else None
@app.get("/")
def home(): return send_from_directory(ROOT/"frontend","index.html")
@app.get("/api/health")
def health(): return jsonify(message="RailBook API running")
@app.post("/api/signup")
def signup():
    d=request.get_json(silent=True) or {}; vals=[str(d.get(k,"")).strip() for k in ("full_name","email","address","city","phone")]; name,email,address,city,phone=vals; pw=str(d.get("password",""))
    if not all(vals) or not pw:return err("All fields are required.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email):return err("Enter a valid email.")
    if len(pw)<8:return err("Password must be at least 8 characters.")
    if not 7<=len(phone)<=20:return err("Enter a valid phone number.")
    c=db()
    try:c.execute("INSERT INTO users(full_name,email,password_hash,address,city,phone) VALUES(?,?,?,?,?,?)",(name,email.lower(),generate_password_hash(pw),address,city,phone));c.commit();return jsonify(message="Account created. Please log in."),201
    except Exception as e:return err("Email already registered." if "UNIQUE" in str(e) else "Signup failed.",409 if "UNIQUE" in str(e) else 500)
    finally:c.close()
@app.post("/api/login")
def login():
    d=request.get_json(silent=True) or {}; email=str(d.get("email","")).lower().strip(); pw=str(d.get("password","")); now=datetime.now().timestamp()
    history=[x for x in attempts.get(email,[]) if now-x<300]
    if len(history)>=8:return err("Too many login attempts. Wait five minutes.",429)
    c=db(); u=c.execute("SELECT id,password_hash FROM users WHERE email=?",(email,)).fetchone();c.close()
    if not u or not check_password_hash(u["password_hash"],pw):attempts[email]=history+[now];return err("Incorrect email or password.",401)
    attempts.pop(email,None); t=secrets.token_urlsafe(32); expiry=(datetime.now(timezone.utc)+timedelta(days=7)).isoformat()
    c=db();c.execute("INSERT INTO sessions(user_id,token_hash,expires_at) VALUES(?,?,?)",(u["id"],digest(t),expiry));c.commit();c.close()
    return jsonify(token=t,message="Login successful.")
@app.post("/api/logout")
@auth
def logout():
    c=db();c.execute("DELETE FROM sessions WHERE token_hash=?",(digest(request.headers["Authorization"][7:]),));c.commit();c.close();return jsonify(message="Logged out.")
@app.get("/api/me")
@auth
def me():return jsonify(request.me)
@app.get("/api/trains")
def trains():
    c=db();rows=c.execute("SELECT id,name,origin,destination,departure_time,fare,total_seats FROM trains WHERE active=1 ORDER BY origin,destination").fetchall();c.close();return jsonify([dict(x) for x in rows])
@app.get("/api/availability")
def availability():
    expire(); day=request.args.get("date","")
    try:
        if date.fromisoformat(day)<date.today():return err("Choose today or a future date.")
    except ValueError:return err("Valid journey date required.")
    c=db();out=[]
    for t in c.execute("SELECT * FROM trains WHERE active=1"):
        x=c.execute("""SELECT SUM(status='Confirmed') booked,SUM(status='Waiting') waiting FROM bookings WHERE train_id=? AND journey_date=?""",(t["id"],day)).fetchone()
        booked=x["booked"] or 0;out.append(dict(train_id=t["id"],name=t["name"],origin=t["origin"],destination=t["destination"],departure_time=t["departure_time"],fare=t["fare"],total_seats=t["total_seats"],booked_seats=booked,available_seats=max(0,t["total_seats"]-booked),waiting_passengers=x["waiting"] or 0))
    c.close();return jsonify(out)
@app.post("/api/book")
@auth
def book():
    d=request.get_json(silent=True) or {}
    try:tid=int(d["train_id"]);day=date.fromisoformat(d["journey_date"])
    except Exception:return err("Select route and valid journey date.")
    if day<date.today():return err("Journey date cannot be in the past.")
    c=db();q=c.cursor()
    try:
        t=q.execute("SELECT * FROM trains WHERE id=? AND active=1",(tid,)).fetchone()
        if not t:return err("Route not found.",404)
        occupied=q.execute("SELECT COUNT(*) n FROM bookings WHERE train_id=? AND journey_date=? AND status='Confirmed'",(tid,day.isoformat())).fetchone()["n"]
        status="Confirmed" if occupied<t["total_seats"] else "Waiting";seat=None
        if status=="Confirmed":
            used={x["seat_number"] for x in q.execute("SELECT seat_number FROM bookings WHERE train_id=? AND journey_date=? AND status='Confirmed'",(tid,day.isoformat()))}
            seat=next((f"{i:02d}" for i in range(1,t["total_seats"]+1) if f"{i:02d}" not in used),None)
        q.execute("INSERT INTO bookings(user_id,train_id,journey_date,passenger_name,fare,status,seat_number) VALUES(?,?,?,?,?,?,?)",(request.me["id"],tid,day.isoformat(),request.me["full_name"],t["fare"],status,seat))
        ticket=f"RB{q.lastrowid:06d}";q.execute("UPDATE bookings SET ticket_number=? WHERE id=?",(ticket,q.lastrowid));c.commit()
        return jsonify(ticket_number=ticket,status=status,fare=t["fare"],seat_number=seat,payment_status="Unpaid",message=f"Ticket {status}. Payment status: Unpaid."),201
    except Exception:c.rollback();app.logger.exception("booking");return err("Booking failed.",500)
    finally:c.close()
@app.get("/api/my-tickets")
@auth
def mytickets():
    expire();c=db();rows=c.execute("""SELECT b.ticket_number,b.journey_date,b.status,b.seat_number,b.fare,b.payment_status,b.passenger_name,t.name train_name,t.origin,t.destination,t.departure_time FROM bookings b JOIN trains t ON t.id=b.train_id WHERE b.user_id=? ORDER BY b.id DESC""",(request.me["id"],)).fetchall();c.close();return jsonify([dict(x) for x in rows])
@app.post("/api/cancel")
@auth
def cancel():
    d=request.get_json(silent=True) or {};ticket=str(d.get("ticket_number","")).strip();c=db();q=c.cursor()
    try:
        b=q.execute("SELECT * FROM bookings WHERE ticket_number=? AND user_id=? AND status IN ('Confirmed','Waiting')",(ticket,request.me["id"])).fetchone()
        if not b:return err("Active ticket not found.",404)
        q.execute("UPDATE bookings SET status='Cancelled',seat_number=NULL WHERE id=?",(b["id"],));promoted=None
        if b["status"]=="Confirmed":promoted=promote(q,b["train_id"],b["journey_date"],b["seat_number"])
        c.commit();return jsonify(message="Ticket cancelled."+(f" {promoted} promoted from waiting list." if promoted else ""),promoted_ticket=promoted)
    except Exception:c.rollback();return err("Cancellation failed.",500)
    finally:c.close()
@app.get("/api/public-status")
def board():
    expire();c=db();rows=c.execute("SELECT ticket_number,journey_date,status FROM bookings ORDER BY id DESC").fetchall();c.close();return jsonify([dict(x) for x in rows])
if __name__=="__main__":app.run(host="127.0.0.1",port=5000,debug=True)
