import base64
import csv
import io
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.dependencies import get_scoping_service
from app.main import app
from app.services.scoping_service import ScopingConflictError, ScopingService


def _make_bib(
    count: int, *, include_dup: bool = False, include_no_abs: bool = False
) -> str:
    entries: list[str] = []
    for i in range(1, count + 1):
        entries.append(
            f"""
            @article{{p{i},
              title = {{Study Number {i}}},
              author = {{Smith, Alice and Doe, Bob}},
              year = {{202{i % 5}}},
              doi = {{10.1000/study.{i}}},
              abstract = {{Abstract for study number {i} covering {i * 10} participants.}}
            }}
            """
        )
    if include_dup:
        entries.append(
            """
            @article{p1_dup,
              title = {Study Number 1},
              doi = {10.1000/STUDY.1},
              abstract = {Short dup.}
            }
            """
        )
    if include_no_abs:
        entries.append(
            """
            @article{noabs1,
              title = {Missing Abstract Study},
              doi = {10.1000/noabs.1},
              abstract = {N/A}
            }
            """
        )
    return "\n".join(entries)


class TestScopingService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / ".scoping_reviews.db"
        self.mock_llm = MagicMock()
        self.svc = ScopingService(
            db_path=self.db_path,
            llm_service=self.mock_llm,
            qa_workers=2,
            screening_workers=2,
        )
        self.client = TestClient(app)
        app.dependency_overrides[get_scoping_service] = lambda: self.svc

    def tearDown(self):
        self.svc.wait_for_idle(timeout=5.0)
        app.dependency_overrides.pop(get_scoping_service, None)
        self.tmp.cleanup()

    def test_create_session_ris_base64_and_bib_dedupe_quarantine_and_crud(self):
        ris_bytes = (
            "TY  - JOUR\n"
            "TI  - Caf\xe9 Review\n"
            "AU  - Lee, Anna\n"
            "PY  - 2024\n"
            "DO  - 10.1000/cafe\n"
            "AB  - Summary of cafe study.\n"
            "ER  - \n\n"
            "TY  - JOUR\n"
            "TI  - No Abstract RIS\n"
            "DO  - 10.1000/noabs\n"
            "ER  - \n"
        ).encode("cp1252")
        b64 = base64.b64encode(ris_bytes).decode("ascii")

        ris_resp = self.client.post(
            "/api/scoping/sessions",
            json={
                "name": "Cafe RIS",
                "filename": "cafe.ris",
                "content_base64": b64,
                "questions": [{"question": "What is the study type?"}],
            },
        )
        self.assertEqual(ris_resp.status_code, 201)
        ris_sess = ris_resp.json()
        self.assertEqual(ris_sess["source_format"], "ris")
        self.assertEqual(ris_sess["import_stats"]["eligible_count"], 1)
        self.assertEqual(ris_sess["import_stats"]["no_abstract_count"], 1)

        bib_resp = self.client.post(
            "/api/scoping/sessions",
            json={
                "name": "Bib Review",
                "filename": "refs.bib",
                "content": _make_bib(2, include_dup=True, include_no_abs=True),
                "questions": [{"question": "How many participants?"}],
                "lookahead": 3,
            },
        )
        self.assertEqual(bib_resp.status_code, 201)
        bib_sess = bib_resp.json()
        self.assertEqual(bib_sess["source_format"], "bib")
        self.assertEqual(bib_sess["import_stats"]["total_parsed"], 4)
        self.assertEqual(bib_sess["import_stats"]["duplicates_removed"], 1)
        self.assertEqual(bib_sess["import_stats"]["eligible_count"], 2)
        self.assertEqual(bib_sess["import_stats"]["no_abstract_count"], 1)

        listed = self.client.get("/api/scoping/sessions")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()), 2)

        fetched = self.client.get(f"/api/scoping/sessions/{bib_sess['id']}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["name"], "Bib Review")

        deleted = self.client.delete(f"/api/scoping/sessions/{ris_sess['id']}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(
            self.client.get(f"/api/scoping/sessions/{ris_sess['id']}").status_code, 404
        )

    def test_stage_a_coarse_screening_and_conflict_guard(self):
        sess = self.svc.create_session(
            name="Screen Test",
            filename="refs.bib",
            content=_make_bib(3),
        )
        sid = sess["id"]

        # Empty query rejected with 422
        self.assertEqual(
            self.client.post(
                f"/api/scoping/sessions/{sid}/screen", json={}
            ).status_code,
            422,
        )

        gate = threading.Event()
        entered = threading.Event()

        def fake_chat(prompt: str, temperature: float = 0.1, model: str | None = None):
            entered.set()
            gate.wait(timeout=5.0)
            return {"1": "related", "2": "uncertain", "3": "unrelated"}

        self.mock_llm.chat_json.side_effect = fake_chat

        started = self.client.post(
            f"/api/scoping/sessions/{sid}/screen",
            json={"query": "crop yield"},
        )
        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["screening_status"], "running")
        try:
            self.assertTrue(entered.wait(timeout=5.0))

            # Second concurrent screen raises 409 Conflict without releasing the lock
            conflict = self.client.post(
                f"/api/scoping/sessions/{sid}/screen",
                json={"query": "crop yield"},
            )
            self.assertEqual(conflict.status_code, 409)
            with self.assertRaises(ScopingConflictError):
                self.svc.start_coarse_screening(sid, query="crop yield")
        finally:
            gate.set()
            self.svc.wait_for_idle(timeout=5.0)

        status = self.client.get(f"/api/scoping/sessions/{sid}/status").json()
        self.assertEqual(status["screening_status"], "done")
        self.assertEqual(status["screening_done"], 3)
        self.assertEqual(status["counts"]["related"], 1)
        self.assertEqual(status["counts"]["uncertain"], 1)
        self.assertEqual(status["counts"]["unrelated"], 1)

    def test_stage_b_lookahead_sliding_window_question_edit_and_rerun(self):
        call_lock = threading.Lock()
        qa_calls: list[str] = []

        def fake_qa(prompt: str, temperature: float = 0.1, model: str | None = None):
            with call_lock:
                marker = f"call-{len(qa_calls) + 1}"
                qa_calls.append(marker)
            return {
                "answers": [
                    {
                        "question_id": "q1",
                        "answer": f"Empirical ({marker})",
                        "selected_options": [],
                        "status": "found",
                        "quote": "Abstract for study number.",
                        "page": None,
                        "source": "abstract",
                    }
                ]
            }

        self.mock_llm.chat_json.side_effect = fake_qa

        sess = self.svc.create_session(
            name="Lookahead Test",
            filename="refs.bib",
            content=_make_bib(6, include_no_abs=True),
            questions=[{"question": "What is the study type?"}],
            lookahead=3,
        )
        sid = sess["id"]

        # Queue fetch triggers ONLY lookahead=3 items (not all 6)
        q_resp = self.client.get(f"/api/scoping/sessions/{sid}/queue")
        self.assertEqual(q_resp.status_code, 200)
        self.assertEqual(q_resp.json()["prefetched_started"], 3)
        self.svc.wait_for_idle(timeout=5.0)
        self.assertEqual(len(qa_calls), 3)

        queue_data = self.svc.get_queue(sid, trigger_prefetch=False)
        assert queue_data is not None
        items = queue_data["items"]
        done_ids = [i["id"] for i in items if i["qa_status"] == "done"]
        pending_ids = [i["id"] for i in items if i["qa_status"] == "pending"]
        self.assertEqual(len(done_ids), 3)
        self.assertEqual(len(pending_ids), 3)

        # Deciding item #1 advances look-ahead to trigger item #4
        decide_resp = self.client.post(
            f"/api/scoping/sessions/{sid}/items/{items[0]['id']}/decide",
            json={
                "decision": "include",
                "user_answers": {"q1": "Systematic Review (edited)"},
                "user_note": "Strong match.",
            },
        )
        self.assertEqual(decide_resp.status_code, 200)
        self.assertEqual(decide_resp.json()["prefetched_started"], 1)
        self.svc.wait_for_idle(timeout=5.0)
        self.assertEqual(len(qa_calls), 4)

        # Editing questions resets unreviewed items (#2, #3, #4) while preserving decided item #1
        patch_resp = self.client.patch(
            f"/api/scoping/sessions/{sid}",
            json={"questions": [{"question": "How many participants were enrolled?"}]},
        )
        self.assertEqual(patch_resp.status_code, 200)
        all_queue = self.svc.get_queue(sid, decision="all", trigger_prefetch=False)
        assert all_queue is not None
        all_items = all_queue["items"]
        by_id = {i["id"]: i for i in all_items}
        self.assertEqual(by_id[items[0]["id"]]["user_decision"], "include")
        self.assertEqual(by_id[items[0]["id"]]["qa_status"], "done")
        self.assertTrue(by_id[items[0]["id"]]["qa_stale"])
        self.assertEqual(by_id[items[1]["id"]]["qa_status"], "pending")
        self.assertEqual(by_id[items[2]["id"]]["qa_status"], "pending")
        self.assertEqual(by_id[items[3]["id"]]["qa_status"], "pending")

        # Explicit rerun on eligible item succeeds; rerun on no_abstract returns 422
        rerun_ok = self.client.post(
            f"/api/scoping/sessions/{sid}/items/{items[0]['id']}/rerun"
        )
        self.assertEqual(rerun_ok.status_code, 202)
        self.svc.wait_for_idle(timeout=5.0)
        self.assertEqual(len(qa_calls), 5)

        quarantined = self.client.get(
            f"/api/scoping/sessions/{sid}/queue?include_no_abstract=true&decision=all"
        ).json()["items"]
        self.assertEqual(len(quarantined), 1)
        rerun_bad = self.client.post(
            f"/api/scoping/sessions/{sid}/items/{quarantined[0]['id']}/rerun"
        )
        self.assertEqual(rerun_bad.status_code, 422)

    def test_restart_recovery_resets_running_jobs(self):
        sess = self.svc.create_session(
            name="Recovery Test",
            filename="refs.bib",
            content=_make_bib(2),
            questions=[{"question": "Study type?"}],
        )
        sid = sess["id"]

        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "UPDATE scoping_sessions SET screening_status = 'running' WHERE id = ?",
            (sid,),
        )
        conn.execute(
            "UPDATE scoping_items SET qa_status = 'running' WHERE session_id = ?",
            (sid,),
        )
        conn.commit()
        conn.close()

        restarted = ScopingService(db_path=self.db_path, llm_service=self.mock_llm)
        restarted_sess = restarted.get_session(sid)
        assert restarted_sess is not None
        self.assertEqual(restarted_sess["screening_status"], "idle")
        restarted_queue = restarted.get_queue(sid, trigger_prefetch=False)
        assert restarted_queue is not None
        items = restarted_queue["items"]
        self.assertTrue(all(i["qa_status"] == "pending" for i in items))

    def test_exports_csv_and_filtered_ris(self):
        ris_raw = (
            "TY  - CONF\n"
            "TI  - Included Raw RIS\n"
            "AU  - Alice, A.\n"
            "PY  - 2024\n"
            "DO  - 10.1000/inc\n"
            "AB  - Included abstract.\n"
            "ER  - \n\n"
            "TY  - JOUR\n"
            "TI  - Excluded Raw RIS\n"
            "DO  - 10.1000/exc\n"
            "AB  - Excluded abstract.\n"
            "ER  - \n\n"
            "TY  - JOUR\n"
            "TI  - Quarantined Paper\n"
            "DO  - 10.1000/quar\n"
            "ER  - \n"
        )
        self.mock_llm.chat_json.return_value = {
            "answers": [
                {
                    "question_id": "q1",
                    "answer": "LLM Answer",
                    "selected_options": [],
                    "status": "found",
                    "quote": "Verbatim quote.",
                    "page": None,
                    "source": "abstract",
                }
            ]
        }

        sess = self.svc.create_session(
            name="Export Test",
            filename="export.ris",
            content=ris_raw,
            questions=[{"question": "What is the study type?"}],
            lookahead=2,
        )
        sid = sess["id"]
        self.svc.get_queue(sid)
        self.svc.wait_for_idle(timeout=5.0)

        queue_data = self.svc.get_queue(sid, trigger_prefetch=False)
        assert queue_data is not None
        items = queue_data["items"]
        self.svc.decide_item(
            sid,
            items[0]["id"],
            decision="include",
            user_answers={"q1": "User Override Answer"},
            user_note="Keep for synthesis",
        )
        self.svc.decide_item(sid, items[1]["id"], decision="exclude")

        csv_resp = self.client.get(f"/api/scoping/sessions/{sid}/export/csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp.headers["content-type"])
        rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["user_decision"], "include")
        self.assertEqual(rows[0]["q1_answer"], "User Override Answer")
        self.assertEqual(rows[0]["q1_status"], "found")
        self.assertEqual(rows[0]["q1_quote"], "Verbatim quote.")
        self.assertEqual(rows[0]["user_note"], "Keep for synthesis")
        self.assertEqual(rows[1]["user_decision"], "exclude")
        self.assertEqual(rows[1]["q1_answer"], "LLM Answer")
        self.assertEqual(rows[2]["is_no_abstract"], "1")

        inc_ris = self.client.get(
            f"/api/scoping/sessions/{sid}/export/ris?decision=include"
        )
        self.assertEqual(inc_ris.status_code, 200)
        self.assertIn("TY  - CONF", inc_ris.text)
        self.assertIn("Included Raw RIS", inc_ris.text)
        self.assertNotIn("Excluded Raw RIS", inc_ris.text)

        exc_ris = self.client.get(
            f"/api/scoping/sessions/{sid}/export/ris?decision=exclude"
        )
        self.assertEqual(exc_ris.status_code, 200)
        self.assertIn("Excluded Raw RIS", exc_ris.text)
        self.assertNotIn("Included Raw RIS", exc_ris.text)

        no_abs_ris = self.client.get(
            f"/api/scoping/sessions/{sid}/export/ris?decision=no_abstract"
        )
        self.assertEqual(no_abs_ris.status_code, 200)
        self.assertIn("Quarantined Paper", no_abs_ris.text)
