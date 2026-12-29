import io
import json
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from wraith_core.db import Base, create_engine_for
from wraith_core.models import Channel, Delivery, Run
from wraith_core.secrets import encrypt_secret
from wraith_worker import destinations
from wraith_worker.delivery import deliver_event, deliver_test


class FakeEgress:
    def post(self, url, **kwargs):
        raise AssertionError("new destinations must not use HTTP webhook egress")


@pytest.fixture()
def db():
    engine = create_engine_for("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def make_channel(db, **overrides):
    values = {
        "name": "Channel",
        "type": "local",
        "url_enc": encrypt_secret("local://exports", "secret"),
        "mode": "digest",
        "workspace_id": 1,
    }
    values.update(overrides)
    channel = Channel(**values)
    db.add(channel)
    db.flush()
    return channel


def event_for(channel, key="job:1:run:1:channel:1", items=None):
    return {
        "channel_id": channel.id,
        "job_id": 1,
        "run_id": 1,
        "delivery_key": key,
        "payload": {
            "event": "job.items",
            "job": {"id": 1, "name": "Jobs"},
            "sources": ["Example"],
            "items": items if items is not None else [
                {"title": "One", "url": "https://example.com/1", "content": "First body", "source": "Example", "fields": {"salary": "€ 1.000"}},
                {"title": "Two", "url": "https://example.com/2", "content": "Second body", "source": "Example", "fields": {"salary": "€ 2.000"}},
            ],
        },
    }


def test_local_destination_writes_json_files_and_records_delivery(db, monkeypatch, tmp_path):
    root = tmp_path / "deliveries"
    monkeypatch.setenv("WRAITH_LOCAL_DELIVERY_DIR", str(root))
    channel = make_channel(db, type="local", url_enc=encrypt_secret("local://exports/weekly", "secret"))
    run = Run(kind="job", job_id=1, status="running")
    db.add(run)
    db.flush()
    event = event_for(channel, key="job:1:run:1:channel:1")
    event["run_id"] = run.id
    result = deliver_event(db, event, secret="secret", egress=FakeEgress())
    assert result["ok"] is True and result["status"] == "ok" and result["items"] == 2
    assert result["bytes_sent"] > 0 and result["duration_ms"] is not None
    files = list((root / "exports" / "weekly").glob("wraith-*.json"))
    assert len(files) == 1
    document = json.loads(files[0].read_text("utf-8"))
    assert document["job"]["name"] == "Jobs"
    assert [item["title"] for item in document["items"]] == ["One", "Two"]
    assert document["items"][0]["fields"]["salary"] == "€ 1.000"
    assert document["delivery_id"] == "job:1:run:1:channel:1"
    assert document["delivered_at"]
    delivery = db.query(Delivery).one()
    assert delivery.status == "ok" and delivery.items == 2 and delivery.bytes_sent == result["bytes_sent"]
    assert db.get(Run, run.id).items_delivered == 2
    db.refresh(channel)
    assert channel.last_status == "ok" and channel.last_success_at is not None


def test_local_destination_per_item_and_test_delivery(db, monkeypatch, tmp_path):
    root = tmp_path / "deliveries"
    monkeypatch.setenv("WRAITH_LOCAL_DELIVERY_DIR", str(root))
    channel = make_channel(db, type="local", mode="per_item", url_enc=encrypt_secret("local://exports", "secret"))
    result = deliver_event(db, event_for(channel, key="per-item"), secret="secret", egress=FakeEgress())
    assert result["ok"] is True and result["items"] == 2
    files = sorted((root / "exports").glob("wraith-*.json"))
    assert len(files) == 2
    docs = [json.loads(path.read_text("utf-8")) for path in files]
    assert [doc["items"][0]["title"] for doc in docs] == ["One", "Two"]
    assert [doc["item_index"] for doc in docs] == [1, 2]
    assert all(doc["item_count"] == 2 for doc in docs)
    tested = deliver_test(db, channel.id, secret="secret", egress=FakeEgress())
    assert tested["ok"] is True and tested["bytes_sent"] > 0
    db.refresh(channel)
    assert channel.last_test_ok is True and channel.last_test_at is not None
    test_files = list((root / "exports").glob("wraith-test_*.json"))
    assert len(test_files) == 1
    assert json.loads(test_files[0].read_text("utf-8"))["event"] == "job.test"


def test_local_destination_rejects_escape_and_masks_error(db, monkeypatch, tmp_path):
    monkeypatch.setenv("WRAITH_LOCAL_DELIVERY_DIR", str(tmp_path / "deliveries"))
    channel = make_channel(db, type="local", url_enc=encrypt_secret("local://../outside", "secret"))
    result = deliver_event(db, event_for(channel), secret="secret", egress=FakeEgress())
    assert result["ok"] is False and result["status"] == "error"
    assert "stay inside the configured delivery directory" in result["error"]
    assert "outside" not in result["error"]
    assert not (tmp_path / "outside").exists()


class FakeKey:
    def asbytes(self):
        return b"fake-host-key"

    def get_name(self):
        return "ssh-ed25519"


class FakeSFTP:
    def __init__(self):
        self.dirs = {"/"}
        self.files = {}

    def stat(self, path):
        if path in self.dirs:
            return object()
        raise FileNotFoundError(path)

    def mkdir(self, path):
        self.dirs.add(path)

    def file(self, path, mode):
        assert mode == "wb"
        sftp = self

        class Handle(io.BytesIO):
            def __exit__(self, *args):
                sftp.files[path] = self.getvalue()
                return super().__exit__(*args)

        return Handle()

    def rename(self, old, new):
        self.files[new] = self.files.pop(old)

    def remove(self, path):
        self.files.pop(path, None)

    def close(self):
        pass


class FakeSSHClient:
    instances = []

    def __init__(self):
        self.host_keys = {}
        self.connect_kwargs = None
        self.sftp = FakeSFTP()
        self.policy = None
        FakeSSHClient.instances.append(self)

    def load_host_keys(self, path):
        self.loaded_host_keys = path

    def load_system_host_keys(self):
        self.loaded_system_host_keys = True

    def set_missing_host_key_policy(self, policy):
        self.policy = policy

    def get_host_keys(self):
        return self.host_keys

    def connect(self, **kwargs):
        self.connect_kwargs = kwargs

    def open_sftp(self):
        return self.sftp

    def close(self):
        pass


def fake_paramiko():
    class MissingHostKeyPolicy:
        pass

    class AutoAddPolicy(MissingHostKeyPolicy):
        pass

    class RejectPolicy(MissingHostKeyPolicy):
        pass

    class SSHException(Exception):
        pass

    return SimpleNamespace(
        SSHClient=FakeSSHClient,
        MissingHostKeyPolicy=MissingHostKeyPolicy,
        AutoAddPolicy=AutoAddPolicy,
        RejectPolicy=RejectPolicy,
        SSHException=SSHException,
    )


def test_sftp_destination_uploads_files_and_creates_remote_directory(db, monkeypatch):
    FakeSSHClient.instances.clear()
    monkeypatch.setattr(destinations, "_paramiko", fake_paramiko)
    monkeypatch.setenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", "1")
    url = "sftp://deploy:s3cret@127.0.0.1:2222/uploads/drop?key=/keys/id&passphrase=pw&insecure=true&timeout=20"
    channel = make_channel(db, type="sftp", url_enc=encrypt_secret(url, "secret"))
    result = deliver_event(db, event_for(channel, key="job:1:run:1:channel:1"), secret="secret", egress=FakeEgress())
    assert result["ok"] is True and result["items"] == 2 and result["bytes_sent"] > 0
    client = FakeSSHClient.instances[-1]
    assert client.connect_kwargs["hostname"] == "127.0.0.1"
    assert client.connect_kwargs["port"] == 2222
    assert client.connect_kwargs["username"] == "deploy"
    assert client.connect_kwargs["password"] == "s3cret"
    assert client.connect_kwargs["key_filename"] == "/keys/id"
    assert client.connect_kwargs["passphrase"] == "pw"
    assert client.connect_kwargs["timeout"] == 20.0
    assert client.connect_kwargs["allow_agent"] is False and client.connect_kwargs["look_for_keys"] is False
    assert type(client.policy).__name__ == "AutoAddPolicy"
    assert "/uploads" in client.sftp.dirs and "/uploads/drop" in client.sftp.dirs
    remote_files = [path for path in client.sftp.files if path.startswith("/uploads/drop/")]
    assert len(remote_files) == 1 and remote_files[0].endswith(".json")
    document = json.loads(client.sftp.files[remote_files[0]].decode("utf-8"))
    assert [item["title"] for item in document["items"]] == ["One", "Two"]
    db.refresh(channel)
    assert channel.last_status == "ok"


def test_sftp_destination_masks_credentials_in_error(db, monkeypatch):
    class FailingClient(FakeSSHClient):
        def connect(self, **kwargs):
            raise RuntimeError(f"auth failed for {kwargs.get('username')}:{kwargs.get('password')} at sftp://deploy:s3cret@files.example.com/uploads/secret-drop")

    monkeypatch.setenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", "1")
    url = "sftp://deploy:s3cret@files.example.com/uploads/secret-drop"
    monkeypatch.setattr(destinations, "_paramiko", lambda: SimpleNamespace(
        SSHClient=FailingClient,
        MissingHostKeyPolicy=object,
        AutoAddPolicy=object,
        RejectPolicy=object,
        SSHException=Exception,
    ))
    channel = make_channel(db, type="sftp", url_enc=encrypt_secret(url, "secret"))
    result = deliver_event(db, event_for(channel), secret="secret", egress=FakeEgress())
    assert result["ok"] is False
    assert "s3cret" not in result["error"] and "secret-drop" not in result["error"]
    assert "sftp://deploy@files.example.com/…" in result["error"]


class FakeAppriseClient:
    instances = []

    def __init__(self):
        self.urls = []
        self.sent = []
        FakeAppriseClient.instances.append(self)

    def add(self, url):
        self.urls.append(url)
        return True

    def __len__(self):
        return len(self.urls)

    def notify(self, **kwargs):
        self.sent.append(kwargs)
        return True


def fake_apprise(ok=True):
    class Client(FakeAppriseClient):
        def notify(self, **kwargs):
            self.sent.append(kwargs)
            return ok

    return SimpleNamespace(Apprise=Client, NotifyFormat=SimpleNamespace(TEXT="text"))


def test_apprise_destination_sends_digest_per_item_and_test_notifications(db, monkeypatch):
    FakeAppriseClient.instances.clear()
    monkeypatch.setattr(destinations, "_apprise", lambda: fake_apprise())
    url = "json://hooks.example.com/secret-token"
    channel = make_channel(db, type="apprise", url_enc=encrypt_secret(url, "secret"), mode="digest")
    result = deliver_event(db, event_for(channel), secret="secret", egress=FakeEgress())
    assert result["ok"] is True and result["items"] == 2
    client = FakeAppriseClient.instances[-1]
    assert client.urls == [url]
    assert len(client.sent) == 1
    message = client.sent[0]
    assert "Jobs" in message["title"] and "2 items" in message["title"]
    assert "• One" in message["body"] and "https://example.com/1" in message["body"]
    assert "First body" in message["body"]
    assert message["body_format"] == "text"

    channel.mode = "per_item"
    db.commit()
    second = deliver_event(db, event_for(channel, key="per-item"), secret="secret", egress=FakeEgress())
    assert second["ok"] is True and second["items"] == 2
    assert len(FakeAppriseClient.instances[-1].sent) == 2

    tested = deliver_test(db, channel.id, secret="secret", egress=FakeEgress())
    assert tested["ok"] is True
    assert "test notification" in FakeAppriseClient.instances[-1].sent[0]["body"].lower()
    db.refresh(channel)
    assert channel.last_test_ok is True


def test_apprise_failure_is_safe_and_recorded(db, monkeypatch):
    monkeypatch.setattr(destinations, "_apprise", lambda: fake_apprise(ok=False))
    url = "json://hooks.example.com/secret-token"
    channel = make_channel(db, type="apprise", url_enc=encrypt_secret(url, "secret"))
    result = deliver_event(db, event_for(channel), secret="secret", egress=FakeEgress())
    assert result["ok"] is False
    assert "Apprise notification failed" in result["error"]
    assert "secret-token" not in result["error"] and "hooks.example.com" not in result["error"]
    db.refresh(channel)
    assert channel.last_status == "error"
