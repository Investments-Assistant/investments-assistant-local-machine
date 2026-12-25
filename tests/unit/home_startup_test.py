"""Exercise the application lifecycle without starting any external services."""

import runpy
import asyncio
import threading
from unittest.mock import Mock, AsyncMock, call, patch

import pytest

from src import app
from src.agent.clients import llama_cpp_client

pytestmark = pytest.mark.unit


@pytest.fixture
def services(monkeypatch):
    mocks = Mock()
    mocks.create_all_tables = AsyncMock()
    mocks.capture_control.shutdown = AsyncMock()
    for name in ("create_all_tables", "create_llm_client", "setup_scheduler", "shutdown_scheduler", "capture_control"):
        monkeypatch.setattr(app, name, getattr(mocks, name))
    return mocks


async def test_lifespan_loads_model_off_loop_before_serving_and_stops_in_order(services):
    loop_thread = threading.get_ident()

    def load_model():
        assert threading.get_ident() != loop_thread

    services.create_llm_client.side_effect = load_model
    startup = [call.create_all_tables(), call.create_llm_client(), call.setup_scheduler()]
    async with app.app.router.lifespan_context(app.app):
        services.create_all_tables.assert_awaited_once_with()
        assert services.mock_calls == startup

    assert services.mock_calls == [*startup, call.shutdown_scheduler(), call.capture_control.shutdown()]
    services.capture_control.shutdown.assert_awaited_once_with()


@pytest.mark.parametrize("failure", ["create_all_tables", "create_llm_client"])
async def test_failed_initialization_prevents_scheduler_and_readiness(services, failure):
    getattr(services, failure).side_effect = RuntimeError("initialization failed")
    with pytest.raises(RuntimeError, match="initialization failed"):
        async with app.app.router.lifespan_context(app.app):
            pytest.fail("Application accepted traffic after initialization failed")
    if failure == "create_all_tables":
        services.create_llm_client.assert_not_called()
    services.setup_scheduler.assert_not_called()


async def test_lifespan_cleans_up_and_propagates_runtime_failure(services):
    with pytest.raises(RuntimeError, match="serving failed"):
        async with app.app.router.lifespan_context(app.app):
            raise RuntimeError("serving failed")
    services.shutdown_scheduler.assert_called_once_with()
    services.capture_control.shutdown.assert_awaited_once_with()


def test_direct_entry_point_limits_websocket_size_and_queue():
    with patch("uvicorn.run") as run:
        runpy.run_path(app.__file__, run_name="__main__")
    run.assert_called_once()
    assert run.call_args.kwargs["ws_max_size"] == 131072
    assert run.call_args.kwargs["ws_max_queue"] == 4


@pytest.mark.parametrize("failure", ["invalid_json", "worker_error"])
async def test_structured_failure_discards_partial_output_and_releases_lock(failure):
    client = llama_cpp_client.LlamaCppClient.__new__(llama_cpp_client.LlamaCppClient)
    client._inference_lock = asyncio.Lock()

    async def stream(*args, **kwargs):
        yield {"choices": [{"delta": {"content": '{"partial":'}}]}
        if failure == "worker_error":
            raise RuntimeError("worker failed")
        yield {"choices": [{"delta": {}, "finish_reason": "stop"}]}

    client._stream_completion = stream
    with patch.object(llama_cpp_client, "dispatch_tool") as dispatch:
        events = [
            event
            async for event in client.stream_response(
                [{"role": "user", "content": "Review my portfolio."}],
                "Fixture system",
                response_schema={"type": "object"},
            )
        ]
    assert events == [{"type": "error", "code": "MODEL_STRUCTURED_OUTPUT_FAILED"}, {"type": "done"}]
    dispatch.assert_not_called()
    assert not client._inference_lock.locked()
