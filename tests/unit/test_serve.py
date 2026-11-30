import asyncio
import errno
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aether import main as cli
from aether.config import AetherSettings


def test_bind_failure_is_clear_nonzero_and_never_constructs_runtime(monkeypatch, capsys):
    import socket

    from aether.runtime import bootstrap

    settings = AetherSettings(api_port=8765)
    listener = Mock()
    listener.bind.side_effect = OSError(errno.EADDRINUSE, "Address already in use")
    build = Mock()
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(bootstrap, "build_runtime", build)
    # Avoid mocking asyncio's own socketpair when _serve_command creates the event loop.
    with asyncio.Runner() as runner:
        monkeypatch.setattr(socket, "socket", lambda *args, **kwargs: listener)
        monkeypatch.setattr(asyncio, "run", lambda awaitable: runner.run(awaitable))
        assert cli._serve_command() == 1
    output = capsys.readouterr()
    assert "port 8765 is already in use" in output.err
    assert "AETHER is running" not in output.out
    build.assert_not_called()
    listener.close.assert_called_once()


async def test_link_and_agents_wait_for_uvicorn_startup(monkeypatch, capsys, tmp_path):
    import socket

    import uvicorn

    import aether.api
    from aether.runtime import bootstrap

    entered, release = asyncio.Event(), asyncio.Event()
    listener = Mock()
    runtime = SimpleNamespace(
        database=object(),
        models=SimpleNamespace(settings=SimpleNamespace(llm_configured=False)),
        engine=SimpleNamespace(request_stop=Mock()),
        run=AsyncMock(),
        close=AsyncMock(),
    )

    class Server:
        def __init__(self, config):
            self.started = False
            self.should_exit = False

        async def startup(self, sockets=None):
            assert sockets == [listener]
            entered.set()
            await release.wait()
            self.started = True

        async def serve(self, sockets=None):
            await self.startup(sockets)
            while not self.should_exit:
                await asyncio.sleep(0)

    monkeypatch.setattr(cli, "load_settings", lambda: AetherSettings(data_dir=tmp_path))
    monkeypatch.setattr(socket, "socket", lambda *args, **kwargs: listener)
    monkeypatch.setattr(bootstrap, "build_runtime", lambda settings: runtime)
    monkeypatch.setattr(aether.api, "create_app", lambda *args, **kwargs: object())
    monkeypatch.setattr(uvicorn, "Server", Server)
    pending = asyncio.create_task(cli._serve())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        assert "AETHER is running" not in capsys.readouterr().out
        runtime.run.assert_not_awaited()
        release.set()
        await asyncio.wait_for(pending, 5)
    finally:
        release.set()
        await pending
    output = capsys.readouterr().out
    assert "AETHER is running" in output and "/dashboard/setup" in output
    runtime.run.assert_awaited_once()
    runtime.close.assert_awaited_once()
    listener.close.assert_called_once()
