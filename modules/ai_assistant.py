"""
modules/ai_assistant.py
=======================
AI Assistant ("Nova — Your AI Interviewer") module.

Provides a conversational mock-interview experience with:
  * Role/topic & duration setup
  * Live video-call style interview session
  * Follow-ups grounded in the student's own words
  * Diagnostic report with topic depth, confidence, clarity, presence & fixes
"""

from flask import flash, redirect, render_template, request, url_for

from database import db_session, fetch_all, fetch_one
from modules import auth as auth_module

ROLE_PRESETS = (
    "Python Developer: Freshers",
    "Full Stack Developer",
    "Data Analyst",
    "DSA & Problem Solving",
    "HR & Behavioral",
)

TOPIC_PRESETS = (
    "Projects & Architecture",
    "DBMS",
    "OOP & Design",
    "DSA & Complexity",
    "APIs & Backend",
    "HR & Behavioral",
)

DURATION_OPTIONS = (10, 20, 30)

NOVA_GREETING = (
    "Hi, I'm Nova. Tell me about a project you're proud of, "
    "and I'll ask about the parts you actually built."
)


def _resolve_active_student_id(db_path):
    """Return the logged-in student's ID if available, else None."""
    user = auth_module.get_logged_in_user(db_path)
    if user and user.get("student_id"):
        return user["student_id"]
    return None


def create_interview_session(
    db_path,
    role_title="Python Developer: Freshers",
    focus_topic="Projects & Architecture",
    duration_minutes=20,
    student_id=None,
):
    """Create a new AI interview session and seed Nova's opening prompt."""
    role = (role_title or "").strip() or ROLE_PRESETS[0]
    topic = (focus_topic or "").strip() or TOPIC_PRESETS[0]
    try:
        duration = int(duration_minutes)
    except (TypeError, ValueError):
        duration = 20
    if duration not in DURATION_OPTIONS:
        duration = 20

    opening_prompt = (
        f"Hi, I'm Nova. Let's practise for {role}. "
        f"Tell me about a project you're proud of related to {topic}, "
        "and I'll ask about the parts you actually built."
    )

    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO ai_interview_sessions
                (student_id, role_title, focus_topic, duration_minutes,
                 current_topic, topic_step, topic_max_steps, status)
            VALUES (?, ?, ?, ?, ?, 1, 2, 'active')
            """,
            (student_id, role, topic, duration, topic),
        )
        session_id = cur.lastrowid
        conn.execute(
            """
            INSERT INTO ai_interview_turns
                (session_id, turn_number, speaker, topic, content, highlighted_phrase, elapsed_seconds)
            VALUES (?, 1, 'nova', ?, ?, NULL, 0)
            """,
            (session_id, topic, opening_prompt),
        )
    return session_id


def get_interview_session(session_id, db_path):
    """Fetch a session dictionary along with its ordered transcript turns."""
    row = fetch_one(
        "SELECT * FROM ai_interview_sessions WHERE id = ?",
        (session_id,),
        db_path=db_path,
    )
    if not row:
        return None
    session_data = dict(row)
    turns = fetch_all(
        """
        SELECT * FROM ai_interview_turns
        WHERE session_id = ?
        ORDER BY turn_number ASC, id ASC
        """,
        (session_id,),
        db_path=db_path,
    )
    session_data["turns"] = [dict(t) for t in turns]
    return session_data


def list_interview_sessions(student_id=None, db_path=None, limit=10):
    """List recent AI interview sessions (optionally filtered by student_id)."""
    if student_id is not None:
        rows = fetch_all(
            """
            SELECT s.*, r.overall_score
            FROM ai_interview_sessions s
            LEFT JOIN ai_interview_reports r ON r.session_id = s.id
            WHERE s.student_id = ?
            ORDER BY s.started_at DESC, s.id DESC
            LIMIT ?
            """,
            (student_id, limit),
            db_path=db_path,
        )
    else:
        rows = fetch_all(
            """
            SELECT s.*, r.overall_score
            FROM ai_interview_sessions s
            LEFT JOIN ai_interview_reports r ON r.session_id = s.id
            ORDER BY s.started_at DESC, s.id DESC
            LIMIT ?
            """,
            (limit,),
            db_path=db_path,
        )
    return [dict(r) for r in rows]


def handle_ai_assistant_request(db_path):
    """GET: show AI Assistant landing & setup. POST: start a new session."""
    student_id = _resolve_active_student_id(db_path)

    if request.method == "POST":
        role_title = request.form.get("role_title", ROLE_PRESETS[0])
        focus_topic = request.form.get("focus_topic", TOPIC_PRESETS[0])
        duration_minutes = request.form.get("duration_minutes", 20)
        session_id = create_interview_session(
            db_path=db_path,
            role_title=role_title,
            focus_topic=focus_topic,
            duration_minutes=duration_minutes,
            student_id=student_id,
        )
        return redirect(url_for("ai_assistant_session_page", session_id=session_id))

    sessions = list_interview_sessions(student_id=student_id, db_path=db_path)
    return render_template(
        "ai_assistant.html",
        role_presets=ROLE_PRESETS,
        topic_presets=TOPIC_PRESETS,
        duration_options=DURATION_OPTIONS,
        nova_greeting=NOVA_GREETING,
        sessions=sessions,
        active_session=None,
        report=None,
    )


def handle_session_request(session_id, db_path):
    """GET: render an active or completed interview session."""
    session_data = get_interview_session(session_id, db_path)
    if not session_data:
        flash("Interview session not found.", "warning")
        return redirect(url_for("ai_assistant_page"))

    student_id = _resolve_active_student_id(db_path)
    sessions = list_interview_sessions(student_id=student_id, db_path=db_path)
    return render_template(
        "ai_assistant.html",
        role_presets=ROLE_PRESETS,
        topic_presets=TOPIC_PRESETS,
        duration_options=DURATION_OPTIONS,
        nova_greeting=NOVA_GREETING,
        sessions=sessions,
        active_session=session_data,
        report=None,
    )


def handle_finish_request(session_id, db_path):
    """POST: mark an interview session completed (report added in Part 4)."""
    with db_session(db_path) as conn:
        conn.execute(
            """
            UPDATE ai_interview_sessions
            SET status = 'completed', ended_at = datetime('now', 'localtime')
            WHERE id = ?
            """,
            (session_id,),
        )
    return redirect(url_for("ai_assistant_session_page", session_id=session_id))
