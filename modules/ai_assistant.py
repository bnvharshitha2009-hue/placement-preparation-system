"""
modules/ai_assistant.py
=======================
AI Assistant ("Draco — Your AI Interviewer") module.

Provides a conversational mock-interview experience with:
  * Role/topic & duration setup
  * Live video-call style interview session
  * Follow-ups grounded in the student's own words
  * Diagnostic report with topic depth, confidence, clarity, presence & fixes
"""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import json
import os
import re

from flask import flash, jsonify, redirect, render_template, request, url_for

from database import db_session, fetch_all, fetch_one
from modules import auth as auth_module

DRACO_GEMINI_MODEL = os.getenv("DRACO_GEMINI_MODEL", "gemini-2.5-flash")
DRACO_TIMEOUT_SECONDS = float(os.getenv("DRACO_TIMEOUT_SECONDS", "2.0"))
_CLIENT_CACHE = {}

FOLLOWUP_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "highlighted_phrase": {"type": "string"},
        "nova_reply": {"type": "string"},
        "next_topic": {"type": "string"},
        "depth_step": {"type": "integer"},
    },
    "required": ["highlighted_phrase", "nova_reply", "next_topic", "depth_step"],
    "additionalProperties": False,
}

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

DRACO_GREETING = (
    "Hi, I'm Draco. Tell me about a project you're proud of, "
    "and I'll ask about the parts you actually built."
)
NOVA_GREETING = DRACO_GREETING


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
        f"Hi, I'm Draco. Let's practise for {role}. "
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


def get_recommended_focus_topics(student_id, db_path, limit=3):
    """Return top weak topics from skill_assessments to suggest for interview practice."""
    if not student_id:
        return []
    rows = fetch_all(
        """
        SELECT topic, category, skill_gap
        FROM skill_assessments
        WHERE student_id = ? AND skill_gap > 0
        ORDER BY skill_gap DESC, id DESC
        LIMIT ?
        """,
        (student_id, limit),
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

    sessions = list_interview_sessions(student_id=student_id, db_path=db_path) if student_id is not None else []
    recommended_topics = get_recommended_focus_topics(student_id, db_path)
    return render_template(
        "ai_assistant.html",
        role_presets=ROLE_PRESETS,
        topic_presets=TOPIC_PRESETS,
        duration_options=DURATION_OPTIONS,
        nova_greeting=NOVA_GREETING,
        sessions=sessions,
        recommended_topics=recommended_topics,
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
    sessions = list_interview_sessions(student_id=student_id, db_path=db_path) if student_id is not None else []
    report = get_interview_report(session_id, db_path) if session_data["status"] == "completed" else None
    return render_template(
        "ai_assistant.html",
        role_presets=ROLE_PRESETS,
        topic_presets=TOPIC_PRESETS,
        duration_options=DURATION_OPTIONS,
        nova_greeting=NOVA_GREETING,
        sessions=sessions,
        active_session=session_data,
        report=report,
    )


def _format_timestamp(seconds):
    sec = max(0, int(seconds or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def get_interview_report(session_id, db_path):
    """Fetch and deserialize a stored interview report for a session."""
    row = fetch_one(
        "SELECT * FROM ai_interview_reports WHERE session_id = ?",
        (session_id,),
        db_path=db_path,
    )
    if not row:
        return None
    data = dict(row)
    data["topic_depth"] = json.loads(data["topic_depth_json"])
    data["fixes"] = json.loads(data["fixes_json"])
    data["moments"] = json.loads(data["moments_json"])
    return data


def generate_interview_report(session_data, db_path):
    """Compute, persist, and return the diagnostic report for a completed session."""
    existing = get_interview_report(session_data["id"], db_path)
    if existing:
        return existing

    user_turns = [t for t in session_data["turns"] if t["speaker"] == "user"]
    total_words = sum(len(t["content"].split()) for t in user_turns)
    avg_words = (total_words / len(user_turns)) if user_turns else 0

    # Score heuristics grounded in actual transcript depth & clarity
    base_depth = min(92, 48 + len(user_turns) * 10 + int(min(avg_words, 30) * 0.6))
    confidence = min(95, 52 + len(user_turns) * 9 + (6 if avg_words >= 12 else 0))
    clarity = min(94, 50 + int(min(avg_words, 28) * 1.1) + (5 if len(user_turns) >= 2 else 0))
    presence = min(93, 55 + len(user_turns) * 8)
    overall = round((base_depth + confidence + clarity + presence) / 4)

    # Per-topic depth breakdown
    topic_map = {}
    for t in user_turns:
        topic = t["topic"]
        topic_map.setdefault(topic, []).append(t)

    if not topic_map:
        topic_map[session_data["focus_topic"]] = []

    topic_depth = []
    for topic, turns in topic_map.items():
        words = sum(len(x["content"].split()) for x in turns)
        t_score = min(95, 45 + len(turns) * 14 + int(min(words, 40) * 0.4)) if turns else 35
        feedback = (
            f"Covered {len(turns)} follow-up(s) with concrete project context."
            if turns
            else "No spoken/typed response recorded for this topic yet."
        )
        topic_depth.append(
            {"topic": topic, "score": t_score, "turns": len(turns), "feedback": feedback}
        )

    fixes = []
    if len(user_turns) < 2:
        fixes.append(
            {
                "title": "Stay longer on follow-up probes",
                "advice": "Answer at least 2-3 follow-ups so Draco can test depth beyond your opening summary.",
            }
        )
    if avg_words < 15:
        fixes.append(
            {
                "title": "Add concrete architecture & trade-off details",
                "advice": "Expand answers with specific constraints, schemas, or edge cases you resolved.",
            }
        )
    fixes.append(
        {
            "title": "Quantify impact in your project explanations",
            "advice": "Mention measurable outcomes (latency, accuracy, or bugs prevented) when describing what you built.",
        }
    )

    moments = []
    for t in user_turns[:4]:
        moments.append(
            {
                "turn_number": t["turn_number"],
                "timestamp_label": _format_timestamp(t["elapsed_seconds"]),
                "topic": t["topic"],
                "quote": t["content"],
                "highlighted_phrase": t.get("highlighted_phrase") or "",
                "note": "Draco probed this phrase to verify real implementation ownership.",
            }
        )

    summary = (
        f"Completed {len(user_turns)} response(s) across {len(topic_depth)} topic(s) "
        f"for {session_data['role_title']}."
    )

    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO ai_interview_reports
                (session_id, overall_score, confidence_score, clarity_score, presence_score,
                 topic_depth_json, fixes_json, moments_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_data["id"],
                overall,
                confidence,
                clarity,
                presence,
                json.dumps(topic_depth),
                json.dumps(fixes),
                json.dumps(moments),
                summary,
            ),
        )
    return get_interview_report(session_data["id"], db_path)


def handle_finish_request(session_id, db_path):
    """POST: mark an interview session completed, generate report, and log practice."""
    already_completed = fetch_one(
        "SELECT status FROM ai_interview_sessions WHERE id = ?",
        (session_id,),
        db_path=db_path,
    )
    with db_session(db_path) as conn:
        conn.execute(
            """
            UPDATE ai_interview_sessions
            SET status = 'completed', ended_at = datetime('now', 'localtime')
            WHERE id = ?
            """,
            (session_id,),
        )
    session_data = get_interview_session(session_id, db_path)
    if session_data:
        report = generate_interview_report(session_data, db_path)
        if (
            session_data.get("student_id")
            and already_completed
            and already_completed["status"] != "completed"
        ):
            with db_session(db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO practice_results
                        (student_id, category, topic, score, max_score, duration_minutes)
                    VALUES (?, 'AI Interview', ?, ?, 100, ?)
                    """,
                    (
                        session_data["student_id"],
                        session_data["focus_topic"],
                        report["overall_score"],
                        session_data["duration_minutes"],
                    ),
                )
    return redirect(url_for("ai_assistant_session_page", session_id=session_id))


_STOP_WORDS = {
    "i", "me", "my", "we", "our", "you", "your", "it", "its", "the", "a", "an",
    "and", "or", "but", "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "is", "was", "are", "were", "be", "been", "being", "have", "has", "had", "do",
    "did", "does", "that", "this", "these", "those", "so", "as", "if", "because",
    "about", "into", "which", "who", "what", "when", "where", "how",
}


def extract_key_phrase(answer_text):
    """
    Pick a concise 2-5 word phrase from the candidate's own answer so Nova can
    ask a grounded follow-up ("You mentioned <phrase>...").
    """
    cleaned = re.sub(r"\s+", " ", (answer_text or "").strip())
    if not cleaned:
        return "your approach"

    # Prefer a trailing or meaningful clause after punctuation or 'fixed'/'built'/'used'
    m = re.search(
        r"(?:fixed|built|used|implemented|prevented|caused|avoided|handled)\s+([a-zA-Z0-9\s\-]{4,40})",
        cleaned,
        re.IGNORECASE,
    )
    if m:
        phrase = re.split(r"[.,;!?]", m.group(1))[0].strip()
        words = phrase.split()
        if 2 <= len(words) <= 6:
            return " ".join(words[:5])

    clauses = [c.strip() for c in re.split(r"[.,;!?]", cleaned) if c.strip()]
    best_words = []
    for clause in clauses:
        words = [w for w in clause.split() if len(w) > 1]
        content_words = [w for w in words if w.lower() not in _STOP_WORDS]
        if len(content_words) >= 2:
            best_words = words[-5:] if len(words) > 5 else words
    if best_words:
        return " ".join(best_words)

    words = cleaned.split()
    return " ".join(words[:4])


_GREETING_EXACT = {
    "hi", "hello", "hey", "hii", "hiii", "heya", "hiya", "hola", "howdy",
    "yo", "sup", "namaste", "good morning", "good afternoon", "good evening",
    "hi draco", "hello draco", "hey draco", "hi there", "hello there",
    "hey there", "how are you", "how are u", "whats up", "what's up",
    "hi how are you", "hello how are you", "hey how are you",
}

_GREETING_WORDS = {
    "hi", "hello", "hey", "hii", "hiii", "heya", "hiya", "hola", "howdy",
    "yo", "sup", "namaste", "draco", "there", "sir", "bro", "good",
    "morning", "afternoon", "evening", "how", "are", "you", "u", "doing",
    "today", "whats", "what's", "up", "im", "i'm", "fine", "great",
    "thanks", "thank",
}

_NON_ANSWER_EXACT = {
    "ok", "okay", "k", "yes", "no", "yeah", "yep", "nope", "nah", "idk",
    "i dont know", "i don't know", "dont know", "don't know", "not sure",
    "nothing", "none", "skip", "pass", "next", "lol", "lmao", "hmm",
    "hm", "uh", "um", "test", "testing", "abc", "asdf", "qwerty",
    "maybe", "whatever", "bye", "stop", "quit", "exit", "bored",
}

_OFF_TOPIC_KEYWORDS = {
    "weather", "rain", "sunny", "temperature", "pizza", "biryani", "burger",
    "food", "lunch", "dinner", "breakfast", "coffee", "tea", "cricket",
    "football", "soccer", "movie", "movies", "netflix", "song", "songs",
    "music", "joke", "jokes", "funny", "game", "games", "pubg", "valorant",
    "sleep", "sleeping", "hungry", "holiday", "vacation", "weekend",
    "girlfriend", "boyfriend", "crush", "horoscope", "astrology",
}

_ON_TOPIC_KEYWORDS = {
    "project", "built", "build", "app", "application", "api", "apis",
    "database", "db", "dbms", "sql", "nosql", "python", "java", "c++",
    "javascript", "code", "coding", "function", "class", "object", "oop",
    "server", "client", "frontend", "backend", "fullstack", "data",
    "algorithm", "algorithms", "complexity", "table", "tables", "query",
    "queries", "test", "testing", "bug", "bugs", "error", "errors",
    "deploy", "deployment", "team", "work", "worked", "experience",
    "system", "architecture", "design", "model", "cache", "caching",
    "queue", "thread", "memory", "react", "flask", "django", "node",
    "html", "css", "git", "docker", "cloud", "aws", "service", "user",
    "users", "feature", "features", "performance", "latency", "security",
    "auth", "login", "normalize", "normal", "normalization", "foreign",
    "key", "keys", "index", "schema", "inheritance", "polymorphism",
    "encapsulation", "abstraction", "array", "list", "tree", "graph",
    "sort", "search", "hash", "stack", "heap", "time", "space", "http",
    "rest", "json", "endpoint", "pool", "pooling", "connection",
    "transaction", "acid", "join", "joins", "interview", "role",
    "challenge", "solved", "fixed", "implemented", "created", "developed",
    "managed", "led", "conflict", "deadline", "mistake", "strength",
    "weakness", "learned", "learn", "handled", "prevented", "canteen",
    "order", "orders", "menu", "price", "prices",
}

_PREFIX_PATTERNS = (
    r"^hello!\s*let's continue(?:\s+with\s+our\s+interview)?[:\s—-]*",
    r"^that\s+(?:sounds|seems)\s+(?:a\s+bit\s+)?off-topic[^—:-]*[—:-]\s*",
)


def _normalize_text(text):
    """Lowercase and strip punctuation for fast intent matching."""
    cleaned = re.sub(r"[^\w\s']", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_greeting(text):
    """Return True if the candidate's message is only a greeting/small talk."""
    norm = _normalize_text(text)
    if not norm:
        return False
    if norm in _GREETING_EXACT:
        return True
    words = norm.split()
    return len(words) <= 5 and all(w in _GREETING_WORDS for w in words)


def _is_off_topic(text):
    """Return True if the message is a non-answer or clearly off-topic chatter."""
    norm = _normalize_text(text)
    if not norm:
        return True
    if norm in _NON_ANSWER_EXACT:
        return True
    words = norm.split()
    word_set = set(words)
    if word_set & _ON_TOPIC_KEYWORDS:
        return False
    if len(words) <= 2:
        return True
    if word_set & _OFF_TOPIC_KEYWORDS:
        return True
    # Short unrelated questions to Draco (e.g. "who are you", "tell me something")
    if norm.startswith(("what is your", "who are you", "tell me a", "can you sing", "what's the")):
        return True
    return False


def _get_last_draco_question(session_data):
    """Extract the most recent question Draco asked so it can be continued/re-asked."""
    for turn in reversed(session_data.get("turns", [])):
        if turn.get("speaker") == "nova":
            content = (turn.get("content") or "").strip()
            for pat in _PREFIX_PATTERNS:
                content = re.sub(pat, "", content, flags=re.IGNORECASE).strip()
            if content:
                return content
    topic = session_data.get("current_topic") or session_data.get("focus_topic") or TOPIC_PRESETS[0]
    role = session_data.get("role_title") or ROLE_PRESETS[0]
    return (
        f"Let's practise for {role}. Tell me about a project you're proud of "
        f"related to {topic}, and I'll ask about the parts you actually built."
    )


def _next_topic_for_session(current_topic):
    """Advance to the next topic in TOPIC_PRESETS when current topic depth finishes."""
    try:
        idx = TOPIC_PRESETS.index(current_topic)
        return TOPIC_PRESETS[(idx + 1) % len(TOPIC_PRESETS)]
    except ValueError:
        return TOPIC_PRESETS[0]


def _fallback_followup(session_data, user_answer):
    """Deterministic, high-quality follow-up when Gemini API is unavailable."""
    phrase = extract_key_phrase(user_answer)
    current_topic = session_data["current_topic"]
    step = int(session_data.get("topic_step", 1))
    max_steps = int(session_data.get("topic_max_steps", 2))

    if step < max_steps:
        next_step = step + 1
        next_topic = current_topic
        reply = (
            f"You mentioned {phrase}. What exact trade-off or edge case "
            f"did you have to handle there, and how did you verify it worked?"
        )
    else:
        next_topic = _next_topic_for_session(current_topic)
        next_step = 1
        reply = (
            f"Got it — especially around {phrase}. Let's shift to {next_topic}: "
            f"how would you apply those same principles to a larger production scenario?"
        )

    return {
        "highlighted_phrase": phrase,
        "nova_reply": reply,
        "next_topic": next_topic,
        "depth_step": next_step,
    }


def _get_genai_client(api_key):
    """Return a cached google-genai Client for the given key (fast reuse)."""
    from google import genai

    client = _CLIENT_CACHE.get(api_key)
    # Re-instantiate if genai.Client was monkeypatched in tests
    if client is None or type(client) is not getattr(genai, "Client", type(client)):
        client = genai.Client(api_key=api_key)
        _CLIENT_CACHE[api_key] = client
    return client


def generate_draco_followup(session_data, user_answer, api_key=None):
    """
    Generate Draco's next follow-up question using instant local handling for
    greetings/off-topic replies and Gemini (`google-genai`) with fast timeout
    and deterministic fallback for technical answers.
    """
    current_topic = session_data["current_topic"]
    current_step = max(1, int(session_data.get("topic_step", 1)))

    if _is_greeting(user_answer):
        last_question = _get_last_draco_question(session_data)
        return {
            "highlighted_phrase": "",
            "nova_reply": f"Hello! Let's continue with our interview: {last_question}",
            "next_topic": current_topic,
            "depth_step": current_step,
        }

    if _is_off_topic(user_answer):
        last_question = _get_last_draco_question(session_data)
        return {
            "highlighted_phrase": "",
            "nova_reply": f"That seems off-topic for our interview. Let's stay focused — {last_question}",
            "next_topic": current_topic,
            "depth_step": current_step,
        }

    key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return _fallback_followup(session_data, user_answer)

    try:
        client = _get_genai_client(key)
        history_lines = [
            f"{t['speaker'].upper()}: {t['content']}"
            for t in session_data.get("turns", [])[-3:]
        ]
        prompt = (
            f"You are Draco, a sharp technical interviewer for '{session_data['role_title']}'.\n"
            f"Topic: {current_topic} "
            f"(step {current_step}/{session_data['topic_max_steps']}).\n"
            + ("\n".join(history_lines) + "\n" if history_lines else "")
            + f"Candidate: {user_answer}\n"
            "Rules: If Candidate only greets you, say 'Hello!' and repeat the last question. "
            "If Candidate is off-topic or unrelated to the question/role, politely say it is off-topic, "
            "ask the SAME question again, and keep next_topic and depth_step unchanged. "
            "Otherwise return JSON: `highlighted_phrase` (exact 2-5 words from Candidate), "
            "`nova_reply` (1 concise probing follow-up referencing that phrase), "
            "`next_topic`, `depth_step`."
        )

        def _call_model():
            return client.interactions.create(
                model=DRACO_GEMINI_MODEL,
                input=prompt,
                response_format=FOLLOWUP_JSON_SCHEMA,
            )

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_call_model)
            interaction = future.result(timeout=DRACO_TIMEOUT_SECONDS)

        raw_text = interaction.outputs[-1].text
        parsed = json.loads(raw_text)
        phrase = (parsed.get("highlighted_phrase") or "").strip() or extract_key_phrase(user_answer)
        reply = (parsed.get("nova_reply") or "").strip()
        if not reply:
            return _fallback_followup(session_data, user_answer)
        return {
            "highlighted_phrase": phrase,
            "nova_reply": reply,
            "next_topic": (parsed.get("next_topic") or session_data["current_topic"]).strip(),
            "depth_step": max(1, int(parsed.get("depth_step") or 1)),
        }
    except (FuturesTimeoutError, Exception):
        return _fallback_followup(session_data, user_answer)


generate_nova_followup = generate_draco_followup


def process_interview_turn(session_id, user_answer, elapsed_seconds, db_path):
    """Persist the user's answer and Draco's follow-up turn, returning the JSON payload."""
    session_data = get_interview_session(session_id, db_path)
    if not session_data:
        return None, "Interview session not found.", 404
    if session_data["status"] != "active":
        return None, "Interview session is already completed.", 400

    cleaned_answer = (user_answer or "").strip()
    if not cleaned_answer:
        return None, "Please enter or speak an answer before sending.", 400

    followup = generate_draco_followup(session_data, cleaned_answer)
    phrase = followup["highlighted_phrase"]
    nova_reply = followup["nova_reply"]
    next_topic = followup["next_topic"]
    depth_step = followup["depth_step"]
    max_steps = int(session_data.get("topic_max_steps", 2))
    next_turn_num = len(session_data["turns"]) + 1

    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO ai_interview_turns
                (session_id, turn_number, speaker, topic, content, highlighted_phrase, elapsed_seconds)
            VALUES (?, ?, 'user', ?, ?, ?, ?)
            """,
            (
                session_id,
                next_turn_num,
                session_data["current_topic"],
                cleaned_answer,
                phrase,
                int(elapsed_seconds or 0),
            ),
        )
        conn.execute(
            """
            INSERT INTO ai_interview_turns
                (session_id, turn_number, speaker, topic, content, highlighted_phrase, elapsed_seconds)
            VALUES (?, ?, 'nova', ?, ?, ?, ?)
            """,
            (
                session_id,
                next_turn_num + 1,
                next_topic,
                nova_reply,
                phrase,
                int(elapsed_seconds or 0),
            ),
        )
        conn.execute(
            """
            UPDATE ai_interview_sessions
            SET current_topic = ?, topic_step = ?
            WHERE id = ?
            """,
            (next_topic, depth_step, session_id),
        )

    return {
        "highlighted_phrase": phrase,
        "nova_reply": nova_reply,
        "current_topic": next_topic,
        "topic_step": depth_step,
        "topic_max_steps": max_steps,
        "topic_label": f"{next_topic}: Going deeper, {depth_step} of {max_steps}",
    }, None, 200


def handle_turn_request(session_id, db_path):
    """POST JSON endpoint for submitting an interview answer and receiving Nova's follow-up."""
    payload = request.get_json(silent=True) or {}
    answer = payload.get("answer", "")
    elapsed = payload.get("elapsed_seconds", 0)
    result, error, status_code = process_interview_turn(session_id, answer, elapsed, db_path)
    if error:
        return jsonify({"error": error}), status_code
    return jsonify(result), 200
