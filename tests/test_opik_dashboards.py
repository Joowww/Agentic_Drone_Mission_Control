from mission_control.tracing.export import opik_dashboards as d

IDS = {name: f"id-{name}" for name in (d.SERIES, d.BENCH, d.HERMES, d.RUNS)}


def test_every_dashboard_uses_the_web_app_format():
    bodies = d.build(IDS, now_ms=1)
    assert len(bodies) == len(d.DASHBOARDS)
    for body in bodies:
        assert body["config"]["version"] == 4
        for section in body["config"]["sections"]:
            ids = [w["id"] for w in section["widgets"]]
            assert [cell["i"] for cell in section["layout"]] == ids
            assert all(cell["x"] + cell["w"] <= 6 for cell in section["layout"])
            for w in section["widgets"]:
                if w["type"] != "text_markdown":
                    assert w["config"]["projectId"] in IDS.values()


def test_a_dashboard_waits_for_its_project():
    ids = {k: v for k, v in IDS.items() if k != d.RUNS}
    assert "Execucions individuals" not in [b["name"] for b in d.build(ids, now_ms=1)]
    assert d.missing(ids) == ["Execucions individuals"]


def test_cards_and_charts_do_not_overlap():
    for body in d.build(IDS, now_ms=1):
        for section in body["config"]["sections"]:
            cells = {(x, y) for c in section["layout"] for x in range(c["x"], c["x"] + c["w"])
                     for y in range(c["y"], c["y"] + c["h"])}
            assert len(cells) == sum(c["w"] * c["h"] for c in section["layout"])


def test_benchmark_scores_come_from_the_trace_and_span_fields():
    traces = [{"id": "t1", "metadata": {"tfg_intent_status": "MODEL_INTENT", "tfg_attempts": 2,
                                        "tfg_result": {"status": "PLANNED_PENDING_APPROVAL",
                                                       "plans": dict(d.REFERENCE_PLANS)}}},
              {"id": "t2", "metadata": {}}]
    spans = [{"id": "s1", "type": "llm", "usage": {"completion_tokens": 100}, "duration": 2000.0},
             {"id": "s2", "type": "general", "usage": {"completion_tokens": 100}, "duration": 2000.0},
             {"id": "s3", "type": "llm", "usage": {}, "duration": 2000.0}]
    trace_scores, span_scores = d.benchmark_scores(traces, spans)
    assert {(s["id"], s["name"], s["value"]) for s in trace_scores} == {
        ("t1", "planned", 1.0), ("t1", "same_plans_as_reference", 1.0), ("t1", "attempts", 2.0)}
    assert {(s["id"], s["name"], s["value"]) for s in span_scores} == {
        ("s1", "tokens_per_second", 50.0), ("s1", "ms_per_output_token", 20.0)}


def test_scores_plotted_are_scores_that_are_written():
    written = {"planned", "same_plans_as_reference", "attempts", "tokens_per_second", "ms_per_output_token",
               "verified", "checks_passed", "arrival_margin_min_m", "speed_margin_min_mps", "model_latency_s",
               "tool_call_correctness", "mission_validation_success", "error_recovery_success", "waypoint_accuracy"}
    plotted = {n for _, _, sections in d.DASHBOARDS for _, ws in sections for w in ws
               for n in w["config"].get("feedbackScores", [])}
    assert plotted <= written
