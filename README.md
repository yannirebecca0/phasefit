# PhaseFit
**Track: Women's Health & Wellness** · InnovateHER

**Live:** https://yannirebecca0.pythonanywhere.com

![PhaseFit dashboard](screenshot.png)

A cycle-aware training dashboard. Log workouts, periods and 10-second daily check-ins, and see how training load lines up with your cycle phase, energy and symptoms on an interactive body scan.

## Run it
```bash
pip install -r requirements.txt
python app.py          # http://localhost:5001
```
Click **Try demo data** to explore, or **Start with my own data** to begin logging.

## Features
- **Body scan:** tap Mind, Sleep, Heart, Gut, Cycle or Muscles to see today's status.
- **Today's score:** combines energy, mood, sleep, recovery, training balance and cycle tracking.
- **Logging:** daily check-ins, period starts and workouts. Load is estimated from heart rate, or from sport and duration.
- **Insights:** your own patterns by phase, plus weekly volume and a flag for sudden load spikes.
- **Profile:** name, birthday and goals, saved in the database.
- **Settings:** period length (2–10 days), fallback cycle length (21–40 days; your real average is used once 2+ periods are logged) and max heart rate.

## Live workouts from Apple Watch (free)
The app accepts workouts at `POST /api/ingest`, protected by a token.
1. Deploy the app (below) and set `INGEST_TOKEN` to a long random string (on PythonAnywhere, in the WSGI file).
2. On iPhone, open **Shortcuts → Automation → New → Workout ends**, choose *Run Immediately*.
3. Add **Find Health Samples** (Workouts, latest 1), then **Get Contents of URL**:
   - URL: `https://YOUR-APP/api/ingest?token=YOUR_TOKEN`
   - Method: POST, Request Body: JSON
   - Fields: `sport` (e.g. Run), `mins` (workout duration in minutes), `hr` (optional avg heart rate)

Any other tool that can send a web request, such as Zapier, IFTTT or a Garmin/Fitbit export script, can post the same JSON.

## Deploy (PythonAnywhere, free, data persists)
1. Upload `app.py` and `requirements.txt` to `~/phasefit`, and `static/index.html` to `~/phasefit/static`.
2. In a Bash console: `pip install --user -r ~/phasefit/requirements.txt`
3. **Web → Add a new web app → Manual configuration → Python 3.12.** Set Source code and Working directory to `/home/YOURNAME/phasefit`.
4. Replace the WSGI configuration file with:
   ```python
   import sys, os
   sys.path.insert(0, "/home/YOURNAME/phasefit")
   os.environ["SECRET_KEY"] = "any-long-random-text"
   os.environ["INGEST_TOKEN"] = "another-long-random-text"
   from app import app as application
   ```
5. Click **Reload**. To update later, re-upload the changed files and click **Reload** again.

**Alternative: Render.** `render.yaml` and `Procfile` are included: **New → Blueprint** on render.com. Its free disk resets on every redeploy, so data does not persist.

## Optional: Strava
The Strava connector is still built in. Set `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET` and `STRAVA_REDIRECT_URI` and the Connect/Sync buttons appear. Strava's API now requires a paid plan, so it is off by default.

## Devpost description (draft)
**Problem.** Most training apps ignore the menstrual cycle, so women get one-size-fits-all plans and often blame themselves for "off" days.
**Why it matters.** Cycle phase affects energy, recovery, sleep and injury risk for many women, yet it is rarely tracked alongside training. Research on women in sport is still limited, so personal data matters.
**How it works.** Workouts are logged manually or arrive automatically through a token-protected webhook (e.g. an Apple Watch Shortcut). Load is estimated from heart rate or sport and duration. The app compares the last 7 days with the 4-week average to flag sudden spikes, estimates cycle phase from logged period starts, and learns each user's own patterns from 10-second check-ins. It then gives gentle, non-medical suggestions, and raises awareness of missed periods combined with heavy training, a possible sign of low energy availability.
**Tech.** Python, Flask, SQLite, Gunicorn; vanilla JS with hand-built SVG body scan and charts. No tracking; data stays with the user.
**Challenges.** Fitness APIs are increasingly paywalled, so the app takes a source-agnostic webhook instead of depending on one vendor. Cycle phases are only estimates, so wording stays gentle ("may") and the user's own check-ins outweigh generic rules.
**Next.** Multi-user accounts, wearable sleep/HRV data, symptom export for doctors, push reminders, validation with sports scientists.

## Acknowledgments
Built with assistance from Claude (Anthropic). Libraries: Flask, Requests, Gunicorn. Fonts: Fraunces, Plus Jakarta Sans (Google Fonts). Not medical advice.
