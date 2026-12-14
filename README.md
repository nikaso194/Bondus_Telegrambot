# Bondus Math – Telegram Mini App (Phase 1 MVP)

Personal maths learning for Grade 10–12 students, inside Telegram.

## What's inside

- **Bot** (`bot.py`): `/start` sends a button that opens the app. It also sets the blue menu button.
- **Mini App** (`templates/index.html`, `static/`): grade + goal, placement test, personal roadmap, lessons, practice with instant feedback, AI tutor, progress page. Khmer / English switch. Light and dark mode.
- **Backend** (`app.py`): Flask + SQLite. Checks Telegram login (`initData`), saves answers, works out mastery per topic and builds the roadmap.
- **Content** (`data/content.json`): 11 topics (Grades 10–12), lessons and 65 practice questions.

## How the roadmap works (simple rules)

- Mastery of a topic = % correct in the student's last 10 answers on that topic.
- Below 50% = needs work, 50–79% = learning, 80%+ = strong.
- Weak topics come first. If a topic needs an earlier topic (for example Derivatives needs Limits), the earlier one comes first.
- The roadmap updates after every answer.

## 1. Run it on your computer (browser test)

```
cd bondus
python -m venv venv
venv\Scripts\activate          (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env         (Mac/Linux: cp .env.example .env)
python app.py
```

Open http://localhost:5000. `DEV_MODE=1` lets you test without Telegram.

## 2. Open it inside Telegram

1. Create a bot with **@BotFather** (`/newbot`). Put the token in `.env` as `BOT_TOKEN`.
2. Get an HTTPS link to your computer:
   `ngrok http 5000` and copy the `https://...` link into `.env` as `WEBAPP_URL`.
3. Run the app and the bot in two terminals:
   `python app.py` and `python bot.py`
4. Open your bot in Telegram and send `/start`. Tap **Open Bondus**.
5. Optional: in BotFather, `/newapp` gives you a direct link like `t.me/yourbot/app`.

## 3. Turn on the AI tutor

Put a Gemini key in `.env` as `GEMINI_API_KEY`. Without a key, the tutor gives demo replies.
Each student gets `AI_DAILY_LIMIT` questions per day, to control cost. Usage is saved in the `ai_usage` table.

## 4. Add more questions

- Easy way: fill an Excel sheet like `tools/sample_questions.csv`, save as **CSV UTF-8**, then:
  ```
  python tools/import_questions.py my_questions.csv
  python tools/reload_content.py
  ```
- Or edit `data/content.json` directly, then run `python tools/reload_content.py`.
- Write maths between `$...$`, e.g. `$x^2 + 1$`.

## 5. Put it online (for real students)

- Host on Render / Railway / a VPS with HTTPS.
- Start command: `gunicorn app:app --bind 0.0.0.0:$PORT`
- Run `bot.py` as a second worker/service.
- Set `DEV_MODE=0` so only real Telegram users can log in.
- Update `WEBAPP_URL` to your real domain and restart the bot.

## Before launch

- Ask a maths teacher to check all lessons and questions, and to write the Khmer versions.
- Test on small Android phones (most students use them).
- Later (Phase 2+): weekly quizzes, teacher papers, past exams, voice, Telegram Stars payments.
