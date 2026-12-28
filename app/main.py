import os
import re
import json
import hmac
import hashlib
import ipaddress
import secrets
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import URLSafeSerializer, BadSignature
from pydantic import BaseModel, Field

DATA_PATH = Path(os.getenv("DATABASE_PATH", "/data/seedbox.sqlite3"))
STATIC_DIR = Path(__file__).parent / "static"
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
APP_SECRET = os.getenv("APP_SECRET", "")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() == "true"
ALLOW_REGISTRATION = os.getenv("ALLOW_REGISTRATION", "false").lower() == "true"
COOKIE_NAME = "seedbox_session"
SESSION_SECONDS = 60 * 60 * 24 * 14
serializer = URLSafeSerializer(APP_SECRET, salt="seedbox-session")

if len(APP_SECRET) < 32:
    raise RuntimeError("APP_SECRET must be at least 32 characters.")
if len(ADMIN_PASSWORD) < 12:
    raise RuntimeError("ADMIN_PASSWORD must be at least 12 characters.")

app = FastAPI(title="SEEDBOX", docs_url=None, redoc_url=None, openapi_url=None)
class BodySizeLimitMiddleware:
    """Reject oversized bodies while they are being received, even without Content-Length."""

    def __init__(self, app, default_limit: int, path_limits: dict):
        self.app = app
        self.default_limit = default_limit
        self.path_limits = path_limits

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = self.path_limits.get(scope["path"], self.default_limit)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        too_large = declared.isdigit() and int(declared) > limit
        body = bytearray()
        more = not too_large
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > limit:
                too_large = True
                break
        if too_large:
            response = JSONResponse({"detail": "Richiesta troppo grande"}, status_code=413,
                                    headers={"Connection": "close"})
            return await response(scope, receive, send)

        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)


app.add_middleware(BodySizeLimitMiddleware, default_limit=1024 * 1024,
                   path_limits={"/api/import": 25 * 1024 * 1024})


SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "img-src 'self' data: https: http:; "  # covers can be hosted anywhere
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    return response


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class RateLimiter:
    """In-memory sliding-window limiter (the app runs as a single process)."""

    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self.attempts: dict = {}
        self.lock = threading.Lock()

    def hit(self, key):
        """Count an attempt; raise 429 when the limit has already been reached."""
        now = time.monotonic()
        with self.lock:
            if len(self.attempts) > 10_000:
                self.attempts = {k: v for k, v in self.attempts.items() if v[-1] > now - self.window}
            recent = [t for t in self.attempts.get(key, []) if t > now - self.window]
            if len(recent) >= self.max_attempts:
                self.attempts[key] = recent
                retry_after = int(recent[0] + self.window - now) + 1
                raise HTTPException(429, "Troppi tentativi. Riprova più tardi.",
                                    headers={"Retry-After": str(retry_after)})
            recent.append(now)
            self.attempts[key] = recent

    def reset(self, key):
        with self.lock:
            self.attempts.pop(key, None)


# Per client and username, plus a wider cap per client across all usernames.
login_limiter = RateLimiter(max_attempts=10, window_seconds=15 * 60)
login_client_limiter = RateLimiter(max_attempts=50, window_seconds=15 * 60)
register_limiter = RateLimiter(max_attempts=10, window_seconds=60 * 60)


def client_ip(request: Request):
    # Behind a reverse proxy uvicorn fills this in from X-Forwarded-For,
    # but only for the proxies listed in FORWARDED_ALLOW_IPS.
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        # A single IPv6 user normally controls a whole /64, so count it as one client.
        return str(ipaddress.ip_network((int(address), 64), strict=False))
    return host


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db():
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def hash_password(password: str, salt: Optional[bytes] = None):
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return salt.hex() + "$" + derived.hex()


def verify_password(password: str, stored: str):
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        candidate = hash_password(password, bytes.fromhex(salt_hex)).split("$", 1)[1]
        return hmac.compare_digest(candidate, digest_hex)
    except Exception:
        return False


# Checked when the username does not exist, so both cases take the same time.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(16))


def init_db():
    with db() as conn:
        existing_users = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
        if existing_users and "CHECK (id = 1)" in existing_users["sql"]:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("ALTER TABLE users RENAME TO users_legacy")
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)")
            conn.execute("INSERT INTO users SELECT * FROM users_legacy")
            conn.execute("DROP TABLE users_legacy")
            conn.execute("PRAGMA foreign_keys=ON")
        existing_categories = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='categories'").fetchone()
        if existing_categories and "name TEXT NOT NULL COLLATE NOCASE UNIQUE" in existing_categories["sql"]:
            conn.execute("PRAGMA foreign_keys=OFF")
            old_category_columns = {row["name"] for row in conn.execute("PRAGMA table_info(categories)")}
            conn.execute("ALTER TABLE book_categories RENAME TO book_categories_legacy")
            conn.execute("ALTER TABLE categories RENAME TO categories_legacy")
            conn.execute("CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL DEFAULT 1, name TEXT NOT NULL COLLATE NOCASE, created_at TEXT NOT NULL, UNIQUE(user_id,name))")
            category_owner = "user_id" if "user_id" in old_category_columns else "1"
            conn.execute(f"INSERT INTO categories(id,user_id,name,created_at) SELECT id,{category_owner},name,created_at FROM categories_legacy")
            conn.execute("CREATE TABLE book_categories (book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE, PRIMARY KEY(book_id,category_id))")
            conn.execute("INSERT INTO book_categories SELECT * FROM book_categories_legacy")
            conn.execute("DROP TABLE book_categories_legacy")
            conn.execute("DROP TABLE categories_legacy")
            conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            name TEXT NOT NULL COLLATE NOCASE,
            created_at TEXT NOT NULL,
            UNIQUE(user_id,name)
        );
        CREATE TABLE IF NOT EXISTS books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            item_type TEXT NOT NULL DEFAULT 'book' CHECK(item_type IN ('book','article')),
            title TEXT NOT NULL,
            author TEXT DEFAULT '',
            url TEXT DEFAULT '',
            source TEXT DEFAULT '',
            isbn TEXT DEFAULT '',
            publisher TEXT DEFAULT '',
            publication_year TEXT DEFAULT '',
            cover_url TEXT DEFAULT '',
            why_interested TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'inbox'
                CHECK(status IN ('inbox','to_read','library','discarded')),
            priority TEXT DEFAULT '',
            completed_at TEXT DEFAULT '',
            rating INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS book_categories (
            book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            PRIMARY KEY(book_id, category_id)
        );
        CREATE TABLE IF NOT EXISTS recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            suggested_by TEXT DEFAULT '',
            context TEXT DEFAULT '',
            why_recommended TEXT DEFAULT '',
            received_at TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_books_status ON books(status);
        CREATE INDEX IF NOT EXISTS idx_recommendations_book ON recommendations(book_id);
        """)
        # Migrate existing databases without changing any saved books.
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(books)")}
        if "user_id" not in columns:
            conn.execute("ALTER TABLE books ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        category_columns = {row["name"] for row in conn.execute("PRAGMA table_info(categories)")}
        if "user_id" not in category_columns:
            conn.execute("ALTER TABLE categories ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        if "item_type" not in columns:
            conn.execute("ALTER TABLE books ADD COLUMN item_type TEXT NOT NULL DEFAULT 'book'")
        if "url" not in columns:
            conn.execute("ALTER TABLE books ADD COLUMN url TEXT DEFAULT ''")
        if "source" not in columns:
            conn.execute("ALTER TABLE books ADD COLUMN source TEXT DEFAULT ''")
        user = conn.execute("SELECT id FROM users WHERE id=1").fetchone()
        if not user:
            conn.execute(
                "INSERT INTO users(id, username, password_hash, created_at) VALUES(1,?,?,?)",
                (ADMIN_USERNAME, hash_password(ADMIN_PASSWORD), now_iso())
            )
        # Seed useful starting categories only on an empty category table.
        user = conn.execute("SELECT id FROM users WHERE id=1").fetchone()
        count = conn.execute("SELECT COUNT(*) AS n FROM categories WHERE user_id=?", (user["id"],)).fetchone()["n"]
        if count == 0:
            for name in ["Narrativa", "Saggistica", "Psicologia", "Bioinformatica", "Scienza",
                         "Tecnologia", "Biologia", "Economia"]:
                conn.execute("INSERT OR IGNORE INTO categories(user_id,name,created_at) VALUES(?,?,?)",
                             (user["id"], name, now_iso()))


@app.on_event("startup")
def startup():
    init_db()


def session_hash(session_id: str):
    # Only the hash is stored, so a leaked backup does not contain usable sessions.
    return hashlib.sha256(session_id.encode()).hexdigest()


def start_session(response: Response, user_id: int):
    session_id = secrets.token_urlsafe(32)
    now = int(time.time())
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
                     (session_hash(session_id), user_id, now + SESSION_SECONDS))
    response.set_cookie(
        COOKIE_NAME, serializer.dumps({"sid": session_id}), httponly=True, secure=COOKIE_SECURE,
        samesite="lax", max_age=SESSION_SECONDS, path="/"
    )


def current_user(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Autenticazione richiesta")
    try:
        payload = serializer.loads(token)
        session_id = payload.get("sid")
        if not isinstance(session_id, str):
            raise ValueError()
        token_hash = session_hash(session_id)
        with db() as conn:
            account = conn.execute("""SELECT u.id,u.username FROM sessions s JOIN users u ON u.id=s.user_id
                                      WHERE s.token_hash=? AND s.expires_at>?""",
                                   (token_hash, int(time.time()))).fetchone()
        if not account:
            raise ValueError()
    except (BadSignature, ValueError, AttributeError):
        raise HTTPException(status_code=401, detail="Sessione non valida")
    return {"uid": account["id"], "username": account["username"], "session": token_hash}


def clean_text(value, limit=5000):
    if value is None:
        return ""
    return str(value).strip()[:limit]


class LoginInput(BaseModel):
    username: str
    password: str


class RegisterInput(BaseModel):
    username: str = Field(min_length=3, max_length=40)
    password: str = Field(max_length=200)


class RecommendationInput(BaseModel):
    suggested_by: str = ""
    context: str = ""
    why_recommended: str = ""
    received_at: str = ""


class BookInput(BaseModel):
    item_type: str = "book"
    title: str = Field(min_length=1, max_length=500)
    author: str = ""
    url: str = ""
    source: str = ""
    isbn: str = ""
    publisher: str = ""
    publication_year: str = ""
    cover_url: str = ""
    why_interested: str = ""
    notes: str = ""
    status: str = "inbox"
    priority: str = ""
    completed_at: str = ""
    rating: Optional[int] = None
    category_ids: list[int] = []
    recommendations: list[RecommendationInput] = []


class CategoryInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def book_dict(conn, book_id, user_id):
    row = conn.execute("SELECT * FROM books WHERE id=? AND user_id=?", (book_id, user_id)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["categories"] = [dict(r) for r in conn.execute(
        """SELECT c.id,c.name FROM categories c
           JOIN book_categories bc ON bc.category_id=c.id
           WHERE bc.book_id=? ORDER BY c.name COLLATE NOCASE""", (book_id,)
    ).fetchall()]
    item["recommendations"] = [dict(r) for r in conn.execute(
        """SELECT id,suggested_by,context,why_recommended,received_at,created_at
           FROM recommendations WHERE book_id=? ORDER BY id DESC""", (book_id,)
    ).fetchall()]
    return item


def save_categories(conn, book_id, category_ids, user_id):
    conn.execute("DELETE FROM book_categories WHERE book_id=?", (book_id,))
    for cid in set(category_ids or []):
        exists = conn.execute("SELECT id FROM categories WHERE id=? AND user_id=?", (cid, user_id)).fetchone()
        if exists:
            conn.execute("INSERT OR IGNORE INTO book_categories(book_id,category_id) VALUES(?,?)",
                         (book_id, cid))


def add_recommendations(conn, book_id, recommendations):
    for rec in recommendations or []:
        values = (
            book_id, clean_text(rec.suggested_by, 300), clean_text(rec.context, 300),
            clean_text(rec.why_recommended), clean_text(rec.received_at, 100), now_iso()
        )
        if any(values[1:5]):
            conn.execute("""INSERT INTO recommendations
                (book_id,suggested_by,context,why_recommended,received_at,created_at)
                VALUES(?,?,?,?,?,?)""", values)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/inbox", include_in_schema=False)
@app.get("/to-read", include_in_schema=False)
@app.get("/library", include_in_schema=False)
@app.get("/discarded", include_in_schema=False)
def section_page():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
def public_config():
    return {"registration_enabled": ALLOW_REGISTRATION}


@app.post("/api/login")
def login(data: LoginInput, request: Request, response: Response):
    ip = client_ip(request)
    attempt_key = (ip, data.username.strip().lower()[:100])
    # Counted before checking the password, so parallel requests cannot slip through.
    login_client_limiter.hit(ip)
    login_limiter.hit(attempt_key)
    with db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (data.username.strip(),)).fetchone()
    password_ok = verify_password(data.password, user["password_hash"] if user else DUMMY_PASSWORD_HASH)
    if not user or not password_ok:
        raise HTTPException(status_code=401, detail="Credenziali non corrette")
    login_limiter.reset(attempt_key)
    start_session(response, user["id"])
    return {"ok": True, "username": user["username"]}


@app.post("/api/register")
def register(data: RegisterInput, request: Request, response: Response):
    if not ALLOW_REGISTRATION:
        raise HTTPException(403, "La registrazione è disattivata")
    # A taken username has to be reported, so limit how many can be tried.
    register_limiter.hit(client_ip(request))
    username = clean_text(data.username, 40)
    if len(data.password) < 12:
        raise HTTPException(400, "La password deve contenere almeno 12 caratteri.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", username):
        raise HTTPException(400, "Username: usa 3-40 caratteri tra lettere, numeri, punto, trattino e underscore")
    try:
        with db() as conn:
            cur = conn.execute("""INSERT INTO users(username,password_hash,created_at) SELECT ?,?,?
                                  WHERE NOT EXISTS (SELECT 1 FROM users WHERE username=? COLLATE NOCASE)""",
                               (username, hash_password(data.password), now_iso(), username))
            if not cur.rowcount:
                raise HTTPException(409, "Username già utilizzato")
            uid = cur.lastrowid
            for name in ["Narrativa", "Saggistica", "Psicologia", "Scienza", "Tecnologia"]:
                conn.execute("INSERT OR IGNORE INTO categories(user_id,name,created_at) VALUES(?,?,?)", (uid,name,now_iso()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Username già utilizzato")
    start_session(response, uid)
    return {"ok": True, "username": username}


@app.post("/api/logout")
def logout(response: Response, user=Depends(current_user)):
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (user["session"],))
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=COOKIE_SECURE, samesite="lax")
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return {"username": user["username"]}


@app.get("/api/lookup")
def lookup_book(q: str, user=Depends(current_user)):
    """Search Open Library for optional bibliographic metadata."""
    query = clean_text(q, 200)
    if not query:
        raise HTTPException(400, "Inserisci un titolo o un ISBN")
    url = "https://openlibrary.org/search.json?" + urllib.parse.urlencode({
        "q": query,
        "fields": "title,author_name,isbn,publisher,first_publish_year,cover_i",
        "limit": 8
    })
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SeedboxPersonalLibrary/1.0"})
        with urllib.request.urlopen(req, timeout=7) as response:
            payload = json.loads(response.read().decode("utf-8"))
        results = []
        for doc in payload.get("docs", []):
            cover = doc.get("cover_i")
            isbns = doc.get("isbn") or []
            publishers = doc.get("publisher") or []
            authors = doc.get("author_name") or []
            results.append({
                "title": doc.get("title", ""),
                "author": ", ".join(authors[:3]),
                "isbn": isbns[0] if isbns else "",
                "publisher": publishers[0] if publishers else "",
                "publication_year": str(doc.get("first_publish_year", "")),
                "cover_url": f"https://covers.openlibrary.org/b/id/{cover}-L.jpg" if cover else ""
            })
        return results
    except Exception:
        raise HTTPException(502, "Catalogo non raggiungibile. Puoi comunque inserire il libro manualmente.")


@app.get("/api/categories")
def get_categories(user=Depends(current_user)):
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM categories WHERE user_id=? ORDER BY name COLLATE NOCASE", (user["uid"],))]


@app.post("/api/categories")
def create_category(data: CategoryInput, user=Depends(current_user)):
    name = clean_text(data.name, 80)
    if not name:
        raise HTTPException(400, "Il nome è obbligatorio")
    try:
        with db() as conn:
            cur = conn.execute("INSERT INTO categories(user_id,name,created_at) VALUES(?,?,?)", (user["uid"], name, now_iso()))
            return {"id": cur.lastrowid, "name": name}
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Categoria già presente")


@app.put("/api/categories/{category_id}")
def update_category(category_id: int, data: CategoryInput, user=Depends(current_user)):
    try:
        with db() as conn:
            cur = conn.execute("UPDATE categories SET name=? WHERE id=? AND user_id=?",
                               (clean_text(data.name, 80), category_id, user["uid"]))
            if not cur.rowcount:
                raise HTTPException(404, "Categoria non trovata")
            return {"ok": True}
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Categoria già presente")


@app.delete("/api/categories/{category_id}")
def delete_category(category_id: int, user=Depends(current_user)):
    with db() as conn:
        cur = conn.execute("DELETE FROM categories WHERE id=? AND user_id=?", (category_id, user["uid"]))
        if not cur.rowcount:
            raise HTTPException(404, "Categoria non trovata")
    return {"ok": True}


@app.get("/api/books")
def list_books(status: str = "", q: str = "", category_id: int = 0,
               item_type: str = "", user=Depends(current_user)):
    allowed = {"", "inbox", "to_read", "library", "discarded"}
    if status not in allowed:
        raise HTTPException(400, "Stato non valido")
    if item_type not in {"", "book", "article"}:
        raise HTTPException(400, "Tipo di contenuto non valido")
    sql = "SELECT DISTINCT b.id FROM books b"
    args = [user["uid"]]
    if category_id:
        sql += " JOIN book_categories bc ON bc.book_id=b.id"
    sql += " WHERE b.user_id=?"
    if status:
        sql += " AND b.status=?"
        args.append(status)
    if item_type:
        sql += " AND b.item_type=?"
        args.append(item_type)
    if category_id:
        sql += " AND bc.category_id=?"
        args.append(category_id)
    if q.strip():
        term = "%" + q.strip()[:200] + "%"
        sql += """ AND (b.title LIKE ? OR b.author LIKE ? OR b.isbn LIKE ? OR b.url LIKE ? OR b.source LIKE ?
                  OR b.why_interested LIKE ? OR EXISTS
                  (SELECT 1 FROM recommendations r WHERE r.book_id=b.id
                   AND (r.suggested_by LIKE ? OR r.context LIKE ? OR r.why_recommended LIKE ?)))"""
        args.extend([term] * 9)
    sql += " ORDER BY b.updated_at DESC"
    with db() as conn:
        ids = [r["id"] for r in conn.execute(sql, args).fetchall()]
        return [book_dict(conn, bid, user["uid"]) for bid in ids]


@app.post("/api/books")
def create_book(data: BookInput, user=Depends(current_user)):
    status = data.status if data.status in {"inbox","to_read","library","discarded"} else "inbox"
    item_type = data.item_type if data.item_type in {"book", "article"} else "book"
    timestamp = now_iso()
    with db() as conn:
        cur = conn.execute("""INSERT INTO books
            (user_id,item_type,title,author,url,source,isbn,publisher,publication_year,cover_url,why_interested,notes,
             status,priority,completed_at,rating,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (user["uid"], item_type, clean_text(data.title,500), clean_text(data.author,300), clean_text(data.url,2000),
             clean_text(data.source,300), clean_text(data.isbn,40),
             clean_text(data.publisher,300), clean_text(data.publication_year,30),
             clean_text(data.cover_url,1000), clean_text(data.why_interested),
             clean_text(data.notes), status, clean_text(data.priority,20),
             clean_text(data.completed_at,30), data.rating, timestamp, timestamp))
        bid = cur.lastrowid
        save_categories(conn, bid, data.category_ids, user["uid"])
        add_recommendations(conn, bid, data.recommendations)
        return book_dict(conn, bid, user["uid"])


@app.get("/api/books/{book_id}")
def get_book(book_id: int, user=Depends(current_user)):
    with db() as conn:
        result = book_dict(conn, book_id, user["uid"])
        if not result:
            raise HTTPException(404, "Libro non trovato")
        return result


@app.put("/api/books/{book_id}")
def update_book(book_id: int, data: BookInput, user=Depends(current_user)):
    if data.status not in {"inbox","to_read","library","discarded"}:
        raise HTTPException(400, "Stato non valido")
    with db() as conn:
        exists = conn.execute("SELECT id FROM books WHERE id=? AND user_id=?", (book_id, user["uid"])).fetchone()
        if not exists:
            raise HTTPException(404, "Libro non trovato")
        item_type = data.item_type if data.item_type in {"book", "article"} else "book"
        conn.execute("""UPDATE books SET item_type=?,title=?,author=?,url=?,source=?,isbn=?,publisher=?,publication_year=?,
            cover_url=?,why_interested=?,notes=?,status=?,priority=?,completed_at=?,rating=?,updated_at=?
            WHERE id=? AND user_id=?""",
            (item_type, clean_text(data.title,500), clean_text(data.author,300), clean_text(data.url,2000),
             clean_text(data.source,300), clean_text(data.isbn,40),
             clean_text(data.publisher,300), clean_text(data.publication_year,30),
             clean_text(data.cover_url,1000), clean_text(data.why_interested),
             clean_text(data.notes), data.status, clean_text(data.priority,20),
             clean_text(data.completed_at,30), data.rating, now_iso(), book_id, user["uid"]))
        save_categories(conn, book_id, data.category_ids, user["uid"])
        # Existing recommendations are preserved. New ones are appended separately.
        return book_dict(conn, book_id, user["uid"])


@app.post("/api/books/{book_id}/recommendations")
def create_recommendation(book_id: int, data: RecommendationInput, user=Depends(current_user)):
    with db() as conn:
        if not conn.execute("SELECT id FROM books WHERE id=? AND user_id=?", (book_id, user["uid"])).fetchone():
            raise HTTPException(404, "Libro non trovato")
        values = (book_id, clean_text(data.suggested_by,300), clean_text(data.context,300),
                  clean_text(data.why_recommended), clean_text(data.received_at,100), now_iso())
        cur = conn.execute("""INSERT INTO recommendations
            (book_id,suggested_by,context,why_recommended,received_at,created_at)
            VALUES(?,?,?,?,?,?)""", values)
        return {"id": cur.lastrowid}


@app.delete("/api/recommendations/{recommendation_id}")
def delete_recommendation(recommendation_id: int, user=Depends(current_user)):
    with db() as conn:
        cur = conn.execute("DELETE FROM recommendations WHERE id=? AND book_id IN (SELECT id FROM books WHERE user_id=?)", (recommendation_id, user["uid"]))
        if not cur.rowcount:
            raise HTTPException(404, "Suggerimento non trovato")
    return {"ok": True}


@app.delete("/api/books/{book_id}")
def delete_book(book_id: int, user=Depends(current_user)):
    with db() as conn:
        cur = conn.execute("DELETE FROM books WHERE id=? AND user_id=?", (book_id, user["uid"]))
        if not cur.rowcount:
            raise HTTPException(404, "Libro non trovato")
    return {"ok": True}


@app.get("/api/export")
def export_data(user=Depends(current_user)):
    with db() as conn:
        books = [book_dict(conn, r["id"], user["uid"]) for r in conn.execute("SELECT id FROM books WHERE user_id=? ORDER BY id", (user["uid"],))]
        categories = [dict(r) for r in conn.execute("SELECT * FROM categories WHERE user_id=? ORDER BY id", (user["uid"],))]
    payload = {"format": "seedbox-export-v1", "exported_at": now_iso(),
               "books": books, "categories": categories}
    return JSONResponse(payload, headers={"Content-Disposition": 'attachment; filename="seedbox-export.json"'})


@app.post("/api/import")
async def import_data(request: Request, user=Depends(current_user)):
    try:
        payload = await request.json()
        if payload.get("format") not in {"seedbox-export-v1", "my-books-export-v1"}:
            raise ValueError("Formato non riconosciuto")
        cats = payload.get("categories", [])
        books = payload.get("books", [])
        if len(books) > 10000 or len(cats) > 1000:
            raise ValueError("File troppo grande")
        with db() as conn:
            cat_map = {}
            for c in cats:
                name = clean_text(c.get("name"), 80)
                if name:
                    conn.execute("INSERT OR IGNORE INTO categories(user_id,name,created_at) VALUES(?,?,?)",
                                 (user["uid"], name, now_iso()))
                    row = conn.execute("SELECT id FROM categories WHERE user_id=? AND name=? COLLATE NOCASE", (user["uid"], name)).fetchone()
                    cat_map[c.get("id")] = row["id"]
            imported = 0
            for b in books:
                title = clean_text(b.get("title"), 500)
                if not title:
                    continue
                status = b.get("status", "inbox")
                if status not in {"inbox","to_read","library","discarded"}:
                    status = "inbox"
                item_type = b.get("item_type", "book")
                if item_type not in {"book", "article"}:
                    item_type = "book"
                cur = conn.execute("""INSERT INTO books
                    (user_id,item_type,title,author,url,source,isbn,publisher,publication_year,cover_url,why_interested,notes,
                     status,priority,completed_at,rating,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (user["uid"], item_type, title, clean_text(b.get("author"),300), clean_text(b.get("url"),2000),
                     clean_text(b.get("source"),300), clean_text(b.get("isbn"),40),
                     clean_text(b.get("publisher"),300), clean_text(b.get("publication_year"),30),
                     clean_text(b.get("cover_url"),1000), clean_text(b.get("why_interested")),
                     clean_text(b.get("notes")), status, clean_text(b.get("priority"),20),
                     clean_text(b.get("completed_at"),30), b.get("rating"), now_iso(), now_iso()))
                bid = cur.lastrowid
                for c in b.get("categories", []):
                    cid = cat_map.get(c.get("id"))
                    if cid:
                        conn.execute("INSERT OR IGNORE INTO book_categories(book_id,category_id) VALUES(?,?)", (bid,cid))
                for rec in b.get("recommendations", []):
                    conn.execute("""INSERT INTO recommendations
                        (book_id,suggested_by,context,why_recommended,received_at,created_at)
                        VALUES(?,?,?,?,?,?)""",
                        (bid, clean_text(rec.get("suggested_by"),300), clean_text(rec.get("context"),300),
                         clean_text(rec.get("why_recommended")), clean_text(rec.get("received_at"),100), now_iso()))
                imported += 1
        return {"ok": True, "imported": imported}
    except Exception as exc:
        raise HTTPException(400, f"Importazione non riuscita: {str(exc)[:180]}")


@app.get("/api/backup")
def download_backup(user=Depends(current_user)):
    if user["uid"] != 1:
        raise HTTPException(403, "Il backup completo è disponibile solo per l'account principale")
    # Manual downloads must not push the automatic daily backups out of the retention window.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory(prefix="seedbox-") as folder:
        target = Path(folder) / "backup.sqlite3"
        source = sqlite3.connect(DATA_PATH)
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
            source.close()
        copy = target.open("rb")
    # The file is already deleted: only this handle keeps it alive, so nothing is left
    # on disk whatever happens to the download.

    def chunks():
        with copy:
            while chunk := copy.read(1024 * 1024):
                yield chunk

    return StreamingResponse(chunks(), media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="seedbox-{stamp}.sqlite3"',
        "Content-Length": str(os.fstat(copy.fileno()).st_size),
    })
