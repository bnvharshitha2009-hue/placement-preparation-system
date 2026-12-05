"""
tests/test_ai_assistant.py
==========================
Automated tests for the Ai assistant ("Nova — Your AI Interviewer") module.
"""

import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import database
from app import create_app
from modules import ai_assistant as aia


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test_ai_assistant.db")
    database.init_db(path)
    return path


@pytest.fixture
def client(db_path):
    app = create_app({"TESTING": True, "DATABASE": db_path})
    return app.test_client()


class TestPart1SetupAndNavigation:
    def test_tables_created(self, db_path):
        with database.db_session(db_path) as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        names = {r["name"] for r in rows}
        assert "ai_interview_sessions" in names
        assert "ai_interview_turns" in names
        assert "ai_interview_reports" in names

    def test_ai_assistant_tab_in_sidebar(self, client):
        home = client.get("/").get_data(as_text=True)
        assert "Ai assistant" in home
        assert "/ai-assistant" in home

    def test_landing_page_renders_nova_hero_and_setup(self, client):
        resp = client.get("/ai-assistant")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "An interviewer that listens to the answer." in html
        assert "Draco" in html
        assert "A real conversation" in html
        assert "Follow-ups from your own words" in html
        assert "A report that says what to fix" in html
        assert "Python Developer: Freshers" in html

    def test_create_interview_session_and_redirect(self, client, db_path):
        resp = client.post(
            "/ai-assistant",
            data={
                "role_title": "Python Developer: Freshers",
                "focus_topic": "DBMS",
                "duration_minutes": "20",
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "Python Developer: Freshers" in html
        assert "DBMS: Going deeper, 1 of 2" in html

        sessions = aia.list_interview_sessions(db_path=db_path)
        assert len(sessions) == 1
        assert sessions[0]["role_title"] == "Python Developer: Freshers"
        assert sessions[0]["focus_topic"] == "DBMS"
        assert sessions[0]["duration_minutes"] == 20

    def test_missing_session_redirects_safely(self, client):
        resp = client.get("/ai-assistant/session/9999", follow_redirects=True)
        assert resp.status_code == 200
        assert "Interview session not found." in resp.get_data(as_text=True)


class TestPart2VideoCallStageUI:
    def test_video_stage_renders_controls_and_elements(self, client):
        resp = client.post(
            "/ai-assistant",
            data={
                "role_title": "Full Stack Developer",
                "focus_topic": "APIs & Backend",
                "duration_minutes": "20",
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert 'id="ai-video-stage"' in html
        assert "Recording" in html
        assert "00:00 / 20:00" in html
        assert "Draco (AI interviewer)" in html
        assert "You" in html
        assert 'id="toggle-mic-btn"' in html
        assert 'id="toggle-captions-btn"' in html
        assert 'id="toggle-notes-btn"' in html
        assert 'id="leave-interview-btn"' in html
        assert "ai_assistant.js" in html

    def test_leave_button_marks_session_completed(self, client, db_path):
        sid = aia.create_interview_session(db_path, role_title="Data Analyst")
        resp = client.post(f"/ai-assistant/session/{sid}/finish", follow_redirects=True)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "Completed" in html
        session_data = aia.get_interview_session(sid, db_path)
        assert session_data["status"] == "completed"


class TestPart3FollowupEngine:
    def test_extract_key_phrase_from_user_words(self):
        answer = (
            "To stop duplicate data. In my canteen app, splitting orders from menu items "
            "fixed prices going out of sync."
        )
        phrase = aia.extract_key_phrase(answer)
        assert "prices going out of sync" in phrase.lower()

    def test_turn_endpoint_saves_turns_and_advances_depth(self, client, db_path, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        sid = aia.create_interview_session(
            db_path, role_title="Python Developer: Freshers", focus_topic="DBMS"
        )
        resp1 = client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={
                "answer": "In my canteen app, splitting orders from menu items fixed prices going out of sync.",
                "elapsed_seconds": 75,
            },
        )
        assert resp1.status_code == 200
        data1 = resp1.get_json()
        assert "prices going out of sync" in data1["highlighted_phrase"].lower()
        assert "DBMS: Going deeper, 2 of 2" == data1["topic_label"]
        assert "prices going out of sync" in data1["nova_reply"].lower()

        # Second turn completes depth 2 of 2 and transitions to next topic
        resp2 = client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={
                "answer": "Third normal form removed transitive dependencies and kept the foreign keys clean.",
                "elapsed_seconds": 140,
            },
        )
        assert resp2.status_code == 200
        data2 = resp2.get_json()
        assert data2["topic_step"] == 1
        assert data2["current_topic"] != "DBMS"

        session_data = aia.get_interview_session(sid, db_path)
        assert len(session_data["turns"]) == 5  # 1 opening + 2 user + 2 nova

    def test_empty_answer_rejected_with_400(self, client, db_path):
        sid = aia.create_interview_session(db_path)
        resp = client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={"answer": "   ", "elapsed_seconds": 10},
        )
        assert resp.status_code == 400
        assert "error" in resp.get_json()

    def test_gemini_followup_path_with_mocked_client(self, monkeypatch):
        class FakeOutput:
            text = (
                '{"highlighted_phrase": "connection pooling", '
                '"nova_reply": "You mentioned connection pooling. How did you size the pool under peak load?", '
                '"next_topic": "DBMS", "depth_step": 2}'
            )

        class FakeInteraction:
            outputs = [FakeOutput()]

        class FakeInteractions:
            def create(self, **kwargs):
                return FakeInteraction()

        class FakeClient:
            def __init__(self, api_key=None):
                self.interactions = FakeInteractions()

        import sys as _sys
        import types

        fake_genai = types.SimpleNamespace(Client=FakeClient)
        fake_google = types.SimpleNamespace(genai=fake_genai)
        monkeypatch.setitem(_sys.modules, "google", fake_google)
        monkeypatch.setitem(_sys.modules, "google.genai", fake_genai)

        result = aia.generate_nova_followup(
            {
                "role_title": "Python Developer: Freshers",
                "current_topic": "DBMS",
                "topic_step": 1,
                "topic_max_steps": 2,
                "turns": [],
            },
            "We used connection pooling to reduce latency.",
            api_key="fake-test-key",
        )
        assert result["highlighted_phrase"] == "connection pooling"
        assert "connection pooling" in result["nova_reply"]
        assert result["depth_step"] == 2


class TestPart4DiagnosticReport:
    def test_finish_generates_and_renders_diagnostic_report(self, client, db_path, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        sid = aia.create_interview_session(
            db_path, role_title="Python Developer: Freshers", focus_topic="DBMS"
        )
        client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={
                "answer": "In my canteen app, splitting orders from menu items fixed prices going out of sync.",
                "elapsed_seconds": 95,
            },
        )
        client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={
                "answer": "We used foreign key constraints and third normal form to prevent duplicate updates.",
                "elapsed_seconds": 180,
            },
        )

        resp = client.post(f"/ai-assistant/session/{sid}/finish", follow_redirects=True)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)

        assert 'id="ai-diagnostic-report"' in html
        assert "Confidence" in html
        assert "Clarity" in html
        assert "Presence" in html
        assert "Depth on Each Topic" in html
        assert "What to Fix" in html
        assert "Moments to Rewatch" in html
        assert "01:35" in html

        report = aia.get_interview_report(sid, db_path)
        assert report is not None
        assert 0 <= report["overall_score"] <= 100
        assert len(report["moments"]) == 2
        assert len(report["fixes"]) >= 1


class TestPart5IntegrationAndE2E:
    def test_recommended_topics_from_skill_assessments(self, db_path):
        from modules import assessment as am

        saved = am.save_assessment(
            {"name": "Harjun", "email": "harjun@example.com", "branch": "CSE", "year": 4},
            {"aptitude": 4, "coding": 2, "technical": 1, "hr": 5},
            db_path,
        )
        sid = saved["student_id"]
        recs = aia.get_recommended_focus_topics(sid, db_path)
        assert len(recs) >= 1
        assert all(r["skill_gap"] > 0 for r in recs)

    def test_full_e2e_interview_flow_logs_practice_result(self, client, db_path, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        from modules import assessment as am

        saved = am.save_assessment(
            {"name": "Harjun", "email": "harjun.e2e@example.com", "branch": "CSE", "year": 4},
            {"aptitude": 3, "coding": 2, "technical": 2, "hr": 4},
            db_path,
        )
        student_id = saved["student_id"]

        session_id = aia.create_interview_session(
            db_path,
            role_title="Python Developer: Freshers",
            focus_topic="DBMS",
            duration_minutes=20,
            student_id=student_id,
        )

        # Submit two conversational turns
        r1 = client.post(
            f"/ai-assistant/session/{session_id}/turn",
            json={"answer": "I built a canteen app and fixed prices going out of sync.", "elapsed_seconds": 45},
        )
        assert r1.status_code == 200

        r2 = client.post(
            f"/ai-assistant/session/{session_id}/turn",
            json={"answer": "Normalizing order_items separated historical prices from live menu prices.", "elapsed_seconds": 90},
        )
        assert r2.status_code == 200

        # Finish interview -> creates report & logs practice_results
        fin = client.post(f"/ai-assistant/session/{session_id}/finish", follow_redirects=True)
        assert fin.status_code == 200
        assert "Diagnostic Report" in fin.get_data(as_text=True)

        row = database.fetch_one(
            "SELECT * FROM practice_results WHERE student_id = ? AND category = 'AI Interview'",
            (student_id,),
            db_path=db_path,
        )
        assert row is not None
        assert row["topic"] == "DBMS"
        assert row["max_score"] == 100


class TestPart6GreetingOffTopicAndIsolation:
    def test_greeting_says_hello_continues_question_immediately(self, client, db_path, monkeypatch):
        # Even if GEMINI_API_KEY is set, greeting must respond immediately without calling Gemini
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-should-not-be-called")
        sid = aia.create_interview_session(
            db_path, role_title="Python Developer: Freshers", focus_topic="DBMS"
        )
        resp = client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={"answer": "hi", "elapsed_seconds": 5},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["nova_reply"].lower().startswith("hello!")
        assert "DBMS" in data["nova_reply"]
        assert "Tell me about a project you're proud of" in data["nova_reply"]
        assert data["topic_step"] == 1
        assert data["current_topic"] == "DBMS"

    def test_off_topic_reasks_same_question_immediately(self, client, db_path, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-should-not-be-called")
        sid = aia.create_interview_session(
            db_path, role_title="Full Stack Developer", focus_topic="APIs & Backend"
        )
        resp = client.post(
            f"/ai-assistant/session/{sid}/turn",
            json={"answer": "I like eating pizza and watching cricket", "elapsed_seconds": 12},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert "off-topic" in data["nova_reply"].lower()
        assert "Tell me about a project you're proud of" in data["nova_reply"]
        assert data["topic_step"] == 1
        assert data["current_topic"] == "APIs & Backend"

    def test_unauthenticated_ai_assistant_does_not_show_previous_sessions(self, client, db_path):
        from modules import assessment as am

        saved = am.save_assessment(
            {"name": "Previous User", "email": "prev@example.com", "branch": "IT", "year": 3},
            {"aptitude": 3, "coding": 3, "technical": 3, "hr": 3},
            db_path,
        )
        aia.create_interview_session(
            db_path,
            role_title="Secret Previous Role",
            focus_topic="DBMS",
            student_id=saved["student_id"],
        )
        html = client.get("/ai-assistant").get_data(as_text=True)
        assert "Secret Previous Role" not in html
        assert "0 total" in html
