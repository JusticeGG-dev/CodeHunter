"""Bounded polling and progress diagnostics for integration tests."""
import time


TERMINAL_STATES = {"done", "failed", "cancelled"}
PROGRESS_FIELDS = ("state", "downloaded", "decoded", "analyzed", "found")


def wait_for_job(get_state, *, timeout):
    started = last_progress = time.monotonic()
    previous = None
    transitions = {}
    stalled_after = min(timeout, 45)
    while True:
        state = get_state()
        now = time.monotonic()
        elapsed = now - started
        phase = state["state"]
        transitions.setdefault(phase, round(elapsed, 2))
        if phase in TERMINAL_STATES:
            return state, transitions

        progress = tuple(state.get(key) for key in PROGRESS_FIELDS)
        if progress != previous:
            last_progress = now
            previous = progress
        if elapsed >= timeout or now - last_progress >= stalled_after:
            reason = "total deadline" if elapsed >= timeout else "no progress"
            summary = {key: state[key] for key in PROGRESS_FIELDS if key in state}
            raise AssertionError(
                f"Job hit {reason} after {elapsed:.1f}s (limit {timeout}s, "
                f"stall limit {stalled_after}s, phases {transitions}, last progress {summary})"
            )
        time.sleep(0.05)
