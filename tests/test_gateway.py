"""Tests for HapGateway._looks_like_token_invalid."""

import json

from mdymcp.gateway import HapGateway


def _make_result(text: str, *, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def test_normal_json_with_600100_in_object_id_and_phrase_in_data():
    payload = {
        "data": {
            "rows": [
                {
                    "_id": "6b07a924d811e160010074ff",
                    "title": "用户反馈token过期",
                }
            ]
        },
        "success": True,
        "error_code": 1,
    }
    assert HapGateway._looks_like_token_invalid(_make_result(json.dumps(payload, ensure_ascii=False))) is False


def test_json_without_success_field_with_600100_in_data():
    payload = {
        "data": [{"_id": "6b07a924d811e160010074ff", "note": "600100"}],
    }
    assert HapGateway._looks_like_token_invalid(_make_result(json.dumps(payload))) is False


def test_real_hap_json_token_invalid_errors():
    cases = [
        {"success": False, "error_code": 600100},
        {"success": False, "error_code": "600101"},
        {"error": "invalid_token", "error_description": "token is invalid"},
        {"success": False, "error_msg": "token过期"},
        {"token": ""},
    ]
    for payload in cases:
        assert HapGateway._looks_like_token_invalid(_make_result(json.dumps(payload, ensure_ascii=False))) is True


def test_non_json_long_normal_text_with_600100_or_phrase():
    long_text = ("正常工单内容 " * 60) + "6b07a924d811e160010074ff token过期"
    assert len(long_text) > 300
    assert HapGateway._looks_like_token_invalid(_make_result(long_text, is_error=False)) is False


def test_non_json_error_and_short_texts():
    assert HapGateway._looks_like_token_invalid(_make_result("error 600100", is_error=True)) is True
    assert HapGateway._looks_like_token_invalid(_make_result("token无效，请检查", is_error=True)) is True
    assert HapGateway._looks_like_token_invalid(_make_result("token is invalid", is_error=False)) is True
    assert HapGateway._looks_like_token_invalid(_make_result("600100", is_error=False)) is False
