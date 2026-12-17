"""Strict stream state machine. LIVE is reachable only via confirmed output frames."""
TRANSITIONS = {
    "CREATED":    {"VALIDATING", "STOPPED", "FAILED"},
    "VALIDATING": {"QUEUED", "FAILED", "STOPPED"},
    "QUEUED":     {"STARTING", "STOPPED", "FAILED"},
    "STARTING":   {"CONNECTING", "LIVE", "FAILED", "STOPPING", "RECONNECTING"},
    "CONNECTING": {"LIVE", "RECONNECTING", "FAILED", "STOPPING"},
    "LIVE":       {"RECONNECTING", "FALLBACK", "STOPPING", "STOPPED", "FAILED"},
    "RECONNECTING": {"LIVE", "FALLBACK", "FAILED", "STOPPING", "STOPPED"},
    "FALLBACK":   {"LIVE", "RECONNECTING", "STOPPING", "STOPPED", "FAILED"},
    "STOPPING":   {"STOPPED", "FAILED"},
    "STOPPED":    {"VALIDATING", "QUEUED", "STARTING", "FAILED"},
    "FAILED":     {"VALIDATING", "QUEUED", "STARTING", "STOPPED"},
}

class InvalidTransition(ValueError): pass

def can_transition(cur: str, nxt: str) -> bool:
    if cur == nxt: return True
    return nxt in TRANSITIONS.get(cur, set())

def assert_transition(cur: str, nxt: str):
    if not can_transition(cur, nxt):
        raise InvalidTransition(f"invalid stream transition {cur} -> {nxt}")
