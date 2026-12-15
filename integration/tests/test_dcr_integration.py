import json
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dcr_integration as dcr
import dcr_decision

class Response:
    def __init__(self, value):
        self.value = value

    def raise_for_status(self):
        pass

    def json(self):
        return self.value


class SiddhiDecisionTests(unittest.TestCase):
    def test_decision_validation(self):
        decision = {
            "threshold": 143, "maximum": 150, "non_increasing_count": 0,
            "below_threshold_count": 0, "above_threshold": True, "peak": False,
            "close": False, "approve": True,
            "verification": {"passed": True, "checks": {}},
        }
        response = lambda value: Response({"event": {"decision_json": json.dumps(value)}})
        with patch.object(dcr_decision.requests, "post", return_value=response(decision)):
            self.assertEqual(dcr_decision.evaluate_observation("30336", 150, "timestamp"), decision)
        for key, value in (("threshold", None), ("approve", "false"), ("non_increasing_count", -1)):
            with self.subTest(key=key), patch.object(
                dcr_decision.requests, "post", return_value=response({**decision, key: value})
            ):
                with self.assertRaises(ValueError):
                    dcr_decision.evaluate_observation("30336", 150, "timestamp")


class DcrIntegrationTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(dcr.dcr_bp)
        app.testing = True
        self.client = app.test_client()
        dcr.dcr_simulations.clear()
        dcr.dcr_lifecycles.clear()
        self.graphs = {
            "chosen": {"id": 42, "simulations": {}},
            "default": {"id": 11, "simulations": {}},
        }
        self.callbacks = []
        self.created = []
        self.status = "finished"

    def get(self, url, **kwargs):
        if url.endswith("/graphs"):
            return Response(self.graphs)
        if "state?" in url:
            return Response([{"event": {"id": "step", "enabled": True}}])
        return Response({"status": self.status})

    def post(self, url, json, **kwargs):
        if url.endswith("/simulations"):
            self.created.append(json)
            self.graphs[json["graph_title"]]["simulations"][json["simulation_title"]] = 1
            return Response({"name": json["reference_name"]})
        if url == dcr.SIDDHI_CALLBACK_URL:
            self.callbacks.append(json)
        return Response({})

    def start(self, payload):
        with patch.object(dcr, "DCR_GRAPH_TITLE", "default"):
            return self.client.post("/start_dcr_case", json=payload)

    def test_graph_title_flat_and_nested(self):
        with patch.object(dcr.requests, "get", side_effect=self.get), \
             patch.object(dcr.requests, "post", side_effect=self.post):
            for case, payload in (
                ("flat", {"order_id": "flat", "graph_title": "chosen"}),
                ("nested", {"event": {"order_id": "nested", "graph_title": "chosen"}}),
                ("default", {"event": {"order_id": "default", "graph_title": ""}}),
            ):
                with self.subTest(case=case):
                    result = self.start(payload)
                    self.assertEqual(result.status_code, 202)
                    self.assertEqual(
                        self.created[-1]["graph_title"],
                        "default" if case == "default" else "chosen",
                    )

    def test_no_finished_at_creation(self):
        with patch.object(dcr.requests, "get", side_effect=self.get), \
             patch.object(dcr.requests, "post", side_effect=self.post):
            result = self.start({"order_id": "case", "graph_title": "chosen"})
        self.assertEqual(result.status_code, 202)
        self.assertTrue(result.json["accepting"])
        self.assertEqual(result.json["status"], "running")
        self.assertEqual([item["status"] for item in self.callbacks], ["running"])

    def test_finished_logged_once(self):
        with patch.object(dcr.requests, "get", side_effect=self.get), \
             patch.object(dcr.requests, "post", side_effect=self.post):
            self.start({"order_id": "case", "graph_title": "chosen"})
            lifecycle = dcr.dcr_lifecycles["case"]
            lifecycle.event_history.append(dcr.DCR_RULES["peak"])
            with self.client.application.app_context():
                dcr.close_episode("case", "test")
                dcr.close_episode("case", "test")
        self.assertEqual([item["status"] for item in self.callbacks].count("finished"), 1)

    def test_closed_case_is_not_finished_when_graph_is_not_accepting(self):
        self.status = "running"
        with patch.object(dcr.requests, "get", side_effect=self.get), \
             patch.object(dcr.requests, "post", side_effect=self.post):
            self.start({"order_id": "case", "graph_title": "chosen"})
            lifecycle = dcr.dcr_lifecycles["case"]
            lifecycle.event_history.append(dcr.DCR_RULES["peak"])
            with self.client.application.app_context():
                dcr.close_episode("case", "test")
        self.assertTrue(lifecycle.closed)
        self.assertEqual(lifecycle.status, "running")
        self.assertNotIn("finished", [item["status"] for item in self.callbacks])

    def test_manual_event_request_is_rejected(self):
        response = self.client.post("/dcr_event", json={"order_id": "case", "event_id": "step"})
        self.assertEqual(response.status_code, 400)

    def test_malformed_observation_timestamp_is_bad_request(self):
        response = self.client.post("/dcr_observation", json={
            "station_id": "30336", "sea_level_cm": 150, "observed_at": "not-a-time",
        })
        self.assertEqual(response.status_code, 400)


class ObservationTests(DcrIntegrationTests):
    def setUp(self):
        super().setUp()
        dcr.station_episodes.clear()
        dcr.station_last_observation.clear()
        dcr.station_locks.clear()
        dcr.dcr_starts.clear()
        dcr.dcr_start_errors.clear()
        dcr.latest_observation.clear()
        dcr.demo_status.update(state="idle", message="Ready to run a demo.")
        self.observation_base = datetime.now(timezone.utc) - timedelta(seconds=20)
        self.executions = []
        self.commands = []
        self.patches = [
            patch.object(dcr, "DCR_GRAPH_TITLE", "default"),
            patch.object(dcr, "evaluate_observation", side_effect=self.decision),
            patch.object(dcr, "schedule_idle_close"),
            patch.object(dcr.requests, "get", side_effect=self.graph_get),
            patch.object(dcr.requests, "post", side_effect=self.graph_post),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def decision(self, station, value, timestamp, lifecycle=None, idle=False):
        if station != "30336":
            raise ValueError("No threshold mapping")
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(timestamp.replace("Z", "+00:00"))).total_seconds()
        checks = {
            "numeric": True, "plausible_range": -500 <= value <= 1000,
            "fresh_timestamp": 0 <= age <= 1800, "station_in_threshold_csv": True,
        }
        previous = lifecycle.maximum if lifecycle else None
        maximum = max(previous, value) if previous is not None else value
        peak_count = (lifecycle.non_increasing_count + 1 if lifecycle else 1) if previous is not None and value <= previous else 0
        below = (lifecycle.below_threshold_count + 1 if lifecycle else 1) if value < 143 else 0
        passed = all(checks.values())
        return {
            "threshold": 143.0, "maximum": maximum, "non_increasing_count": peak_count,
            "below_threshold_count": below, "above_threshold": value > 143,
            "peak": peak_count >= 2, "close": idle or below >= 2,
            "approve": passed and value > 143,
            "verification": {"checks": checks, "passed": passed, "age_seconds": age},
        }

    def graph_get(self, url, **kwargs):
        done = set(self.executions)
        if "A3" not in done:
            pending, available = ["A3"], ["A3"]
        elif "A4" not in done:
            pending, available = ["A4"], ["A4"]
        elif "A7" not in done:
            pending, available = [], ["A7"]
        elif "A9" not in done:
            pending, available = ["A9"], ["A9"]
        elif not ({"A10", "A11"} & done):
            pending, available = ["A10", "A11"], ["A10", "A11"]
        elif "A11" in done:
            pending, available = [], []
        else:
            next_event = next((e for e in dcr.DCR_RULES["declaration"] if e not in done), None)
            available = [next_event] if next_event else []
            pending = [] if next_event in ("A15", "A45") else available
        if url.endswith("/pending"):
            return Response([{"event": {"id": e, "enabled": True}} for e in pending])
        if url.endswith("/available") or "state?" in url:
            return Response([{"event": {"id": e, "label": "High water hits a coastal stretch" if e == "A3" else e, "enabled": True}} for e in available])
        if url.endswith("/graphs"):
            return Response(self.graphs)
        accepting = "A4" in done and ("A7" not in done or "A11" in done or "A45" in done)
        return Response({"status": "finished" if accepting else "running"})

    def graph_post(self, url, json, **kwargs):
        if url == dcr.DCR_COMMAND_URL:
            if json["action"] == "StartDcrCase":
                result = self.client.post("/start_dcr_case", json={"event": json})
                self.assertEqual(result.status_code, 202)
                return Response({})
            self.commands.append(json)
            return Response({})
        if url.endswith("/simulations"):
            return self.post(url, json, **kwargs)
        if url.endswith("/events"):
            event = json["event_ids"][0]
            self.executions.append(event)
            return Response({})
        return self.post(url, json, **kwargs)

    def observation(self, value, minute, source=None):
        result = self.client.post("/dcr_observation", json={
            "station_id": "30336",
            "sea_level_cm": value,
            "observed_at": (self.observation_base + timedelta(seconds=minute)).isoformat(),
            "source_system": source,
        })
        while self.commands:
            command = self.commands.pop(0)
            response = self.client.post("/dcr_event", json={"event": command})
            self.assertEqual(response.status_code, 202)
        return result

    def test_automatic_approval_and_single_finish(self):
        for minute, value in enumerate((100, 150, 149, 148, 147, 140, 130)):
            self.assertEqual(self.observation(value, minute).status_code, 202)
        case_id = dcr.station_episodes["30336"]
        self.assertEqual(self.executions, ["A3", "A4", "A7", "A9", "A10"] + dcr.DCR_RULES["declaration"])
        self.assertTrue(dcr.dcr_lifecycles[case_id].closed)
        self.assertEqual([c["status"] for c in self.callbacks].count("finished"), 1)
        self.assertEqual(self.observation(130, 6).json["status"], "duplicate_or_old")
        decisions = [json.loads(c["payload"]) for c in self.callbacks]
        self.assertTrue(any(d.get("rule_matched") == "demo_approve" and d["verification"]["passed"] for d in decisions))

    def test_stale_observation_rejects_without_declaration(self):
        self.observation_base -= timedelta(hours=1)
        for minute, value in enumerate((150, 149, 148, 147, 140, 130)):
            self.assertEqual(self.observation(value, minute).status_code, 202)
        self.assertEqual(self.executions, ["A3", "A4", "A7", "A9", "A11"])
        self.assertEqual([c["status"] for c in self.callbacks].count("finished"), 1)
        decisions = [json.loads(c["payload"]) for c in self.callbacks]
        rejection = next(d for d in decisions if d.get("rule_matched") == "demo_reject")
        self.assertFalse(rejection["verification"]["checks"]["fresh_timestamp"])

    def test_implausible_observation_rejects_without_declaration(self):
        for minute, value in enumerate((150, 149, 148, 1500)):
            self.observation(value, minute)
        self.assertEqual(self.executions, ["A3", "A4", "A7", "A9", "A11"])
        payload = next(
            data for c in self.callbacks
            if (data := json.loads(c["payload"])).get("executed_event_id") == "A11"
        )
        self.assertFalse(payload["verification"]["checks"]["plausible_range"])
        self.assertNotIn("A10", self.executions)

    def test_unavailable_verification_does_not_execute(self):
        original = self.graph_get

        def without_a9(url, **kwargs):
            if url.endswith("/available") and "A7" in self.executions:
                return Response([])
            return original(url, **kwargs)

        with patch.object(dcr.requests, "get", side_effect=without_a9):
            for minute, value in enumerate((150, 149, 148, 147)):
                self.observation(value, minute)
            self.observation(146, 4)
        self.assertEqual(self.executions, ["A3", "A4", "A7"])
        decisions = [json.loads(c["payload"]) for c in self.callbacks if c["event"] == "DCR Decision"]
        self.assertTrue(any(d["reason"] == "event is not enabled" for d in decisions))

    def test_dashboard_and_cases_show_history(self):
        self.observation(150, 0)
        case = self.client.get("/dcr/cases").json[0]
        self.assertEqual(case["history"], ["A3"])
        self.assertNotIn("event_labels", case)
        self.assertEqual(case["threshold"], 143.0)
        page = self.client.get("/dcr")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Simulate surge: approve", page.data)
        self.assertIn(case["id"].encode(), page.data)
        self.assertIn(b"High water hits a coastal stretch", page.data)
        self.assertIn(b"Latest water level", page.data)
        self.assertIn(b"H20 threshold", page.data)

    def test_real_and_demo_observations_are_separate(self):
        self.observation(100, 0, "dmi.oceanObs")
        self.assertEqual(dcr.latest_observation["value"], 100)
        self.assertIn("No DCR case started", dcr.latest_observation["decision"])
        self.observation(150, 1, "dmi.oceanObs")
        real_case = dcr.station_episodes["30336"]
        self.observation(150, 2, "mock.demo1")
        demo_case = dcr.station_episodes["30336:mock.demo1"]
        self.assertNotEqual(real_case, demo_case)
        self.assertEqual(dcr.latest_observation["value"], 150)
        self.assertEqual(dcr.dcr_lifecycles[demo_case].source, "mock.demo1")
        self.assertIn(real_case, dcr.latest_observation["decision"])

    def test_demo_start_rejects_invalid_and_concurrent_requests(self):
        self.assertEqual(self.client.post("/dcr/demo", json={"scenario": "other"}).status_code, 400)
        dcr.demo_status["state"] = "running"
        self.assertEqual(self.client.post("/dcr/demo", json={"scenario": "approve"}).status_code, 409)

    def test_demo_observations_are_submitted_to_siddhi(self):
        for scenario, terminal_event, final_value in (
            ("approve", "A45", 147.0),
            ("reject", "A11", 1500.0),
        ):
            histories = (
                ["A3"],
                ["A3", "A4"],
                ["A3", "A4", terminal_event],
                ["A3", "A4", terminal_event],
            )
            snapshots = [
                {
                    "id": "demo-case",
                    "source": "mock.demo-id",
                    "history": history,
                    "status": "finished" if index == 3 else "running",
                }
                for index, history in enumerate(histories)
            ]
            with self.subTest(scenario=scenario), \
                 patch.object(dcr.requests, "post", return_value=Response({})) as post, \
                 patch.object(dcr, "case_snapshots", side_effect=snapshots), \
                 patch.object(dcr.time, "sleep"):
                case_id = dcr.run_demo_scenario(scenario, "demo-id")

            self.assertEqual(case_id, "demo-case")
            self.assertEqual(post.call_count, 6)
            self.assertTrue(all(
                call.args[0] == dcr.SIDDHI_WATER_LEVEL_URL
                for call in post.call_args_list
            ))
            observations = [call.kwargs["json"] for call in post.call_args_list]
            self.assertTrue(
                all(item["source_system"] == "mock.demo-id" for item in observations)
            )
            self.assertEqual(observations[3]["sea_level_cm"], final_value)

    def test_real_observation_shows_evaluation_error(self):
        with patch.object(dcr, "evaluate_observation", side_effect=ValueError("threshold missing")):
            response = self.observation(100, 0, "dmi.oceanObs")
        self.assertEqual(response.status_code, 502)
        self.assertIn("threshold missing", dcr.latest_observation["decision"])
        self.assertIsNone(dcr.latest_observation["threshold"])

    def test_stale_real_observation_is_marked(self):
        self.observation_base -= timedelta(hours=1)
        self.observation(100, 0, "dmi.oceanObs")
        self.assertIn(b"Stale", self.client.get("/dcr").data)

    def test_dashboard_keeps_executed_labels_when_graph_is_unavailable(self):
        self.observation(150, 0)
        with patch.object(dcr.requests, "get", side_effect=dcr.requests.ConnectionError("unavailable")):
            page = self.client.get("/dcr")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"High water hits a coastal stretch", page.data)
        self.assertIn(b"Unable to load current graph state", page.data)

    def test_dashboard_uses_graph_labels_for_existing_history(self):
        self.observation(150, 0)
        lifecycle = dcr.dcr_lifecycles[dcr.station_episodes["30336"]]
        lifecycle.event_labels.clear()
        original = self.graph_get

        def graph_with_executed_event(url, **kwargs):
            if "state?" in url:
                return Response([{"event": {"id": "A3", "label": "Earlier <event>", "enabled": False}}])
            return original(url, **kwargs)

        with patch.object(dcr.requests, "get", side_effect=graph_with_executed_event):
            page = self.client.get("/dcr")
        self.assertIn(b"Earlier &lt;event&gt;", page.data)
        self.assertNotIn(b"Earlier <event>", page.data)

    def test_dashboard_shows_when_history_label_is_unavailable(self):
        self.observation(150, 0)
        lifecycle = dcr.dcr_lifecycles[dcr.station_episodes["30336"]]
        lifecycle.event_labels.clear()
        page = self.client.get("/dcr")
        self.assertIn(b"Label unavailable", page.data)

    def test_accepting_open_then_idle_close(self):
        for minute, value in enumerate((150, 149, 148)):
            self.assertEqual(self.observation(value, minute).status_code, 202)
        case_id = dcr.station_episodes["30336"]
        self.assertEqual(self.executions, ["A3", "A4"])
        self.assertNotIn("finished", [c["status"] for c in self.callbacks])
        with self.client.application.app_context():
            dcr.close_episode(case_id, "idle_timeout")
            dcr.close_episode(case_id, "idle_timeout")
        self.assertEqual([c["status"] for c in self.callbacks].count("finished"), 1)

    def test_not_pending_and_duplicate_observation(self):
        original = self.graph_get

        def no_pending(url, **kwargs):
            if url.endswith("/pending"):
                return Response([])
            return original(url, **kwargs)

        with patch.object(dcr.requests, "get", side_effect=no_pending):
            first = self.observation(150, 1)
            self.assertEqual(first.status_code, 202)
            self.assertIsNone(first.json["event_requested"])
            self.assertEqual(self.observation(150, 1).json["status"], "duplicate_or_old")
        self.assertEqual(self.executions, [])

    def test_automatic_step_limit_uses_executed_history(self):
        self.observation(150, 0)
        self.observation(149, 1)
        lifecycle = dcr.dcr_lifecycles[dcr.station_episodes["30336"]]
        lifecycle.event_history.extend(f"step-{i}" for i in range(dcr.MAX_AUTO_STEPS))
        result = self.observation(148, 2)
        self.assertIsNone(result.json["event_requested"])
        self.assertEqual(self.executions, ["A3"])
        decisions = [json.loads(c["payload"]) for c in self.callbacks if c["event"] == "DCR Decision"]
        self.assertTrue(any(d["reason"] == "automatic step limit reached" for d in decisions))

    def test_boundary_and_invalid_input(self):
        self.assertEqual(self.observation(143, 1).json["status"], "no_action")
        response = self.client.post("/dcr_observation", json={
            "station_id": "30336", "sea_level_cm": None, "observed_at": "bad",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.created, [])

    def test_siddhi_nested_observation(self):
        response = self.client.post("/dcr_observation", json={"event": {
            "station_id": "30336",
            "sea_level_cm": 150.0,
            "observed_at": self.observation_base.isoformat(),
        }})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json["event_requested"], "A3")
        self.assertEqual(len(self.commands), 1)

    def test_observation_waits_for_pending_command(self):
        first = self.client.post("/dcr_observation", json={
            "station_id": "30336", "sea_level_cm": 150,
            "observed_at": self.observation_base.isoformat(),
        })
        self.assertEqual(first.status_code, 202)
        command = self.commands.pop(0)
        payload = {
            "station_id": "30336", "sea_level_cm": 149,
            "observed_at": (self.observation_base + timedelta(seconds=1)).isoformat(),
        }
        with ThreadPoolExecutor(max_workers=1) as pool:
            def submit():
                with self.client.application.test_client() as client:
                    return client.post("/dcr_observation", json=payload)

            future = pool.submit(submit)
            time.sleep(0.2)
            self.assertFalse(future.done())
            self.assertEqual(self.client.post("/dcr_event", json={"event": command}).status_code, 202)
            self.assertEqual(future.result(timeout=5).status_code, 202)
        case_id = dcr.station_episodes["30336"]
        self.assertEqual(dcr.dcr_lifecycles[case_id].latest_value, 149)

    def test_idle_close_before_peak_does_not_finish(self):
        self.observation(150, 1)
        case_id = dcr.station_episodes["30336"]
        with self.client.application.app_context():
            dcr.close_episode(case_id, "idle_timeout")
        self.assertTrue(dcr.dcr_lifecycles[case_id].closed)
        self.assertNotIn("finished", [c["status"] for c in self.callbacks])

    def test_below_threshold_does_not_close_before_peak(self):
        self.observation(150, 1)
        def no_peak(*args, **kwargs):
            decision = self.decision(*args, **kwargs)
            decision["peak"] = False
            return decision

        with patch.object(dcr, "evaluate_observation", side_effect=no_peak):
            self.observation(140, 2)
            self.observation(130, 3)
        case_id = dcr.station_episodes["30336"]
        self.assertFalse(dcr.dcr_lifecycles[case_id].closed)
        self.assertEqual(self.executions, ["A3"])

    def test_closes_when_peak_command_completes_after_two_low_readings(self):
        for minute, value in enumerate((150, 140, 130)):
            self.assertEqual(self.observation(value, minute).status_code, 202)
        case_id = dcr.station_episodes["30336"]
        self.assertEqual(self.executions, ["A3", "A4", "A7", "A9", "A11"])
        self.assertTrue(dcr.dcr_lifecycles[case_id].closed)
        self.assertEqual([c["status"] for c in self.callbacks].count("finished"), 1)

    def test_command_is_executed_only_after_siddhi_routes_it_back(self):
        response = self.client.post("/dcr_observation", json={
            "station_id": "30336", "sea_level_cm": 150,
            "observed_at": "2026-01-01T00:01:00Z",
        })
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json["event_requested"], "A3")
        self.assertEqual(self.executions, [])
        self.assertEqual(len(self.commands), 1)
        command = self.commands.pop()
        self.assertEqual(command["action"], "ExecuteDcrEvent")
        routed = self.client.post("/dcr_event", json={"event": command})
        self.assertEqual(routed.status_code, 202)
        self.assertEqual(self.executions, ["A3"])
        duplicate = self.client.post("/dcr_event", json={"event": command})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.executions, ["A3"])
        payload = json.loads(self.callbacks[-1]["payload"])
        self.assertEqual(payload["event_executed"], "A3")
        self.assertEqual(payload["threshold_cm"], 143.0)

    def test_delayed_command_cannot_execute_after_close(self):
        response = self.client.post("/dcr_observation", json={
            "station_id": "30336", "sea_level_cm": 150,
            "observed_at": "2026-01-01T00:01:00Z",
        })
        case_id = response.json["case_id"]
        command = self.commands.pop()
        with self.client.application.app_context():
            dcr.close_episode(case_id, "idle_timeout")
        routed = self.client.post("/dcr_event", json={"event": command})
        self.assertEqual(routed.status_code, 409)
        self.assertEqual(self.executions, [])

if __name__ == "__main__":
    unittest.main()
