"""drill-events.jsonl: every drill click ends in a recorded outcome or defer reason.

Reported symptom (no log available): during auto-drill the character
sometimes takes a short walk without drilling. The trace distinguishes a
loot walk, a request the client finished without a gauge, and a deferred spot.
"""

import unittest
from unittest.mock import patch

import _bootstrap  # noqa: F401  (sets sys.path and a temp log dir)
import test_drill_flow


class DrillTraceTests(unittest.TestCase):
    def make(self):
        self.case = test_drill_flow.DrillFlow()
        self.e = self.case.make()
        self.s = self.case.state
        self.lines = []
        patcher = patch(
            "trickster_helper.engine.append_jsonl", lambda name, entry: self.lines.append((name, entry))
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return self.e, self.s

    def events(self, name):
        return [
            entry for file, entry in self.lines if file == "drill-events.jsonl" and entry["event"] == name
        ]

    def test_request_without_gauge_is_traced_and_counted(self):
        e, s = self.make()  # pending already saw the request (phase 1); now idle at the spot
        with self.assertLogs("trickster_helper", "INFO") as captured:
            self.case.tick(e, 10)
        done = self.events("drill_done")
        self.assertEqual([d["outcome"] for d in done], ["no_gauge"])
        self.assertEqual(e.empty_requests, 1)
        self.assertTrue(any("게이지 없이" in line for line in captured.output))

    def test_gauge_drill_is_traced_as_gauge(self):
        e, s = self.make()
        s.update(phase=3, pressure=50, band=80, gauge_visible=True)
        self.case.tick(e, 10)
        s.update(phase=0, gauge_visible=False, life=99)
        self.case.tick(e, 10.3)
        self.assertEqual([d["outcome"] for d in self.events("drill_done")], ["gauge"])
        self.assertEqual(e.empty_requests, 0)

    def test_click_and_defer_reasons_are_traced(self):
        e, s = self.make()
        e.pending = None
        e.game.players = [(e.targets[0][0] * 16 + 8, e.targets[0][1] * 16 + 8)]
        e.players_at = 0
        self.case.tick(e, 10)
        self.assertEqual([d["reason"] for d in self.events("defer")], ["player_on_target"])
        e.game.players = []
        e.ready_at = 0
        self.case.tick(e, 11)
        clicks = self.events("click")
        self.assertEqual(len(clicks), 1)
        self.assertEqual(clicks[0]["point"], e.pending["point"])
        self.assertIn("drill_mode", clicks[0])

    def test_status_report_names_the_map_and_reads_it_once(self):
        e, s = self.make()
        reads = []

        def map_name(index):
            reads.append(index)
            if len(reads) == 1:
                raise OSError("맵 정보 읽기 실패")
            return {4: "고스트블루 입구"}.get(index)

        e.game.map_name = map_name
        s["map_index"] = 4
        self.assertIsNone(e.status_report(s)["map_name"])  # failed read: try again later
        self.assertEqual(e.status_report(s)["map_name"], "고스트블루 입구")
        self.assertEqual(e.status_report(s)["map_name"], "고스트블루 입구")
        self.assertEqual(reads, [4, 4])

    def test_status_report_exposes_the_counter(self):
        e, s = self.make()
        self.case.tick(e, 10)
        self.assertEqual(e.status_report(s)["drill_no_gauge_requests"], 1)


if __name__ == "__main__":
    unittest.main()
