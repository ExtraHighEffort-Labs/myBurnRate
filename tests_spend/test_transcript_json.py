"""Differential tests for the optional Rust JSONL path, using synthetic metadata."""

from __future__ import annotations

import json
import sys

import pytest

from spend_app import source_health
from spend_app.adapters import claude_records, codex_records, transcript_json
from spend_app.adapters.common import stable_id


def _read(lines):
    health = source_health.SourceHealth()
    result = []
    for index, line in enumerate(lines, 1):
        record, outcome = source_health.parse_jsonl_record(
            line, line_number=index, location="codex", health=health
        )
        # repr compares the type/ordering of numbers, NaN and signed zero too.
        result.append((repr(record), outcome))
    return result, health


def test_rust_and_python_match_values_and_health(monkeypatch):
    assert transcript_json._native() is not None
    lines = [
        b'{"n":1,"n":2,"more":{"x":0,"x":false}}\r\n',
        b'{"n":-0,"d":-0.0,"u":18446744073709551616}\n',
        b'{"ratio":0.000000000000000023,"sub":5e-324,"big":1e999}\n',
        b'{"nan":NaN,"hi":Infinity,"lo":-Infinity}\n',
        b'{"unicode":"\\ud83d\\ude00","escaped":"\\u00e9"}',
        b'{"lone":"\\ud800","invalid":"\\udc00"}',
        b'{"x":"\xff\x80"}\n',
        b"\xef\xbb\xbf{}\n",
        b'{"n":1}{}\n',
        b"[]\n",
        b"null\n",
        b"",
        b'{"x":1,\n',
        b'{"x":1,}',
        b'{"x":01}\n',
        b'{"x":"\x00"}\n',
        b'{"x":' + b"[" * 300 + b"7" + b"]" * 300 + b"}\n",
        b'{"x":' + b"[" * 1500 + b"7" + b"]" * 1500 + b"}\n",
        b'{"x":' + b"8" * ((sys.get_int_max_str_digits() or 4300) + 1) + b"}\n",
        b'{"complete":true}\n',
        b'{"open":',
    ]
    monkeypatch.setattr(source_health, "_load_line", transcript_json.python_loads)
    expected = _read(lines)
    monkeypatch.setattr(source_health, "_load_line", transcript_json.rust_loads)
    assert _read(lines) == expected


def test_native_configuration_has_no_record_cache_or_partial_json(monkeypatch):
    calls = []

    def check(text, **options):
        calls.append(options)
        return json.loads(text)

    monkeypatch.setattr(transcript_json, "_native", lambda: check)
    assert transcript_json.rust_loads('{"x":0}') == {"x": 0}
    assert calls == [
        {"cache_strings": False, "allow_partial": False, "allow_inf_nan": False}
    ]


def test_missing_extension_and_failed_decode_fall_back(monkeypatch):
    def unsupported(*args, **kwargs):
        raise ValueError("unsupported format")

    for decoder in (None, unsupported):
        monkeypatch.setattr(transcript_json, "_native", lambda decoder=decoder: decoder)
        assert transcript_json.rust_loads('{"x":4}') == {"x": 4}
        with pytest.raises(json.JSONDecodeError):
            transcript_json.rust_loads('{"x":')


@pytest.mark.parametrize("request_id", [None, "r"])
def test_envelope_hash_preserves_message_scope(request_id):
    record = {
        "type": "assistant",
        "sessionId": "s",
        "requestId": request_id,
        "providerId": "test-provider",
        "timestamp": "2026-12-08T00:00:00Z",
        "uuid": "u",
        "message": {"id": "m", "usage": {"input_tokens": 1, "output_tokens": 1}},
    }
    _, (event,) = claude_records.reduce_records(
        [record], source_health.SourceHealth(), "fallback"
    )
    (envelope,) = event.request_envelopes
    assert envelope[2] == stable_id("claude-message", "test-provider", "m", "m")
    assert event.row.raw_id == stable_id(
        "claude-message", "test-provider", "m", request_id or "m"
    )


def test_codex_scope_hash_cached_only_until_reset(monkeypatch):
    calls = []

    def tracked(prefix, *parts):
        if prefix == "session" and len(parts) == 1:
            calls.append(parts[0])
        return stable_id(prefix, *parts)

    monkeypatch.setattr(codex_records, "stable_id", tracked)
    records = [
        {
            "type": "session_meta",
            "payload": {"id": "session", "originator": "codex_cli_rs"},
        }
    ]

    def vector(n):
        return {
            "input_tokens": n,
            "output_tokens": n,
            "cached_input_tokens": 0,
            "total_tokens": 2 * n,
        }

    for idx, n in enumerate([1, 2, 3, 1, 2]):
        records.append(
            {
                "type": "event_msg",
                "timestamp": f"2026-12-08T00:00:0{idx}Z",
                "payload": {
                    "type": "token_count",
                    "model": "gpt-5.3-codex",
                    "info": {
                        "last_token_usage": vector(1),
                        "total_token_usage": vector(n),
                    },
                },
            }
        )
    _, events = codex_records.reduce_records(
        records, source_health.SourceHealth(), "fallback"
    )
    reset = stable_id("session", None, "2026-12-08T00:00:03Z", "reset")
    assert calls == ["initial", reset]
    scopes = [dict(event.components)["counter_scope"] for event in events]
    assert (
        scopes
        == [stable_id("session", "initial")] * 3 + [stable_id("session", reset)] * 2
    )
