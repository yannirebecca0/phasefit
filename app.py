"""PhaseFit - cycle-aware training dashboard with Strava sync. Single-user, local-first (SQLite)."""
import os, threading, json, time, random, secrets, sqlite3, statistics
from datetime import date, timedelta
import requests
from flask import Flask, jsonify, request, redirect, session, send_from_directory

DB = os.environ.get("DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "petalpace.db"))
CID, SECRET = os.environ.get("STRAVA_CLIENT_ID"), os.environ.get("STRAVA_CLIENT_SECRET")
REDIRECT = os.environ.get("STRAVA_REDIRECT_URI", "http://localhost:5001/auth/strava/callback")
VERIFY = os.environ.get("STRAVA_VERIFY_TOKEN", "phasefit")
API = "https://www.strava.com/api/v3"
app = Flask(__name__, static_folder="static", static_url_path="/static")
app.secret_key = os.environ.get("SECRET_KEY", secrets.token_hex(16))

# ---------- storage ----------
_tx = threading.local()  # when set, q() reuses one connection and commits once (fast bulk writes)
def q(sql, args=(), one=False, write=False):
    tx = getattr(_tx, "c", None); c = tx or sqlite3.connect(DB); c.row_factory = sqlite3.Row
    try:
        r = c.execute(sql, args)
        rows = r.fetchall(); tx or c.commit()
        return (rows[0] if rows else None) if one else rows
    finally: tx or c.close()

for s in ["CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)",
          "CREATE TABLE IF NOT EXISTS act(id INTEGER PRIMARY KEY, day TEXT, name TEXT, sport TEXT, secs INT, dist REAL, hr REAL, src TEXT)",
          "CREATE TABLE IF NOT EXISTS chk(day TEXT PRIMARY KEY, energy INT, mood INT, sore INT, sleep REAL, sym TEXT, src TEXT)",
          "CREATE TABLE IF NOT EXISTS per(day TEXT PRIMARY KEY, src TEXT)"]: q(s)

def kget(k, d=None):
    r = q("SELECT v FROM kv WHERE k=?", (k,), one=True); return json.loads(r["v"]) if r else d
def kset(k, v): q("INSERT OR REPLACE INTO kv VALUES(?,?)", (k, json.dumps(v)))
def wipe(src=None):
    for t in ("act", "chk", "per"):
        q(f"DELETE FROM {t}" + (" WHERE src=?" if src else ""), (src,) if src else ())

# ---------- cycle science (estimates, not diagnosis) ----------
def avg_len(starts, default=28):
    s = sorted(starts); g = [(b - a).days for a, b in zip(s, s[1:]) if 18 <= (b - a).days <= 45][-6:]
    return round(statistics.mean(g)) if g else default

def phase_for(day, starts, default=28):
    s = sorted(starts); prior = [x for x in s if x <= day]
    if not prior: return None
    st = prior[-1]; nxt = next((x for x in s if x > day), None); avg = avg_len(s, default)
    diff = (day - st).days
    if nxt:
        L = (nxt - st).days
        if not 18 <= L <= 45: L = avg
        if diff >= L: return None
        pred = False
    else:
        L = avg; pred = diff >= L; diff %= L
    cd, ov = diff + 1, max(L - 14, 8)
    ph = "menstrual" if cd <= phase_for.plen else "follicular" if cd < ov - 1 else "ovulatory" if cd <= ov + 1 else "luteal"
    return dict(phase=ph, day=cd, length=L, predicted=pred)
phase_for.plen = 5

# ---------- training load ----------
FACT = dict(Run=1.0, TrailRun=1.0, Ride=.8, Swim=.9, WeightTraining=.7, Workout=.8, Walk=.4, Hike=.55, Yoga=.3, Pilates=.35)
def load_of(a, maxhr):
    m = a["secs"] / 60
    if a["hr"]: f = min(a["hr"] / maxhr, 1.1); return round(m * f * f * 1.6, 1)
    return round(m * FACT.get(a["sport"], .6), 1)

def daily(acts, maxhr):
    d = {}
    for a in acts:
        x = d.setdefault(a["day"], dict(load=0, min=0, n=0)); x["load"] += load_of(a, maxhr); x["min"] += a["secs"] / 60; x["n"] += 1
    return d

def acwr(d, today, first):
    tot = lambda n: sum(d.get((today - timedelta(days=i)).isoformat(), {}).get("load", 0) for i in range(n))
    ac, ch = tot(7), tot(28) / 4
    if not first or (today - first).days < 13 or ch == 0: return dict(ratio=None, acute=round(ac), chronic=round(ch), status="Need ~2 weeks of data")
    r = ac / ch
    st = "Easing off" if r < .8 else "Sweet spot" if r <= 1.3 else "Ramping fast" if r <= 1.5 else "Big spike"
    return dict(ratio=round(r, 2), acute=round(ac), chronic=round(ch), status=st)

# ---------- insights ----------
PH = ["menstrual", "follicular", "ovulatory", "luteal"]
def phase_stats(days, d, chk, starts, dl):
    out = {p: dict(phase=p, days=0, load=0, e=[]) for p in PH}
    for day in days:
        p = phase_for(day, starts, dl)
        if not p: continue
        o = out[p["phase"]]; o["days"] += 1; o["load"] += d.get(day.isoformat(), {}).get("load", 0)
        c = chk.get(day.isoformat())
        if c: o["e"].append(c["energy"])
    return [dict(phase=p, days=o["days"], avg_load=round(o["load"] / o["days"]) if o["days"] else None,
                 avg_energy=round(statistics.mean(o["e"]), 1) if len(o["e"]) >= 3 else None, checkins=len(o["e"])) for p, o in out.items()]

def insights(ps):
    e = [p for p in ps if p["avg_energy"] is not None]; L = [p for p in ps if p["avg_load"] is not None and p["days"] >= 5]
    out = []
    if len(e) >= 2:
        hi, lo = max(e, key=lambda p: p["avg_energy"]), min(e, key=lambda p: p["avg_energy"])
        if hi["avg_energy"] - lo["avg_energy"] >= .4:
            out.append(f"Your energy peaks in your {hi['phase']} phase ({hi['avg_energy']}/5) and dips in {lo['phase']} ({lo['avg_energy']}/5).")
            lp = next((p for p in L if p["phase"] == lo["phase"]), None)
            if lp and L and lp["avg_load"] >= statistics.mean(p["avg_load"] for p in L):
                out.append(f"You train at or above your average during {lo['phase']}, your lowest-energy phase. Swapping one hard session for an easier one may feel better.")
            out.append(f"Try scheduling your toughest sessions in {hi['phase']}, when you tend to feel strongest.")
        else: out.append("Your energy looks steady across your cycle. Nice consistency!")
    else: out.append("Log 3+ check-ins in each phase to unlock your personal patterns.")
    return out

def today_tips(ph, ac, c):
    t = []
    if ph:
        t.append({"menstrual": "Many people feel lower energy now. Honour it: lighter movement or rest are both valid.",
                  "follicular": "Energy often climbs now. A good window to try harder or newer sessions if you feel good.",
                  "ovulatory": "Often peak energy. Joints can be a bit looser, so warm up well before power work.",
                  "luteal": "Recovery can feel slower and sleep lighter. Prioritise fuelling and sleep; steady sessions often feel best."}[ph["phase"]])
    if ac["ratio"] and ac["ratio"] > 1.3: t.append("Your load jumped recently. An easy day helps your body absorb the work.")
    if c and (c["energy"] <= 2 or c["sore"] >= 4): t.append("You flagged low energy or soreness today. Listen to that over any plan.")
    return t

# ---------- strava ----------
class SErr(Exception): pass
def tokens():
    t = kget("tok")
    if not t: raise SErr("Strava not connected")
    if t["expires_at"] < time.time() + 60:
        r = requests.post("https://www.strava.com/oauth/token", data=dict(client_id=CID, client_secret=SECRET, grant_type="refresh_token", refresh_token=t["refresh_token"]), timeout=20)
        if r.status_code != 200: raise SErr("Token refresh failed - reconnect Strava")
        j = r.json(); t.update(access_token=j["access_token"], refresh_token=j["refresh_token"], expires_at=j["expires_at"]); kset("tok", t)
    return t["access_token"]

def sget(path, **p):
    r = requests.get(API + path, headers={"Authorization": f"Bearer {tokens()}"}, params=p, timeout=30)
    if r.status_code == 429: raise SErr("Strava rate limit hit - try again in 15 minutes")
    if r.status_code != 200: raise SErr(f"Strava error {r.status_code}")
    return r.json()

def save_act(a):
    q("INSERT OR REPLACE INTO act VALUES(?,?,?,?,?,?,?,?)", (a["id"], a["start_date_local"][:10], a.get("name", "")[:120],
      a.get("sport_type") or a.get("type", ""), a.get("moving_time", 0), a.get("distance", 0), a.get("average_heartrate"), "strava"))

def sync():
    after = int(kget("last_sync", time.time() - 180 * 86400)) - 2 * 86400; n, page = 0, 1
    while page <= 10:
        batch = sget("/athlete/activities", after=after, per_page=100, page=page)
        for a in batch: save_act(a); n += 1
        if len(batch) < 100: break
        page += 1
    kset("last_sync", time.time()); return n

# ---------- demo data ----------
def make_demo(today):
    _tx.c = sqlite3.connect(DB)
    try: _make_demo(today); _tx.c.commit()
    finally: _tx.c.close(); _tx.c = None

def _make_demo(today):
    rnd = random.Random(7); wipe(); lens = [28, 29, 27, 30, 28]; starts = [today - timedelta(days=11)]
    for L in lens: starts.insert(0, starts[0] - timedelta(days=L))
    for s in starts: q("INSERT OR REPLACE INTO per VALUES(?,?)", (s.isoformat(), "demo"))
    pa = dict(menstrual=.35, follicular=.75, ovulatory=.8, luteal=.55); en = dict(menstrual=2.5, follicular=3.7, ovulatory=4.2, luteal=3.1)
    sports = ["Run", "Run", "Ride", "WeightTraining", "Yoga", "Walk"]; i = 0
    for k in range(150, -1, -1):
        d = today - timedelta(days=k); p = phase_for(d, starts)
        if not p: continue
        ph = p["phase"]
        if rnd.random() < pa[ph]:
            sp = rnd.choice(sports); i += 1
            q("INSERT INTO act VALUES(?,?,?,?,?,?,?,?)", (9_000_000_000 + i, d.isoformat(), f"{ph.title()} {sp.lower()}", sp,
              int(rnd.uniform(1500, 4200)), rnd.uniform(3000, 12000), rnd.uniform(128, 165) if sp in ("Run", "Ride") else None, "demo"))
        if k > 0 or rnd.random() < .5:
            if rnd.random() < .85:
                e = max(1, min(5, round(en[ph] + rnd.gauss(0, .6))))
                sym = (["cramps"] if ph == "menstrual" and rnd.random() < .6 else []) + (["bloating"] if ph == "luteal" and rnd.random() < .4 else [])
                q("INSERT OR REPLACE INTO chk VALUES(?,?,?,?,?,?,?)", (d.isoformat(), e, max(1, min(5, round(e + rnd.gauss(0, .7)))),
                  rnd.randint(1, 4), round(rnd.uniform(6, 8.5), 1), json.dumps(sym), "demo"))
    kset("mode", "demo")

# ---------- API ----------
def tod():
    try: return date.fromisoformat(request.args.get("today", ""))
    except ValueError: return date.today()

@app.get("/")
def index(): return send_from_directory("static", "index.html")

@app.get("/api/dashboard")
def dashboard():
    today = tod(); mode = kget("mode"); mh, dl = kget("max_hr", 190), kget("cycle_len", 28); phase_for.plen = kget("period_len", 5)
    base = dict(period_len=phase_for.plen, profile=kget("profile", {}), mode=mode, strava_ready=bool(CID and SECRET), max_hr=mh, cycle_len=dl)
    if not mode: return jsonify(base)
    since = (today - timedelta(days=200)).isoformat()
    acts = [dict(r) for r in q("SELECT * FROM act WHERE day>=? ORDER BY day DESC", (since,))]
    d = daily(acts, mh); chk = {r["day"]: dict(r) for r in q("SELECT * FROM chk WHERE day>=?", (since,))}
    starts = [date.fromisoformat(r["day"]) for r in q("SELECT day FROM per ORDER BY day")]
    first = min((date.fromisoformat(a["day"]) for a in acts), default=None)
    days = [today - timedelta(days=i) for i in range(55, -1, -1)]
    series = [dict(day=x.isoformat(), load=round(d.get(x.isoformat(), {}).get("load", 0)), phase=(phase_for(x, starts, dl) or {}).get("phase"),
                   energy=(chk.get(x.isoformat()) or {}).get("energy")) for x in days]
    ps = phase_stats([today - timedelta(days=i) for i in range(120)], d, chk, starts, dl)
    cur = phase_for(today, starts, dl); ac = acwr(d, today, first); tc = chk.get(today.isoformat())
    ins = insights(ps); notes = []
    if starts and (today - max(starts)).days > 45 and sum(v["load"] for v in d.values()) > 0:
        notes.append("It's been 45+ days since your last logged period. If cycles stop or become very irregular alongside heavy training, it can signal low energy availability. Worth chatting with a clinician.")
    wk = {}
    for k, v in d.items():
        m = date.fromisoformat(k); m -= timedelta(days=m.weekday()); w = wk.setdefault(m.isoformat(), dict(week=m.isoformat(), load=0, min=0)); w["load"] += v["load"]; w["min"] += v["min"]
    weeks = [dict(week=k, load=round(v["load"]), min=round(v["min"])) for k, v in sorted(wk.items())][-12:]
    return jsonify(**base, athlete=kget("athlete"), last_sync=kget("last_sync"), today=dict(phase=cur, acwr=ac, tips=today_tips(cur, ac, tc), checkin=tc),
                   series=series, weeks=weeks, phases=ps, insights=ins, notes=notes, periods=[s.isoformat() for s in starts][-8:],
                   recent=[dict(a, load=load_of(a, mh)) for a in acts[:8]])

@app.post("/api/demo")
def demo_on():
    if kget("mode") == "strava": return jsonify(error="Disconnect Strava first"), 400
    make_demo(tod()); return jsonify(ok=1)

@app.get("/auth/strava/login")
def login():
    if not (CID and SECRET): return "Set STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET first (see README).", 400
    session["st"] = secrets.token_urlsafe(16)
    return redirect("https://www.strava.com/oauth/authorize?" + requests.compat.urlencode(dict(client_id=CID, redirect_uri=REDIRECT,
                    response_type="code", approval_prompt="auto", scope="read,activity:read_all", state=session["st"])))

@app.get("/auth/strava/callback")
def callback():
    if request.args.get("state") != session.pop("st", None) or "error" in request.args: return redirect("/?err=denied")
    if "activity:read" not in request.args.get("scope", ""): return redirect("/?err=scope")
    r = requests.post("https://www.strava.com/oauth/token", data=dict(client_id=CID, client_secret=SECRET, code=request.args["code"], grant_type="authorization_code"), timeout=20)
    if r.status_code != 200: return redirect("/?err=token")
    j = r.json()
    if kget("mode") == "demo": wipe("demo")
    kset("tok", dict(access_token=j["access_token"], refresh_token=j["refresh_token"], expires_at=j["expires_at"]))
    kset("athlete", j.get("athlete", {}).get("firstname", "Athlete")); kset("mode", "strava")
    try: sync()
    except SErr: pass
    return redirect("/")

@app.post("/api/sync")
def do_sync():
    try: return jsonify(synced=sync())
    except SErr as e: return jsonify(error=str(e)), 400

@app.route("/webhook", methods=["GET", "POST"])
def webhook():
    if request.method == "GET":
        if request.args.get("hub.verify_token") == VERIFY: return jsonify({"hub.challenge": request.args.get("hub.challenge")})
        return "forbidden", 403
    e = request.get_json(silent=True) or {}
    try:
        if e.get("object_type") == "activity":
            if e.get("aspect_type") == "delete": q("DELETE FROM act WHERE id=?", (e["object_id"],))
            else: save_act(sget(f"/activities/{e['object_id']}"))
        elif e.get("object_type") == "athlete" and e.get("updates", {}).get("authorized") == "false":
            wipe(); [q("DELETE FROM kv WHERE k=?", (k,)) for k in ("tok", "mode", "athlete")]
    except (SErr, KeyError): pass
    return "ok"

@app.post("/api/checkin")
def checkin():
    j = request.get_json(force=True); cl = lambda v, lo, hi: max(lo, min(hi, int(v)))
    day = date.fromisoformat(j.get("day", tod().isoformat())).isoformat()
    sym = [s for s in j.get("sym", []) if s in ("cramps", "bloating", "headache", "fatigue", "low mood", "tender")]
    q("INSERT OR REPLACE INTO chk VALUES(?,?,?,?,?,?,?)", (day, cl(j["energy"], 1, 5), cl(j["mood"], 1, 5), cl(j["sore"], 1, 5),
      max(0, min(16, float(j.get("sleep", 7)))), json.dumps(sym), "demo" if kget("mode") == "demo" else "user")); return jsonify(ok=1)

@app.post("/api/period")
def period():
    day = date.fromisoformat(request.get_json(force=True)["day"]).isoformat()
    q("INSERT OR REPLACE INTO per VALUES(?,?)", (day, "demo" if kget("mode") == "demo" else "user")); return jsonify(ok=1)

@app.post("/api/settings")
def settings():
    j = request.get_json(force=True)
    if "max_hr" in j: kset("max_hr", max(140, min(220, int(j["max_hr"]))))
    if "cycle_len" in j: kset("cycle_len", max(21, min(40, int(j["cycle_len"]))))
    if "period_len" in j: kset("period_len", max(2, min(10, int(j["period_len"]))))
    return jsonify(ok=1)

@app.post("/api/reset")
def reset():
    wipe(); q("DELETE FROM kv"); return jsonify(ok=1)

@app.post("/api/start")
def start(): kget("mode") or kset("mode", "manual"); return jsonify(ok=1)

@app.post("/api/profile")
def profile():
    j = request.get_json(force=True); p = kget("profile", {})
    p.update({k: str(j[k])[:80] if k != "goals" else [str(g)[:30] for g in j[k]][:10] for k in ("name", "dob", "goals") if k in j})
    kset("profile", p); return jsonify(ok=1)

INGEST = os.environ.get("INGEST_TOKEN")
@app.post("/api/ingest")
def ingest():
    if not INGEST or request.headers.get("X-Token", request.args.get("token")) != INGEST: return jsonify(error="bad token"), 403
    return activity()

@app.post("/api/activity")
def activity():
    j = request.get_json(force=True); sp = j.get("sport", "Workout")
    day = date.fromisoformat(j.get("day") or tod().isoformat()).isoformat(); mins = max(1, min(600, float(j["mins"])))
    hr = float(j["hr"]) if j.get("hr") else None
    q("INSERT INTO act VALUES(?,?,?,?,?,?,?,?)", (int(time.time() * 1000), day, (j.get("name") or sp)[:120], sp if sp in FACT else "Workout", int(mins * 60), 0, hr, "user"))
    kget("mode") or kset("mode", "manual"); return jsonify(ok=1)

if __name__ == "__main__": app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5001)), debug=False)
