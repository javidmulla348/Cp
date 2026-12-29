"""Scholarship & Government Scheme Eligibility Checker (prototype). Run: python server.py"""
import base64, csv, hmac, io, json, os, secrets, sqlite3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "data.db")
PASSWORD = os.environ.get("ADMIN_PASSWORD") or secrets.token_hex(4)
CATS = ["General", "SC", "ST", "Category 1", "2A", "3A", "3B", "Minority"]
COURSES = ["PUC", "Diploma", "Engineering degree", "Other degree", "Postgraduate"]

def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c

def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS schemes(id INTEGER PRIMARY KEY, name TEXT, categories TEXT, max_income INTEGER,
          gender TEXT, courses TEXT, years TEXT, min_percentile REAL, karnataka INTEGER, documents TEXT, url TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY, created TEXT DEFAULT (datetime('now','localtime')),
          name TEXT, place TEXT, gender TEXT, category TEXT, income INTEGER, course TEXT, year INTEGER,
          percentile REAL, karnataka INTEGER, matched TEXT);
        CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY, created TEXT DEFAULT (datetime('now','localtime')),
          rating INTEGER, comment TEXT);
        """)
        if c.execute("SELECT COUNT(*) FROM schemes").fetchone()[0]:
            return
        docs = "Aadhaar, Income certificate, Previous marks card, College admission proof, Bank passbook"
        caste = docs + ", Caste certificate"
        higher = ",".join(COURSES)
        ssp, nsp = "https://ssp.postmatric.karnataka.gov.in", "https://scholarships.gov.in"
        rows = [
          ("SSP Post Matric - SC/ST (Social/Tribal Welfare)", "SC,ST", 250000, "", higher, "", 0, 1, caste, ssp,
           "Rules differ by department. Verify on SSP."),
          ("SSP Post Matric - Backward Classes Category 1", "Category 1", 250000, "", higher, "", 0, 1, caste, ssp, ""),
          ("SSP Post Matric - Backward Classes 2A/3A/3B", "2A,3A,3B", 100000, "", higher, "", 0, 1, caste, ssp, ""),
          ("SSP Post Matric - Minority", "Minority", 200000, "", higher, "", 0, 1, docs + ", Minority certificate", ssp, ""),
          ("PM-USP Central Sector Scholarship", "", 450000, "", "Engineering degree,Other degree", "1", 80, 0, docs, nsp,
           "Regular course, fresh applicants; percentile is within your Class 12 board and stream."),
          ("AICTE Pragati Scholarship for Girls", "", 800000, "Female", "Diploma,Engineering degree", "1,2", 0, 0, docs, nsp,
           "AICTE-approved college, not management quota, max two girls per family. Year 2 only for lateral entry."),
        ]
        c.executemany("INSERT INTO schemes(name,categories,max_income,gender,courses,years,min_percentile,karnataka,documents,url,note)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)

def evaluate(u, s):
    """Return the list of reasons a user does NOT meet a scheme (empty list = may be eligible)."""
    why = []
    split = lambda v: [x.strip() for x in (v or "").split(",") if x.strip()]
    if s["categories"] and u["category"] not in split(s["categories"]): why.append("Category does not match")
    if u["income"] > s["max_income"]: why.append("Family income above Rs. %d" % s["max_income"])
    if s["gender"] and u["gender"] != s["gender"]: why.append("Only for %s students" % s["gender"].lower())
    if s["courses"] and u["course"] not in split(s["courses"]): why.append("Course not covered")
    if s["years"] and str(u["year"]) not in split(s["years"]): why.append("Year of study not covered")
    if s["min_percentile"] and u["percentile"] <= s["min_percentile"]: why.append("Needs above %g percentile" % s["min_percentile"])
    if s["karnataka"] and not u["karnataka"]: why.append("Only for Karnataka residents")
    return why

def clean_user(d):
    u = dict(name=str(d.get("name", ""))[:40], place=str(d.get("place", ""))[:60], gender=d.get("gender"),
             category=d.get("category"), course=d.get("course"), income=int(d.get("income")),
             year=int(d.get("year")), percentile=float(d.get("percentile") or 0), karnataka=int(bool(d.get("karnataka"))))
    if (u["gender"] not in ("Female", "Male", "Other") or u["category"] not in CATS or u["course"] not in COURSES
            or not 0 <= u["income"] <= 100000000 or not 1 <= u["year"] <= 5 or not 0 <= u["percentile"] <= 100):
        raise ValueError("Please check the values entered")
    return u

class App(BaseHTTPRequestHandler):
    def send(self, body, code=200, kind="application/json", extra=None):
        if kind == "application/json": body = json.dumps(body)
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def admin(self):
        given = self.headers.get("Authorization", "")
        want = "Basic " + base64.b64encode(("admin:" + PASSWORD).encode()).decode()
        if hmac.compare_digest(given.encode(), want.encode()): return True
        self.send("Login required", 401, "text/plain", {"WWW-Authenticate": 'Basic realm="admin"'})
        return False

    def page(self, name):
        with open(os.path.join(HERE, name), encoding="utf-8") as f: self.send(f.read(), kind="text/html")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/": return self.page("index.html")
        if p not in ("/admin", "/api/admin", "/export.csv"): return self.send({"error": "Not found"}, 404)
        if not self.admin(): return
        if p == "/admin": return self.page("admin.html")
        with db() as c:
            rows = lambda q: [dict(r) for r in c.execute(q)]
            if p == "/api/admin":
                return self.send({"checks": rows("SELECT * FROM checks ORDER BY id DESC"),
                                  "feedback": rows("SELECT * FROM feedback ORDER BY id DESC"),
                                  "schemes": rows("SELECT * FROM schemes")})
            out = io.StringIO(); w = csv.writer(out)
            cur = c.execute("SELECT * FROM checks")
            w.writerow([d[0] for d in cur.description])
            safe = lambda v: "'" + v if isinstance(v, str) and v and v[0] in "=+-@\t\r" else v
            for r in cur: w.writerow([safe(v) for v in r])
        self.send(out.getvalue(), kind="text/csv", extra={"Content-Disposition": "attachment; filename=checks.csv"})

    def do_POST(self):
        try:
            # JSON only: blocks cross-site form posts
            if not self.headers.get("Content-Type", "").startswith("application/json"): raise ValueError("JSON required")
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= 10000: raise ValueError("Bad request size")
            d = json.loads(self.rfile.read(n))
            p = self.path
            if p == "/api/check":
                u = clean_user(d)
                with db() as c:
                    res = []
                    for s in c.execute("SELECT * FROM schemes"):
                        why = evaluate(u, s)
                        res.append(dict(name=s["name"], eligible=not why, why=why, documents=s["documents"], url=s["url"], note=s["note"]))
                    if d.get("consent"):
                        u["matched"] = "; ".join(r["name"] for r in res if r["eligible"])
                        c.execute("INSERT INTO checks(%s) VALUES(%s)" % (",".join(u), ",".join("?" * len(u))), list(u.values()))
                return self.send({"results": res, "saved": bool(d.get("consent"))})
            if p == "/api/feedback":
                r = int(d["rating"])
                if not 1 <= r <= 5: raise ValueError("Rating must be 1 to 5")
                with db() as c: c.execute("INSERT INTO feedback(rating,comment) VALUES(?,?)", (r, str(d.get("comment", ""))[:500]))
                return self.send({"ok": True})
            if p in ("/api/admin/add", "/api/admin/delete"):
                if not self.admin(): return
                with db() as c:
                    if p.endswith("delete"):
                        c.execute("DELETE FROM schemes WHERE id=?", (int(d["id"]),))
                    else:
                        url = str(d.get("url", ""))
                        if not d.get("name") or not url.startswith("https://"): raise ValueError("Name and https:// link required")
                        c.execute("INSERT INTO schemes(name,categories,max_income,gender,courses,years,min_percentile,karnataka,documents,url,note)"
                                  " VALUES(?,?,?,'','','',0,0,?,?,'')",
                                  (str(d["name"])[:100], str(d.get("categories", ""))[:100], int(d["max_income"]), str(d.get("documents", ""))[:300], url))
                return self.send({"ok": True})
            self.send({"error": "Not found"}, 404)
        except (ValueError, KeyError, TypeError, OverflowError, AttributeError) as e:
            self.send({"error": str(e)}, 400)

if __name__ == "__main__":
    init()
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", 8000))
    print("Open http://localhost:%d   Admin: http://localhost:%d/admin" % (port, port))
    print("Admin user: admin   password:", PASSWORD, flush=True)
    ThreadingHTTPServer((host, port), App).serve_forever()
