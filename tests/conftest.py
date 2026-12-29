import pytest


@pytest.fixture(autouse=True)
def no_events_in_the_real_data_folder(tmp_path, monkeypatch):
    """Tests drive the application code with made-up jobs; their progress must not land in the file a live page follows."""
    from jobpipe import events
    monkeypatch.setattr(events, "FILE", tmp_path / "events.jsonl")
