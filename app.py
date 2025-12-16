from flask import (
    Flask,
    render_template,
    redirect,
    url_for,
    request,
    flash,
    abort,
    Blueprint,
    session,
)
from flask import current_app
import click
from flask_login import LoginManager, login_required, current_user, logout_user
from models import db, User, StudyGroup, Membership, Announcement, Meeting, Assignment
from datetime import datetime, timedelta
from auth import auth_bp
from sqlalchemy import func
import requests
import os
import feedparser
from dotenv import load_dotenv
import logging
from flask.cli import with_appcontext
from werkzeug.security import generate_password_hash

# Load environment variables for API keys
load_dotenv()


groups_bp = Blueprint("groups", __name__)

# Meetings blueprint: provides a global meetings view for the current user
meetings_bp = Blueprint("meetings", __name__)


# Study Plan blueprint (replacement for Study Helper)
study_plan_bp = Blueprint("study_plan", __name__)


@study_plan_bp.route("/study-plan", methods=["GET"])
@login_required
def index():
    # Load current user's assignments and group them simply
    now = datetime.utcnow()
    assignments = Assignment.query.filter_by(user_id=current_user.id).order_by(Assignment.due_at.asc()).all()
    overdue = [a for a in assignments if (a.due_at and a.due_at < now and not a.completed)]
    upcoming = [a for a in assignments if (a.due_at and a.due_at >= now and not a.completed)]
    no_due = [a for a in assignments if (not a.due_at and not a.completed)]
    completed = [a for a in assignments if a.completed]
    return render_template(
        "study_plan.html",
        page_title="Study Plan",
        overdue=overdue,
        upcoming=upcoming,
        no_due=no_due,
        completed=completed,
    )


@study_plan_bp.route("/study-plan/add", methods=["POST"])
@login_required
def study_plan_add():
    title = request.form.get("title", "").strip()
    course = request.form.get("course", "").strip() or None
    due_date = request.form.get("due_date", "").strip()
    due_time = request.form.get("due_time", "").strip()
    kind = request.form.get("kind", "").strip() or None
    priority = request.form.get("priority", "3").strip() or "3"
    notes = request.form.get("notes", "").strip() or None

    if not title:
        flash("Title is required.", "danger")
        return redirect(url_for("study_plan.index"))

    # Parse required date and time fields (YYYY-MM-DD and HH:MM)
    if not due_date or not due_time:
        flash("Due date and time are required.", "danger")
        return redirect(url_for("study_plan.index"))
    try:
        due_at = datetime.strptime(f"{due_date} {due_time}", "%Y-%m-%d %H:%M")
    except ValueError:
        flash("Invalid date or time format.", "danger")
        return redirect(url_for("study_plan.index"))

    try:
        a = Assignment(
            user_id=current_user.id,
            title=title,
            course=course,
            due_at=due_at,
            kind=kind,
            priority=int(priority) if str(priority).isdigit() else 2,
            notes=notes,
        )
        db.session.add(a)
        db.session.commit()
        flash("Assignment added to Study Plan.", "success")
    except Exception as exc:
        db.session.rollback()
        logging.exception("Failed to create assignment: %s", exc)
        flash("Failed to add assignment.", "danger")
    return redirect(url_for("study_plan.index"))


@study_plan_bp.route("/study-plan/<int:assignment_id>/toggle", methods=["POST"])
@login_required
def study_plan_toggle(assignment_id: int):
    a = Assignment.query.get_or_404(assignment_id)
    if a.user_id != current_user.id:
        abort(403)
    a.completed = not bool(a.completed)
    db.session.commit()
    flash("Assignment updated.", "success")
    return redirect(url_for("study_plan.index"))


@study_plan_bp.route("/study-plan/<int:assignment_id>/delete", methods=["POST"])
@login_required
def study_plan_delete(assignment_id: int):
    a = Assignment.query.get_or_404(assignment_id)
    if a.user_id != current_user.id:
        abort(403)
    db.session.delete(a)
    db.session.commit()
    flash("Assignment removed.", "info")
    return redirect(url_for("study_plan.index"))


@meetings_bp.route("/meetings")
@login_required
def index():
    """Show upcoming meetings for groups the current user has joined.

    Meetings are grouped into simple buckets: Today, This Week, Later.
    """
    # Find group ids the current user has joined
    joined_group_ids = [m.group_id for m in Membership.query.filter_by(user_id=current_user.id).all()]
    meetings = []
    grouped = {"Today": [], "This Week": [], "Later": []}
    if joined_group_ids:
        now = datetime.utcnow()
        week_cutoff = (now + timedelta(days=7)).date()
        meetings = (
            Meeting.query.join(StudyGroup)
            .filter(Meeting.group_id.in_(joined_group_ids), Meeting.date_time >= now)
            .order_by(Meeting.date_time.asc())
            .all()
        )
        for m in meetings:
            try:
                mdate = m.date_time.date()
            except Exception:
                mdate = None
            if mdate == now.date():
                grouped["Today"].append(m)
            elif mdate and mdate <= week_cutoff:
                grouped["This Week"].append(m)
            else:
                grouped["Later"].append(m)

    return render_template("meetings.html", page_title="Meetings", meetings=meetings, grouped=grouped)


# Profile blueprint
profile_bp = Blueprint("profile", __name__)


@profile_bp.route("/profile", methods=["GET", "POST"])
@login_required
def view():
    if request.method == "POST":
        # Update profile fields
        display_name = request.form.get("display_name", "").strip() or None
        major = request.form.get("major", "").strip() or None
        graduation_year = request.form.get("graduation_year", "").strip() or None
        bio = request.form.get("bio", "").strip() or None

        # Basic validation
        if graduation_year:
            try:
                gy = int(graduation_year)
                if gy < 1900 or gy > 2100:
                    flash("Graduation year must be reasonable.", "danger")
                    return redirect(url_for("profile.view"))
                current_user.graduation_year = gy
            except ValueError:
                flash("Graduation year must be a number.", "danger")
                return redirect(url_for("profile.view"))
        else:
            current_user.graduation_year = None

        current_user.display_name = display_name
        current_user.major = major
        current_user.bio = bio

        # Optional password change
        old_password = request.form.get("old_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        if old_password or new_password or confirm_password:
            if not old_password or not new_password or not confirm_password:
                flash("To change password, fill all password fields.", "danger")
                return redirect(url_for("profile.view"))
            if not current_user.check_password(old_password):
                flash("Old password is incorrect.", "danger")
                return redirect(url_for("profile.view"))
            if new_password != confirm_password:
                flash("New password and confirmation do not match.", "danger")
                return redirect(url_for("profile.view"))
            current_user.set_password(new_password)

        try:
            db.session.commit()
            flash("Profile updated.", "success")
        except Exception:
            db.session.rollback()
            flash("Failed to update profile.", "danger")
        return redirect(url_for("profile.view"))

    # GET
    return render_template("profile.html", page_title="Profile", user=current_user)


# Settings blueprint
settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings", methods=["GET", "POST"])
@login_required
def view():
    if request.method == "POST":
        theme = request.form.get("theme", "dark")
        notifications_enabled = True if request.form.get("notifications_enabled") == "on" else False
        email_updates = True if request.form.get("email_updates") == "on" else False

        current_user.theme = theme
        current_user.notifications_enabled = notifications_enabled
        current_user.email_updates = email_updates
        try:
            db.session.commit()
            flash("Settings saved.", "success")
        except Exception:
            db.session.rollback()
            flash("Failed to save settings.", "danger")
        return redirect(url_for("settings.view"))

    return render_template("settings.html", page_title="Settings", user=current_user)


@settings_bp.route("/settings/delete-account", methods=["POST"])
@login_required
def delete_account():
    # Delete related memberships and groups, then delete user
    try:
        # Delete memberships
        for m in list(current_user.memberships):
            db.session.delete(m)
        # Delete groups owned by user (will cascade meetings/announcements)
        for g in list(current_user.owned_groups):
            db.session.delete(g)
        uid = current_user.id
        logout_user()
        user = User.query.get(uid)
        if user:
            db.session.delete(user)
        db.session.commit()
        flash("Your account and related data have been deleted.", "info")
        return redirect(url_for("auth.login"))
    except Exception:
        db.session.rollback()
        flash("Failed to delete account.", "danger")
        return redirect(url_for("settings.view"))


def get_group_or_404(group_id):
    group = StudyGroup.query.get_or_404(group_id)
    return group


def user_is_admin(group):
    return current_user.id == group.admin_id


def user_membership(group):
    return Membership.query.filter_by(
        user_id=current_user.id, group_id=group.id
    ).first()


def get_weather():
    """Fetch current weather for Newark, US from OpenWeatherMap.

    Returns a dict with keys: temp, description, icon, city, humidity or None on failure.
    Uses HTTPS, a timeout, and logs failures. Expects `WEATHER_API_KEY` in env.
    """
    api_key = os.getenv("WEATHER_API_KEY")
    if not api_key:
        logging.warning("WEATHER_API_KEY not set; weather will be unavailable.")
        return None

    city = "Newark"
    state = "NJ"
    country = "US"
    params = {
        "q": f"{city},{state},{country}",
        "appid": api_key,
        "units": "imperial",
    }
    try:
        res = requests.get(
            "https://api.openweathermap.org/data/2.5/weather",
            params=params,
            timeout=6,
        )
        res.raise_for_status()
        data = res.json()
        weather = {
            "city": data.get("name"),
            "temp": data.get("main", {}).get("temp"),
            "description": (data.get("weather", [{}])[0].get("description") or "").lower(),
            "icon": data.get("weather", [{}])[0].get("icon"),
            "humidity": data.get("main", {}).get("humidity"),
        }
        return weather
    except requests.exceptions.RequestException as exc:
        logging.warning("Failed to fetch weather: %s", exc)
        return None


def get_school_news(limit: int = 5):
    """Fetch news related to NJIT Newark campus using NewsAPI.

    Returns a list of article dicts with keys: title, url, source, description.
    """
    api_key = os.getenv("NEWS_API_KEY")
    # Helper: RSS fallback using NJIT announcements feed
    def get_njit_announcements(limit: int = 5):
        # Try the official NJIT news RSS first, then fall back to Digital Commons announcements
        feed_urls = [
            "https://www.njit.edu/news/rss.xml",
            "https://digitalcommons.njit.edu/announcements.rss",
        ]
        items = []
        for feed_url in feed_urls:
            try:
                feed = feedparser.parse(feed_url)
                if not getattr(feed, "entries", None):
                    continue
                for entry in feed.entries[:limit]:
                    items.append(
                        {
                            "title": entry.get("title", "(no title)"),
                            "url": entry.get("link"),
                            "source": "NJIT News",
                            "description": entry.get("summary", entry.get("published", "")),
                        }
                    )
                if items:
                    return items
            except Exception as exc:
                logging.warning("Failed to fetch RSS feed %s: %s", feed_url, exc)
        return items

    if not api_key:
        logging.info("NEWS_API_KEY not set; using NJIT RSS fallback for campus news.")
        return get_njit_announcements(limit)

    try:
        params = {
            "q": "NJIT Newark campus",
            "pageSize": limit,
            "sortBy": "publishedAt",
            "language": "en",
            "apiKey": api_key,
        }
        res = requests.get("https://newsapi.org/v2/everything", params=params, timeout=5)
        res.raise_for_status()
        data = res.json()
        articles = []
        for a in data.get("articles", [])[:limit]:
            articles.append(
                {
                    "title": a.get("title") or "(no title)",
                    "url": a.get("url"),
                    "source": (a.get("source") or {}).get("name"),
                    "description": a.get("description"),
                }
            )
        # If NewsAPI returned no articles, fallback to NJIT RSS
        if not articles:
            logging.info("NewsAPI returned no articles; falling back to NJIT RSS feed.")
            return get_njit_announcements(limit)
        return articles
    except requests.exceptions.RequestException as exc:
        logging.warning("Failed to fetch news from NewsAPI: %s", exc)
        return get_njit_announcements(limit)


def generate_weather_tip(weather: dict) -> str:
    """Generate a simple human-friendly tip string based on weather data.

    Examples:
      - cold -> "Wear a coat"
      - hot -> "Stay hydrated"
      - rainy -> "Bring an umbrella"
    """
    if not weather:
        return "No weather tips available."
    try:
        temp = weather.get("temp")
        desc = (weather.get("description") or "").lower()
    except Exception:
        return "No weather tips available."

    tips = []
    if temp is not None:
        try:
            t = float(temp)
            if t <= 40:
                tips.append("Wear a warm coat")
            elif t <= 60:
                tips.append("A light jacket is recommended")
            elif t >= 85:
                tips.append("Stay hydrated and avoid prolonged sun exposure")
        except Exception:
            pass

    if "rain" in desc or "shower" in desc or "drizzle" in desc:
        tips.append("Bring an umbrella or wear a waterproof jacket")
    if "snow" in desc:
        tips.append("Wear waterproof boots and be careful on icy surfaces")
    if "thunder" in desc or "storm" in desc:
        tips.append("Avoid outdoor activities during the storm")

    return " — ".join(tips) if tips else "No special tips for current weather."


def generate_study_helper_response(prompt: str, course: str = None, topic: str = None):
    """Generate a study-helper response using OpenAI Chat Completions.

    Returns a tuple: (response_text:str, used_ai:bool)

    Falls back to a deterministic generator if `OPENAI_API_KEY` is not set
    or if the OpenAI request fails.
    """
    def deterministic_response(prompt: str, course: str = None, topic: str = None) -> str:
        # Simple deterministic generator (kept as a fallback)
        summary = prompt.split('.')[0].strip() or prompt[:120].strip()
        if len(summary) > 120:
            summary = summary[:117].rsplit(' ', 1)[0] + '...'
        course_str = f" for {course}" if course else ""
        topic_str = f" on {topic}" if topic else ""
        plan = [
            f"Review the core concept{course_str}{topic_str} by reading concise notes (15–20 minutes).",
            "Work through 2–3 example problems, focusing on understanding each step.",
            "Teach the concept aloud or write a one-paragraph explanation to reinforce memory."
        ]
        words = [w.strip('.,()[]') for w in prompt.split() if len(w) > 3]
        qbase = (words[0:3] if words else ['concept','example','explain'])
        questions = [
            f"What is the main idea of {qbase[0]}?",
            f"How would you apply {qbase[1]} to solve a typical problem?",
            f"Explain the difference between {qbase[0]} and {qbase[2]} in simple terms."
        ]
        flashcards = []
        for i, w in enumerate(qbase):
            q = f"Define {w}."
            a = f"A brief definition of {w}: {(' '.join(prompt.split()[:8]))[:160]}"
            flashcards.append((q, a))
        parts = []
        parts.append(f"## Quick Answer\n{summary}")
        parts.append("\n## Step-by-Step Explanation")
        for idx, p in enumerate(plan, 1):
            parts.append(f"{idx}. {p}")
        parts.append("\n## Example")
        parts.append("Work through a representative example to illustrate the steps.")
        parts.append("\n## Common Mistakes")
        parts.append("Be careful about typical pitfalls.")
        parts.append("\n## Practice Questions")
        for idx, q in enumerate(questions, 1):
            parts.append(f"{idx}. {q}\n<details><summary>Answer</summary>Answer hidden.</details>")
        parts.append("\n## Flashcards")
        for q, a in flashcards:
            parts.append(f"- **Q:** {q}\n  - **A:** {a}")
        return "\n\n".join(parts)

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        # Explicit, friendly message required by spec
        return ("AI unavailable. Set OPENAI_API_KEY to enable AI responses.", False)

    # Configure OpenAI client without logging the key
    openai.api_key = api_key

    # System prompt per spec
    system_prompt = (
        "You are a helpful university-level tutor. Explain concepts clearly, step by step, using examples. "
        "Tailor explanations for beginners unless stated otherwise. Provide output in Markdown with the following sections in this exact order:\n"
        "## Quick Answer\n## Step-by-Step Explanation\n## Example\n## Common Mistakes\n## Practice Questions\n## Flashcards\n"
    )

    user_prompt = f"{prompt}\n"
    if course:
        user_prompt += f"Course: {course}\n"
    if topic:
        user_prompt += f"Topic: {topic}\n"

    try:
        resp = openai.ChatCompletion.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.5,
            max_tokens=900,
            request_timeout=20,
        )
        # Support different response structures
        content = ""
        if hasattr(resp, 'choices') and len(resp.choices) > 0:
            # Newer SDK may use .choices[0].message.content
            choice = resp.choices[0]
            if hasattr(choice, 'message') and hasattr(choice.message, 'content'):
                content = choice.message.content.strip()
            elif hasattr(choice, 'text'):
                content = choice.text.strip()
        if not content:
            raise ValueError("Empty response from OpenAI")
        return content, True
    except Exception as exc:
        logging.warning("OpenAI request failed, falling back to deterministic generator: %s", exc)
        # Provide a friendly message then deterministic fallback
        fallback = deterministic_response(prompt, course, topic)
        message = "OpenAI request failed. Returning fallback response."
        return (message + "\n\n" + fallback, False)


@groups_bp.route("/dashboard")
@login_required
def dashboard():
    joined_groups = [m.group for m in current_user.memberships]
    available_groups = StudyGroup.query.filter(
        ~StudyGroup.memberships.any(user_id=current_user.id)
    ).all()
    admin_group_ids = {g.id for g in StudyGroup.query.filter_by(admin_id=current_user.id)}
    group_names = [g.name for g in joined_groups]
    member_counts = [len(g.memberships) for g in joined_groups]
    total_groups = StudyGroup.query.count()
    user_groups_count = len(joined_groups)
    top_active = (
        db.session.query(StudyGroup.name, func.count(Membership.id).label("member_total"))
        .outerjoin(Membership)
        .group_by(StudyGroup.id)
        .order_by(func.count(Membership.id).desc())
        .limit(5)
        .all()
    )
    top_active_labels = [name for name, _ in top_active]
    top_active_counts = [count for _, count in top_active]
    weather = get_weather()
    news = get_school_news(limit=5)
    return render_template(
        "dashboard.html",
        page_title="Dashboard",
        joined_groups=joined_groups,
        available_groups=available_groups,
        admin_group_ids=admin_group_ids,
        group_names=group_names,
        member_counts=member_counts,
        total_groups=total_groups,
        user_groups_count=user_groups_count,
        top_active_labels=top_active_labels,
        top_active_counts=top_active_counts,
        weather=weather,
        news=news,
    )


@groups_bp.route("/groups")
@login_required
def list_groups():
    """Groups page: show only groups current user is a member of, and groups available to join.

    This intentionally excludes dashboard stats and announcements to keep it focused.
    """
    # Groups the user is a member of
    joined_groups = [m.group for m in current_user.memberships]

    # Groups the user has not joined yet
    available_groups = StudyGroup.query.filter(
        ~StudyGroup.memberships.any(user_id=current_user.id)
    ).all()

    return render_template(
        "groups.html",
        page_title="Groups",
        joined_groups=joined_groups,
        available_groups=available_groups,
    )


@groups_bp.route("/group/create", methods=["GET", "POST"])
@login_required
def create_group():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        course = request.form.get("course", "").strip()
        description = request.form.get("description", "").strip()

        if not name or not course or not description:
            flash("All fields are required.", "danger")
            return redirect(url_for("groups.create_group"))

        group = StudyGroup(
            name=name, course=course, description=description, admin_id=current_user.id
        )
        db.session.add(group)
        db.session.commit()

        admin_membership = Membership(user_id=current_user.id, group_id=group.id)
        db.session.add(admin_membership)
        db.session.commit()

        flash("Study group created.", "success")
        return redirect(url_for("groups.group_detail", group_id=group.id))

    return render_template("create_group.html", page_title="Create Group")


@groups_bp.route("/group/<int:group_id>/announcement", methods=["GET", "POST"])
@login_required
def group_announcement(group_id):
    group = get_group_or_404(group_id)
    if not user_is_admin(group):
        flash("Only the group admin can add announcements.", "danger")
        return redirect(url_for("groups.group_detail", group_id=group.id))
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        if not title or not content:
            flash("Title and content are required.", "danger")
            return redirect(url_for("groups.group_announcement", group_id=group.id))
        ann = Announcement(group_id=group.id, title=title, content=content)
        db.session.add(ann)
        db.session.commit()
        flash("Announcement posted.", "success")
        return redirect(url_for("groups.group_detail", group_id=group.id))
    return render_template("announcement_form.html", page_title="New Announcement", group=group)


@groups_bp.route("/group/<int:group_id>/meeting", methods=["GET", "POST"])
@login_required
def group_meeting(group_id):
    group = get_group_or_404(group_id)
    if not user_is_admin(group):
        flash("Only the group admin can schedule meetings.", "danger")
        return redirect(url_for("groups.group_detail", group_id=group.id))
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        date_time_str = request.form.get("date_time", "").strip()
        location = request.form.get("location", "").strip()
        if not title or not date_time_str:
            flash("Title and date/time are required.", "danger")
            return redirect(url_for("groups.group_meeting", group_id=group.id))
        try:
            # Expecting HTML5 datetime-local format: 'YYYY-MM-DDTHH:MM'
            dt = datetime.strptime(date_time_str, "%Y-%m-%dT%H:%M")
        except ValueError:
            flash("Invalid date/time format.", "danger")
            return redirect(url_for("groups.group_meeting", group_id=group.id))
        meet = Meeting(group_id=group.id, title=title, date_time=dt, location=location)
        db.session.add(meet)
        db.session.commit()
        flash("Meeting scheduled.", "success")
        return redirect(url_for("groups.group_detail", group_id=group.id))
    return render_template("meeting_form.html", page_title="Schedule Meeting", group=group)


@groups_bp.route("/group/<int:group_id>")
@login_required
def group_detail(group_id):
    group = get_group_or_404(group_id)
    members = [m.user for m in group.memberships]
    is_member = any(m.user_id == current_user.id for m in group.memberships)
    announcements = (
        Announcement.query.filter_by(group_id=group.id)
        .order_by(Announcement.created_at.desc())
        .all()
    )
    upcoming_meetings = (
        Meeting.query.filter_by(group_id=group.id)
        .filter(Meeting.date_time >= datetime.utcnow())
        .order_by(Meeting.date_time.asc())
        .all()
    )
    return render_template(
        "group_detail.html",
        page_title=group.name,
        group=group,
        members=members,
        is_admin=user_is_admin(group),
        is_member=is_member,
        announcements=announcements,
        meetings=upcoming_meetings,
    )


@groups_bp.route("/groups/<int:group_id>/meetings")
@login_required
def group_meetings(group_id):
    """Display all meetings for a given group in a simple calendar-style table."""
    group = StudyGroup.query.get_or_404(group_id)
    meetings = (
        Meeting.query.filter_by(group_id=group.id)
        .order_by(Meeting.date_time.asc())
        .all()
    )
    return render_template("meetings.html", page_title=f"{group.name} — Meetings", group=group, meetings=meetings)


@groups_bp.route("/study-helper", methods=["GET", "POST"])
@login_required
def study_helper():
    """Show form and user's past study helper entries; allow creating a new entry.

    Manual test checklist:
      - Visit `/study-helper` (GET) while logged in.
      - Submit a prompt (POST) and verify it appears in history (most recent first).
      - Delete an entry via POST `/study-helper/<id>/delete` and confirm removal.
    """
    if request.method == "POST":
        prompt_text = request.form.get("prompt_text", "").strip()
        course = request.form.get("course", "").strip() or None
        topic = request.form.get("topic", "").strip() or None
        if not prompt_text:
            flash("Please enter a prompt for the Study Helper.", "danger")
            return redirect(url_for("groups.study_helper"))
        # Log whether an API key is present
        has_key = bool(os.getenv("OPENAI_API_KEY"))
        logging.info("StudyHelper: OPENAI_API_KEY present: %s", has_key)

        # Generate response (may return fallback text and used_ai=False)
        response_text, used_ai = generate_study_helper_response(prompt_text, course, topic)
        logging.info("StudyHelper: AI call used=%s", bool(used_ai))
        # If AI not used, mark session so UI shows banner; also prefix a friendly message
        if not used_ai:
            if not os.getenv("OPENAI_API_KEY"):
                session["study_helper_ai_issue"] = "missing_key"
                prefix = "OpenAI API key not configured. Using offline fallback.\n\n"
            else:
                session["study_helper_ai_issue"] = "api_failed"
                prefix = "OpenAI request failed. Using offline fallback.\n\n"
            response_text = prefix + (response_text or "No response available.")
            flash("OpenAI unavailable — using offline fallback generator.", "warning")
        else:
            # Clear any previous issue flag on success
            session.pop("study_helper_ai_issue", None)

        entry = None
        try:
            # Save the returned text exactly as we received it
            entry = StudyHelperEntry(
                user_id=current_user.id,
                prompt_text=prompt_text,
                response_text=response_text,
                ai_used=bool(used_ai),
                course=course,
                topic=topic,
            )
            db.session.add(entry)
            db.session.commit()
            flash("Study Helper entry created.", "success")
        except Exception as exc:
            db.session.rollback()
            logging.exception("Failed to save StudyHelperEntry: %s", exc)
            flash("Failed to save study helper entry.", "danger")
        return redirect(url_for("groups.study_helper"))

    # GET: show user's past entries, most recent first
    entries = StudyHelperEntry.query.filter_by(user_id=current_user.id).order_by(StudyHelperEntry.created_at.desc()).all()
    # Convert stored markdown to sanitized HTML for rendering when possible
    for e in entries:
        raw = e.response_text or ""
        try:
            # Escape any raw HTML, then convert Markdown to HTML and sanitize
            safe_md = markupsafe.escape(raw)
            html = md.markdown(safe_md, extensions=["extra"])[:200000]
            allowed = list(getattr(bleach.sanitizer, 'ALLOWED_TAGS', [])) + ["p", "pre", "details", "summary", "h2", "h3", "h4"]
            clean = bleach.clean(html, tags=allowed,
                                 attributes={"*": ["class","id"]}, strip=True)
        except Exception:
            clean = "<pre>Failed to render response.</pre>"
        setattr(e, "rendered", clean)

    # Determine if AI is unavailable either due to missing key or previous failure
    ai_key_missing = not bool(os.getenv("OPENAI_API_KEY"))
    ai_issue = session.get("study_helper_ai_issue")
    ai_unavailable = bool(ai_key_missing or ai_issue)
    # Clear session flag so banner doesn't persist indefinitely
    session.pop("study_helper_ai_issue", None)
    return render_template("study_helper.html", page_title="Study Helper", entries=entries, ai_unavailable=ai_unavailable)


@groups_bp.route("/study-helper/<int:entry_id>/delete", methods=["POST"])
@login_required
def study_helper_delete(entry_id):
    entry = StudyHelperEntry.query.get_or_404(entry_id)
    if entry.user_id != current_user.id:
        abort(403)
    db.session.delete(entry)
    db.session.commit()
    flash("Entry deleted.", "info")
    return redirect(url_for("groups.study_helper"))


@groups_bp.route("/group/<int:group_id>/edit", methods=["GET", "POST"])
@login_required
def edit_group(group_id):
    group = get_group_or_404(group_id)
    if not user_is_admin(group):
        flash("Only the admin can edit this group.", "danger")
        return redirect(url_for("groups.group_detail", group_id=group.id))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        course = request.form.get("course", "").strip()
        description = request.form.get("description", "").strip()

        if not name or not course or not description:
            flash("All fields are required.", "danger")
            return redirect(url_for("groups.edit_group", group_id=group.id))

        group.name = name
        group.course = course
        group.description = description
        db.session.commit()
        flash("Group updated.", "success")
        return redirect(url_for("groups.group_detail", group_id=group.id))

    return render_template(
        "edit_group.html", page_title="Edit Group", group=group, is_admin=True
    )


@groups_bp.route("/group/<int:group_id>/delete", methods=["POST"])
@login_required
def delete_group(group_id):
    group = get_group_or_404(group_id)
    if not user_is_admin(group):
        flash("Only the admin can delete this group.", "danger")
        return redirect(url_for("groups.group_detail", group_id=group.id))

    db.session.delete(group)
    db.session.commit()
    flash("Group deleted.", "info")
    return redirect(url_for("groups.dashboard"))


@groups_bp.route("/group/<int:group_id>/join", methods=["POST"])
@login_required
def join_group(group_id):
    group = get_group_or_404(group_id)
    if not any(m.user_id == current_user.id for m in group.memberships):
        membership = Membership(user_id=current_user.id, group_id=group.id)
        db.session.add(membership)
        db.session.commit()
    return redirect(url_for("groups.group_detail", group_id=group.id))


@groups_bp.route("/group/<int:group_id>/leave", methods=["POST"])
@login_required
def leave_group(group_id):
    group = get_group_or_404(group_id)
    # Prevent the group admin from leaving their own group
    if current_user.id == group.admin_id:
        flash("Admins cannot leave their own group. Transfer admin or delete the group.", "danger")
        return redirect(url_for("groups.group_detail", group_id=group.id))

    membership = Membership.query.filter_by(
        user_id=current_user.id, group_id=group_id
    ).first()
    if membership:
        db.session.delete(membership)
        db.session.commit()
    return redirect(url_for("groups.group_detail", group_id=group.id))


# Removed campus-news route (Announcements feature disabled). Replaced by Study Helper routes below.


@groups_bp.route("/weather")
@login_required
def weather_page():
    weather = get_weather()
    tip = generate_weather_tip(weather)
    if not weather:
        flash("Weather data unavailable. Check API key or connectivity.", "danger")
    return render_template(
        "weather.html",
        page_title="Weather",
        weather=weather,
        tip=tip,
    )


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "change-me"
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///campusconnect.db"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)

    login_manager = LoginManager()
    login_manager.login_view = "auth.login"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    @app.context_processor
    def inject_header_counts():
        # Provide small quick stats for the header: groups count, upcoming meetings, new announcements
        try:
            if not current_user.is_authenticated:
                return {}
            group_ids = [g.id for g in current_user.groups] if getattr(current_user, 'groups', None) else []
            groups_count = len(group_ids)
            now = datetime.utcnow()
            upcoming_meetings = 0
            new_announcements = 0
            if group_ids:
                upcoming_meetings = (
                    Meeting.query.filter(Meeting.group_id.in_(group_ids), Meeting.date_time >= now).count()
                )
                new_announcements = (
                    Announcement.query.filter(
                        Announcement.group_id.in_(group_ids),
                        Announcement.created_at >= now - timedelta(days=2),
                    ).count()
                )
            notifications = upcoming_meetings + new_announcements
            return {
                'header_groups_count': groups_count,
                'header_upcoming_meetings': upcoming_meetings,
                'header_new_announcements': new_announcements,
                'header_notifications': notifications,
            }
        except Exception:
            return {}

    app.register_blueprint(auth_bp)
    app.register_blueprint(groups_bp)
    app.register_blueprint(meetings_bp)
    app.register_blueprint(profile_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(study_plan_bp)

    # Development helper: CLI command to reset the database (drop & recreate tables).
    # Use this instead of an HTTP route. Example:
    #   flask reset-db --yes
    @app.cli.command("reset-db")
    @click.option("--yes", is_flag=True, help="Confirm reset")
    def reset_db(yes: bool):
        """Drop and recreate the database. Only allowed in debug mode.

        Use `--yes` to confirm. This protects against accidental data loss.
        """
        if not app.debug:
            click.echo("This command is only allowed in debug mode.")
            return
        if not yes:
            click.echo(
                "WARNING: This will DROP all tables. Re-run with --yes to confirm."
            )
            return
        with app.app_context():
            db.drop_all()
            db.create_all()
        click.echo("Database dropped and recreated.")

    @app.route("/")
    @login_required
    def home():
        message = f"Welcome, {current_user.name}!"
        return render_template("base.html", page_title="Home", content=message)

    with app.app_context():
        db.create_all()

    return app


app = create_app()


# CLI command to reset all user passwords (development only)
@click.command("reset-passwords")
@click.option("--password", "-p", default="newpassword", help="Password to set for all users")
@click.option("--yes", is_flag=True, help="Confirm reset")
@with_appcontext
def reset_passwords(password: str, yes: bool):
    """Reset all user passwords to the provided value (development only).

    Example: `flask reset-passwords --password secret123 --yes`
    """
    if not current_app.debug:
        click.echo("This command is only allowed in debug mode.")
        return
    if not yes:
        click.echo("WARNING: This will reset ALL user passwords. Re-run with --yes to confirm.")
        return

    hashed = generate_password_hash(password, method="pbkdf2:sha256", salt_length=16)
    for user in User.query.all():
        user.password_hash = hashed
    db.session.commit()
    click.echo(f"✅ All user passwords have been reset to '{password}'")

# Register the CLI command with the app
app.cli.add_command(reset_passwords)


if __name__ == "__main__":
    app.run(debug=True)
