import json
from unittest.mock import patch

import pytest

from cm10.shadow_io import ShadowHomeAssistantController, allowed_shadow_request
from core.bess.ha_api_controller import HomeAssistantAPIController


@pytest.mark.parametrize("method,path,expected", [
    ("get", "/api/states/sensor.soc", True),
    ("post", "/api/services/nordpool/get_prices_for_date?return_response=true", True),
    ("post", "/api/services/nordpool/get_prices_for_date", False),
    ("post", "/api/services/select/select_option", False),
    ("post", "/api/services/button/press", False),
    ("post", "/api/services/number/set_value", False),
    ("put", "/api/states/sensor.soc", False),
    ("delete", "/api/states/sensor.soc", False),
    ("get", "http://other-host/api/states", False),
    ("get", "//other-host/api/states", False),
])
def test_shadow_allowlist(method, path, expected):
    assert allowed_shadow_request(method, path) is expected


def test_writes_are_blocked_even_when_test_mode_is_off(tmp_path, monkeypatch):
    audit = tmp_path / "intents.jsonl"
    monkeypatch.setenv("BESS_SHADOW_AUDIT", str(audit))
    controller = ShadowHomeAssistantController("http://not-contacted", "unused")
    controller.set_test_mode(False)
    with patch.object(HomeAssistantAPIController, "_api_request") as request:
        controller._service_call_with_retry("number", "set_value", entity_id="number.charge", value=50,
                                            secret_token="never-log-this")
        request.assert_not_called()
        with pytest.raises(PermissionError):
            controller._api_request("post", "/api/services/number/set_value")
        request.assert_not_called()
    event = json.loads(audit.read_text())
    assert event["sent"] is False
    assert event["arguments"]["value"] == 50
    assert "never-log-this" not in audit.read_text()


def test_nordpool_read_is_forwarded_and_no_other_service_is(tmp_path, monkeypatch):
    monkeypatch.setenv("BESS_SHADOW_AUDIT", str(tmp_path / "audit.jsonl"))
    controller = ShadowHomeAssistantController("http://not-contacted", "unused")
    with patch.object(HomeAssistantAPIController, "_api_request", return_value={"prices": []}) as request:
        assert controller._service_call_with_retry("nordpool", "get_prices_for_date") == {"prices": []}
        assert request.call_args.args[0:2] == (
            "post", "/api/services/nordpool/get_prices_for_date?return_response=true")
    with patch.object(HomeAssistantAPIController, "_api_request") as request:
        controller._service_call_with_retry("unexpected_vendor", "read_time_segments")
        request.assert_not_called()


def test_audit_failure_does_not_fall_back_to_real_write(tmp_path, monkeypatch):
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("existing file")
    monkeypatch.setenv("BESS_SHADOW_AUDIT", str(blocked / "audit.jsonl"))
    controller = ShadowHomeAssistantController("http://not-contacted", "unused")
    with patch.object(HomeAssistantAPIController, "_api_request") as request:
        with pytest.raises(OSError):
            controller._service_call_with_retry("button", "press")
        request.assert_not_called()
