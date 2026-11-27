"""Tests for the tracegate-format Trace / Step dataclasses."""

import json

from mcp_rail import STEP_TYPES, Step, Trace


def _full_step():
    return Step(
        type="assistant",
        content="answer",
        name="tool",
        arguments={"q": 1},
        spans=[{"id": "s1", "source": "doc", "text": "src text"}],
        citations=["s1"],
        prompt_tokens=10,
        completion_tokens=20,
        latency_ms=12.5,
        cost_usd=0.001,
    )


def test_step_defaults_omitted():
    assert Step(type="user").to_dict() == {"type": "user"}


def test_step_full_fields_present():
    d = _full_step().to_dict()
    for key in (
        "content",
        "name",
        "arguments",
        "spans",
        "citations",
        "prompt_tokens",
        "completion_tokens",
        "latency_ms",
        "cost_usd",
    ):
        assert key in d


def test_empty_trace_round_trip():
    assert Trace().to_jsonl() == ""
    assert len(Trace.from_jsonl("")) == 0


def test_full_trace_round_trip():
    tr = Trace(
        steps=[
            Step(type="user", content="hi"),
            _full_step(),
            Step(type="usage", prompt_tokens=3),
        ]
    )
    rt = Trace.from_jsonl(tr.to_jsonl())
    assert [s.to_dict() for s in rt.steps] == [s.to_dict() for s in tr.steps]


def test_to_jsonl_one_object_per_line():
    tr = Trace(steps=[Step(type="user"), _full_step(), Step(type="meta", content="x")])
    lines = tr.to_jsonl().splitlines()
    assert len(lines) == 3
    assert all(isinstance(json.loads(line), dict) for line in lines)


def test_from_jsonl_ignores_blank_lines():
    text = '{"type":"user"}\n\n   \n{"type":"assistant","content":"ok"}\n'
    assert len(Trace.from_jsonl(text)) == 2


def test_save_and_load(tmp_path):
    tr = Trace(steps=[Step(type="user", content="hello"), _full_step()])
    path = tmp_path / "trace.jsonl"
    tr.save(path)
    loaded = Trace.load(path)
    assert [s.to_dict() for s in loaded.steps] == [s.to_dict() for s in tr.steps]


def test_save_creates_parent_dirs(tmp_path):
    path = tmp_path / "a" / "b" / "c" / "trace.jsonl"
    Trace(steps=[Step(type="meta")]).save(path)
    assert path.exists()


def test_large_jsonl_text_no_filesystem_probe():
    # Pitfall guard: a big JSONL *string* must go to from_jsonl(), never to a
    # stat()/is_file() call (which would raise ENAMETOOLONG on POSIX).
    tr = Trace(steps=[Step(type="user", content=f"line {i}" * 40) for i in range(500)])
    text = tr.to_jsonl()
    assert len(text) > 100_000
    assert len(Trace.from_jsonl(text)) == 500


def test_spans_and_citations_round_trip():
    tr = Trace(steps=[_full_step()])
    rt = Trace.from_jsonl(tr.to_jsonl())
    assert rt.steps[0].spans[0]["id"] == "s1"
    assert rt.steps[0].citations == ["s1"]


def test_all_step_types_round_trip():
    tr = Trace(steps=[Step(type=t) for t in sorted(STEP_TYPES)])
    rt = Trace.from_jsonl(tr.to_jsonl())
    assert {s.type for s in rt.steps} == set(STEP_TYPES)


def test_by_type_counts():
    tr = Trace(steps=[Step(type="user"), Step(type="user"), Step(type="assistant")])
    assert tr.by_type() == {"user": 2, "assistant": 1}


def test_validate_clean_trace():
    tr = Trace(
        steps=[
            Step(type="retrieval", spans=[{"id": "s1", "source": "x", "text": "t"}]),
            Step(type="assistant", content="a", citations=["s1"]),
        ]
    )
    assert tr.validate() == []


def test_validate_detects_unknown_type():
    tr = Trace(steps=[Step(type="fiction")])
    assert any("unknown type" in e for e in tr.validate())


def test_validate_detects_broken_citation():
    tr = Trace(steps=[Step(type="assistant", citations=["ghost"])])
    assert any("no matching span" in e for e in tr.validate())


def test_validate_detects_span_missing_text():
    tr = Trace(steps=[Step(type="retrieval", spans=[{"id": "s1", "source": "x"}])])
    assert any("missing 'text'" in e for e in tr.validate())
