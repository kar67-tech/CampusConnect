# CampusConnect Authentication

Simple Flask app with SQLite-backed authentication using Flask-Login and Flask-SQLAlchemy.

## Setup
- Create and activate a virtual environment.
- Install dependencies: `pip install -r requirements.txt`.
- Run the app: `python app.py`.
 - Set optional environment variables for weather: `CAMPUS_LAT`, `CAMPUS_LON`.
 - Ensure `requests` is installed (included in requirements).
 - For campus news/weather APIs, add a `.env` file with `NEWSAPI_KEY` (if switching to NewsAPI) and `OPENWEATHER_KEY`.

## Usage
- Visit `http://127.0.0.1:5000`.
- Register a new account, then log in.
- Create or join study groups from the Dashboard.
- Group admins can edit or delete their groups.
- Logout via the navbar link when finished.

## Features
- Authentication (register/login/logout) with hashed passwords.
- Study groups with admin controls, join/leave, and member lists.
- Dashboard metrics, charts (Chart.js), and campus weather via Open-Meteo API.
- Campus news feed using a public placeholder API.
- RSS-based NJIT campus news and OpenWeatherMap weather for Newark on the dashboard.

## Study Helper (manual test checklist)

- Visit `/study-helper` while logged in.
- Submit a prompt (fill Prompt, optional Course/Topic) and click "Generate Study Plan".
- After submission the new entry should appear at the top of "Your Study Entries".
- Use the "Delete" button for an entry you own to remove it (confirm prompt).

## Deployment
- Install dependencies on the server: `pip install -r requirements.txt`.
- Set `FLASK_APP=app.py` and `FLASK_ENV=production`.
- Provide `.env` variables for `OPENWEATHER_KEY` (and `NEWSAPI_KEY` if used) and optional `CAMPUS_LAT` and `CAMPUS_LON`.
- Run with `flask run` or a production WSGI server (gunicorn/waitress).
