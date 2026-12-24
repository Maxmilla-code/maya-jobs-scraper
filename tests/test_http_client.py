"""The polite HTTP client: User-Agent header, the per-host delay (with a fake clock, so no real waiting) and retries."""

from http_client import HttpClient


class FakeResponse:
    def __init__(self, status=200, headers=None):
        self.status_code = status
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def json(self):
        return {"ok": True}


class FakeSession:
    def __init__(self, statuses):
        self.headers = {}
        self.statuses = list(statuses)
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return FakeResponse(self.statuses.pop(0))


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def make_client(statuses):
    clock = FakeClock()
    session = FakeSession(statuses)
    client = HttpClient(user_agent="test-agent", sleep=clock.sleep, clock=clock.time, session=session)
    return client, session, clock


def test_sets_user_agent():
    client, session, _ = make_client([200])
    assert session.headers["User-Agent"] == "test-agent"


def test_waits_one_second_between_requests_to_same_host():
    client, _, clock = make_client([200, 200, 200])
    client.get_json("https://a.test/1")
    clock.now += 0.25
    client.get_json("https://a.test/2")
    client.get_json("https://b.test/1")
    assert clock.sleeps == [0.75]


def test_retries_once_on_server_error():
    client, session, clock = make_client([503, 200])
    assert client.get_json("https://a.test/x") == {"ok": True}
    assert len(session.urls) == 2
    assert clock.sleeps[0] >= 1.0
