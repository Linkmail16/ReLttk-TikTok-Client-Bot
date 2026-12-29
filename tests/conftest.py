import importlib
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


def mod(name=""):
    return importlib.import_module(f"{ROOT.name}{'.' + name if name else ''}")


@pytest.fixture
def bot(tmp_path, monkeypatch):
    client = mod("client")
    monkeypatch.setattr(client, "_DB_PATH", str(tmp_path / "messages.db"))
    monkeypatch.setattr(mod("core.http"), "learn_servers", lambda cookies: False)
    b = client.LttkClient()
    b._cookies = {"sessionid": "s", "multi_sids": "100%3As", "msToken": "tok"}
    b._own_user_id = "100"
    yield b
    b._msg_db.close()
