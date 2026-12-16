from app.engine.thought_sig import restore_thought_signatures


def test_copies_signature_from_tool_call_id():
    payload = {"messages": [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_1__thought__SIG==", "type": "function", "function": {"name": "read_crm", "arguments": "{}"}},
            {"id": "call_2", "type": "function", "function": {"name": "read_erp", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "call_1__thought__SIG==", "content": "{}"},
    ]}
    out = restore_thought_signatures(payload)
    calls = out["messages"][1]["tool_calls"]
    assert calls[0]["provider_specific_fields"] == {"thought_signature": "SIG=="}
    assert "provider_specific_fields" not in calls[1]  # lệnh gọi song song thứ 2 không có chữ ký: giữ nguyên


def test_keeps_existing_fields_and_other_providers():
    payload = {"messages": [{"role": "assistant", "tool_calls": [
        {"id": "toolu_abc", "type": "function", "function": {"name": "x", "arguments": "{}"}},
        {"id": "c__thought__NEW", "provider_specific_fields": {"thought_signature": "OLD", "k": 1}},
    ]}]}
    calls = restore_thought_signatures(payload)["messages"][0]["tool_calls"]
    assert "provider_specific_fields" not in calls[0]
    assert calls[1]["provider_specific_fields"] == {"thought_signature": "OLD", "k": 1}
