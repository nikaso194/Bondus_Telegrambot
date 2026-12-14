"""
Bondus - Telegram Mini App backend (Flask + SQLite)

Run:  python app.py
Then open the Mini App through your Telegram bot (see bot.py),
or open http://localhost:5000 in a browser when DEV_MODE=1.
"""
import hashlib
import hmac
import json
import os
import random
import sqlite3
import time
from datetime import date, timedelta
from urllib.parse import parse_qsl

import requests
from flask import Flask, g, jsonify, render_template, request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- settings
def load_env(path=os.path.join(BASE_DIR, ".env")):
    """Tiny .env loader, so you don't need extra packages."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env()

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
DEV_MODE = os.environ.get("DEV_MODE", "0") == "1"
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "bondus.db"))
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
AI_DAILY_LIMIT = int(os.environ.get("AI_DAILY_LIMIT", "20"))
CONTENT_FILE = os.path.join(BASE_DIR, "data", "content.json")

XP_CORRECT = 10
XP_WRONG = 2
MASTERY_WINDOW = 10  # mastery = % correct in the last 10 answers of a topic

app = Flask(__name__)


# ---------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    telegram_id   INTEGER PRIMARY KEY,
    first_name    TEXT,
    username      TEXT,
    grade         INTEGER,
    goal          TEXT,
    assessed      INTEGER DEFAULT 0,
    xp            INTEGER DEFAULT 0,
    streak        INTEGER DEFAULT 0,
    last_active   TEXT,
    created_at    REAL
);
CREATE TABLE IF NOT EXISTS topics (
    id        TEXT PRIMARY KEY,
    grade     INTEGER,
    ord       INTEGER,
    title_en  TEXT,
    title_km  TEXT,
    prereq    TEXT,
    lesson    TEXT          -- JSON
);
CREATE TABLE IF NOT EXISTS questions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id    TEXT,
    question    TEXT,
    choices     TEXT,       -- JSON list of 4 strings
    answer      INTEGER,    -- index 0-3
    explanation TEXT,
    difficulty  TEXT
);
CREATE TABLE IF NOT EXISTS attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER,
    question_id INTEGER,
    topic_id    TEXT,
    correct     INTEGER,
    source      TEXT,       -- 'assessment' or 'practice'
    created_at  REAL
);
CREATE TABLE IF NOT EXISTS ai_usage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER,
    day         TEXT,
    chars_in    INTEGER,
    chars_out   INTEGER,
    created_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_attempts_user_topic ON attempts(user_id, topic_id);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def load_content(db, force=False):
    """Load topics, lessons and questions from data/content.json."""
    has_topics = db.execute("SELECT COUNT(*) FROM topics").fetchone()[0]
    if has_topics and not force:
        return
    with open(CONTENT_FILE, encoding="utf-8") as f:
        content = json.load(f)
    db.execute("DELETE FROM topics")
    db.execute("DELETE FROM questions")
    for t in content["topics"]:
        db.execute(
            "INSERT INTO topics (id, grade, ord, title_en, title_km, prereq, lesson) "
            "VALUES (?,?,?,?,?,?,?)",
            (t["id"], t["grade"], t["order"], t["title_en"], t["title_km"],
             t.get("prereq"), json.dumps(t["lesson"], ensure_ascii=False)),
        )
        for q in t["questions"]:
            db.execute(
                "INSERT INTO questions (topic_id, question, choices, answer, explanation, difficulty) "
                "VALUES (?,?,?,?,?,?)",
                (t["id"], q["q"], json.dumps(q["choices"], ensure_ascii=False),
                 q["answer"], q["explanation"], q.get("difficulty", "medium")),
            )
    db.commit()


def init_db(force_content=False):
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    load_content(db, force=force_content)
    db.close()


# ---------------------------------------------------------------- Telegram login
def verify_init_data(init_data):
    """Check that initData really comes from Telegram (HMAC with the bot token).
    Returns the Telegram user dict, or None."""
    if not init_data or not BOT_TOKEN:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        return None
    if time.time() - int(pairs.get("auth_date", "0")) > 24 * 3600:
        return None  # too old
    try:
        return json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError:
        return None


def current_user_info():
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    tg_user = verify_init_data(init_data)
    if tg_user:
        return tg_user
    if DEV_MODE:  # browser testing without Telegram
        return {"id": 1, "first_name": "Test Student", "username": "test"}
    return None


def require_user():
    """Returns (user_row_or_None, tg_user) or raises a 401."""
    tg_user = current_user_info()
    if not tg_user:
        return None, None
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE telegram_id=?", (tg_user["id"],)).fetchone()
    return row, tg_user


def unauthorized():
    return jsonify({"error": "Please open Bondus from Telegram."}), 401


# ---------------------------------------------------------------- learning logic
def topic_mastery(db, user_id, topic_id):
    rows = db.execute(
        "SELECT correct FROM attempts WHERE user_id=? AND topic_id=? "
        "ORDER BY id DESC LIMIT ?",
        (user_id, topic_id, MASTERY_WINDOW),
    ).fetchall()
    if not rows:
        return None
    return round(100 * sum(r["correct"] for r in rows) / len(rows))


def status_of(score):
    if score is None:
        return "new"
    if score < 50:
        return "weak"
    if score < 80:
        return "learning"
    return "strong"


def build_roadmap(db, user):
    topics = db.execute(
        "SELECT * FROM topics WHERE grade=? ORDER BY ord", (user["grade"],)
    ).fetchall()
    items = []
    for t in topics:
        score = topic_mastery(db, user["telegram_id"], t["id"])
        items.append({
            "id": t["id"],
            "title_en": t["title_en"],
            "title_km": t["title_km"],
            "prereq": t["prereq"],
            "mastery": score,
            "status": status_of(score),
        })
    # Learning path: weak topics first, then 'learning', then untested,
    # keeping the curriculum order inside each group (prerequisites first).
    rank = {"weak": 0, "learning": 1, "new": 2, "strong": 3}
    by_id = {i["id"]: i for i in items}
    path = sorted(items, key=lambda i: (rank[i["status"]], [x["id"] for x in items].index(i["id"])))

    # If a topic's prerequisite is not yet strong, study the prerequisite first.
    ordered, seen = [], set()

    def add(item):
        if item["id"] in seen:
            return
        pre = by_id.get(item["prereq"]) if item["prereq"] else None
        if pre and pre["status"] in ("weak", "learning", "new"):
            add(pre)
        seen.add(item["id"])
        ordered.append(item)

    for i in path:
        add(i)

    next_id = next((i["id"] for i in ordered if i["status"] != "strong"), None)
    for i in ordered:
        i["next"] = i["id"] == next_id
    return ordered


def update_streak_and_xp(db, user, xp_gain):
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    streak = user["streak"] or 0
    if user["last_active"] == today:
        pass
    elif user["last_active"] == yesterday:
        streak += 1
    else:
        streak = 1
    db.execute(
        "UPDATE users SET xp = xp + ?, streak=?, last_active=? WHERE telegram_id=?",
        (xp_gain, streak, today, user["telegram_id"]),
    )


def public_question(q):
    """A question without the answer (safe to send to the phone)."""
    return {
        "id": q["id"],
        "topic_id": q["topic_id"],
        "question": q["question"],
        "choices": json.loads(q["choices"]),
        "difficulty": q["difficulty"],
    }


# ---------------------------------------------------------------- pages
@app.route("/")
def index():
    return render_template("index.html", dev_mode=DEV_MODE)


# ---------------------------------------------------------------- API
@app.get("/api/me")
def api_me():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"registered": False, "first_name": tg.get("first_name", "")})
    return jsonify({
        "registered": True,
        "first_name": user["first_name"],
        "grade": user["grade"],
        "goal": user["goal"],
        "assessed": bool(user["assessed"]),
        "xp": user["xp"],
        "streak": user["streak"],
    })


@app.post("/api/register")
def api_register():
    _user, tg = require_user()
    if not tg:
        return unauthorized()
    data = request.get_json(force=True)
    grade = int(data.get("grade", 0))
    if grade not in (10, 11, 12):
        return jsonify({"error": "Grade must be 10, 11 or 12"}), 400
    goal = (data.get("goal") or "")[:100]
    db = get_db()
    db.execute(
        "INSERT INTO users (telegram_id, first_name, username, grade, goal, created_at) "
        "VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(telegram_id) DO UPDATE SET grade=excluded.grade, goal=excluded.goal, assessed=0",
        (tg["id"], tg.get("first_name", ""), tg.get("username", ""), grade, goal, time.time()),
    )
    db.commit()
    return jsonify({"ok": True})


@app.get("/api/assessment")
def api_assessment():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    db = get_db()
    topics = db.execute("SELECT id FROM topics WHERE grade=? ORDER BY ord", (user["grade"],)).fetchall()
    per_topic = 3 if len(topics) <= 3 else 2
    questions = []
    for t in topics:
        qs = db.execute("SELECT * FROM questions WHERE topic_id=?", (t["id"],)).fetchall()
        easy = [q for q in qs if q["difficulty"] == "easy"]
        rest = [q for q in qs if q["difficulty"] != "easy"]
        random.shuffle(easy)
        random.shuffle(rest)
        picked = (easy[:1] + rest)[:per_topic]
        questions += [public_question(q) for q in picked]
    return jsonify({"questions": questions})


@app.post("/api/assessment")
def api_assessment_submit():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    answers = request.get_json(force=True).get("answers", [])
    db = get_db()
    correct_total = 0
    for a in answers:
        q = db.execute("SELECT * FROM questions WHERE id=?", (a.get("id"),)).fetchone()
        if not q:
            continue
        ok = int(a.get("choice", -1) == q["answer"])
        correct_total += ok
        db.execute(
            "INSERT INTO attempts (user_id, question_id, topic_id, correct, source, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (user["telegram_id"], q["id"], q["topic_id"], ok, "assessment", time.time()),
        )
    db.execute("UPDATE users SET assessed=1 WHERE telegram_id=?", (user["telegram_id"],))
    update_streak_and_xp(db, user, 20)
    db.commit()
    user = db.execute("SELECT * FROM users WHERE telegram_id=?", (user["telegram_id"],)).fetchone()
    return jsonify({
        "correct": correct_total,
        "total": len(answers),
        "roadmap": build_roadmap(db, user),
    })


@app.get("/api/roadmap")
def api_roadmap():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    return jsonify({"roadmap": build_roadmap(get_db(), user)})


@app.get("/api/topic/<topic_id>")
def api_topic(topic_id):
    user, tg = require_user()
    if not tg:
        return unauthorized()
    db = get_db()
    t = db.execute("SELECT * FROM topics WHERE id=?", (topic_id,)).fetchone()
    if not t:
        return jsonify({"error": "Topic not found"}), 404
    score = topic_mastery(db, user["telegram_id"], topic_id) if user else None
    return jsonify({
        "id": t["id"],
        "title_en": t["title_en"],
        "title_km": t["title_km"],
        "lesson": json.loads(t["lesson"]),
        "mastery": score,
        "status": status_of(score),
    })


@app.get("/api/practice/<topic_id>")
def api_practice(topic_id):
    """5 questions: the ones the student got wrong or never tried come first."""
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    db = get_db()
    qs = db.execute("SELECT * FROM questions WHERE topic_id=?", (topic_id,)).fetchall()
    last = {
        r["question_id"]: r["correct"]
        for r in db.execute(
            "SELECT question_id, correct FROM attempts WHERE user_id=? AND topic_id=? ORDER BY id",
            (user["telegram_id"], topic_id),
        )
    }

    def priority(q):
        if q["id"] not in last:
            return 1          # never tried
        return 0 if last[q["id"]] == 0 else 2   # wrong last time first, correct last

    qs = list(qs)
    random.shuffle(qs)
    qs.sort(key=priority)
    return jsonify({"questions": [public_question(q) for q in qs[:5]]})


@app.post("/api/answer")
def api_answer():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    data = request.get_json(force=True)
    db = get_db()
    q = db.execute("SELECT * FROM questions WHERE id=?", (data.get("id"),)).fetchone()
    if not q:
        return jsonify({"error": "Question not found"}), 404
    correct = int(data.get("choice", -1) == q["answer"])
    db.execute(
        "INSERT INTO attempts (user_id, question_id, topic_id, correct, source, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (user["telegram_id"], q["id"], q["topic_id"], correct, "practice", time.time()),
    )
    xp = XP_CORRECT if correct else XP_WRONG
    update_streak_and_xp(db, user, xp)
    db.commit()
    return jsonify({
        "correct": bool(correct),
        "answer": q["answer"],
        "explanation": q["explanation"],
        "xp": xp,
        "mastery": topic_mastery(db, user["telegram_id"], q["topic_id"]),
    })


@app.get("/api/progress")
def api_progress():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    db = get_db()
    uid = user["telegram_id"]
    totals = db.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(correct),0) AS ok FROM attempts WHERE user_id=?", (uid,)
    ).fetchone()
    week_ago = time.time() - 7 * 24 * 3600
    week = db.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(correct),0) AS ok FROM attempts "
        "WHERE user_id=? AND created_at>=?", (uid, week_ago)
    ).fetchone()
    return jsonify({
        "xp": user["xp"],
        "streak": user["streak"],
        "answered": totals["n"],
        "accuracy": round(100 * totals["ok"] / totals["n"]) if totals["n"] else 0,
        "week_answered": week["n"],
        "week_accuracy": round(100 * week["ok"] / week["n"]) if week["n"] else 0,
        "topics": build_roadmap(db, user),
    })


# ---------------------------------------------------------------- AI tutor
TUTOR_PROMPT = """You are the Bondus maths tutor for Cambodian high-school students (Grade 10-12).
Rules:
- Reply in the same language the student uses (Khmer or English).
- Help them LEARN. Give a hint or the first step first. Only show the full solution if they ask for it or are still stuck.
- Keep replies short and simple: max ~120 words, short steps.
- Write maths with LaTeX between $...$ (inline) or $$...$$ (own line).
- Only help with mathematics and studying. Politely refuse other topics.
- Be warm and encouraging."""


def ai_used_today(db, user_id):
    return db.execute(
        "SELECT COUNT(*) FROM ai_usage WHERE user_id=? AND day=?",
        (user_id, date.today().isoformat()),
    ).fetchone()[0]


@app.post("/api/ai")
def api_ai():
    user, tg = require_user()
    if not tg:
        return unauthorized()
    if not user:
        return jsonify({"error": "Register first"}), 400
    db = get_db()
    used = ai_used_today(db, user["telegram_id"])
    if used >= AI_DAILY_LIMIT:
        return jsonify({"reply": "You've used all your AI questions for today. Come back tomorrow! 🦉",
                        "left": 0})

    data = request.get_json(force=True)
    history = data.get("history", [])[-8:]   # last few messages only (saves cost)
    message = (data.get("message") or "").strip()[:1500]
    if not message:
        return jsonify({"error": "Empty message"}), 400

    # Extra context when the student asks about a specific question
    context = ""
    qid = data.get("question_id")
    if qid:
        q = db.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
        if q:
            choices = json.loads(q["choices"])
            context = (f"\n\nThe student is working on this question: {q['question']}\n"
                       f"Choices: {choices}\nCorrect answer: {choices[q['answer']]}\n"
                       f"Teacher explanation: {q['explanation']}\n"
                       "Do not just reveal the answer; guide them.")

    if not GEMINI_API_KEY:
        reply = ("(Demo mode: add GEMINI_API_KEY in .env to turn on the real AI tutor.) "
                 "Try this: write down what you know, then the first step. For example, "
                 "for $x^2-5x+6=0$, find two numbers that multiply to $6$ and add to $-5$.")
    else:
        contents = []
        for h in history:
            role = "model" if h.get("role") == "ai" else "user"
            contents.append({"role": role, "parts": [{"text": str(h.get("text", ""))[:1500]}]})
        contents.append({"role": "user", "parts": [{"text": message}]})
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                params={"key": GEMINI_API_KEY},
                json={
                    "system_instruction": {"parts": [{"text": TUTOR_PROMPT + context}]},
                    "contents": contents,
                    "generationConfig": {"temperature": 0.4, "maxOutputTokens": 800},
                },
                timeout=40,
            )
            r.raise_for_status()
            reply = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:  # keep the app working even if AI fails
            app.logger.warning("AI error: %s", e)
            return jsonify({"reply": "Sorry, the AI tutor is busy. Please try again in a minute.",
                            "left": AI_DAILY_LIMIT - used})

    db.execute(
        "INSERT INTO ai_usage (user_id, day, chars_in, chars_out, created_at) VALUES (?,?,?,?,?)",
        (user["telegram_id"], date.today().isoformat(), len(message) + len(context), len(reply), time.time()),
    )
    db.commit()
    return jsonify({"reply": reply, "left": AI_DAILY_LIMIT - used - 1})


# ---------------------------------------------------------------- start
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"Bondus running on http://localhost:{port}  (DEV_MODE={DEV_MODE})")
    app.run(host="0.0.0.0", port=port, debug=DEV_MODE)
