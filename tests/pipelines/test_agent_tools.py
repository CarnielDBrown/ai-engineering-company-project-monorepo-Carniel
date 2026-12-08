"""Typed external-tool and timeout tests for the LangGraph support agent."""

from concurrent.futures import TimeoutError
from threading import Event, Thread
from time import monotonic

import pytest

import agent_tools


def test_ticket_lookup_contract_excludes_free_text(monkeypatch):
    monkeypatch.setattr(agent_tools, "_lookup_ticket_now", lambda ticket_id: agent_tools.TicketLookupOutput(
        found=True,
        ticket_id=ticket_id,
        status="open",
        category="referral_issue",
        source="staff_report",
        branch="austin_north",
        is_critical=False,
        created_at=None,
        updated_at=None,
    ))

    result = agent_tools.lookup_ticket(482)

    assert result.found is True
    assert result.status == "open"
    assert "description" not in result.model_dump()
    assert "corrective_action" not in result.model_dump()


def test_ticket_lookup_timeout_returns_typed_fallback(monkeypatch):
    def raise_timeout(_ticket_id):
        raise TimeoutError()

    monkeypatch.setattr(agent_tools, "_lookup_ticket_now", raise_timeout)

    result = agent_tools.lookup_ticket(482)

    assert result.found is False
    assert result.error == "timeout"
    # The worker can still finish after the caller receives its bounded fallback.
    agent_tools._TOOL_EXECUTOR.shutdown(wait=True, cancel_futures=True)
    agent_tools._TOOL_EXECUTOR = agent_tools.ThreadPoolExecutor(
        max_workers=4, thread_name_prefix="agent-tool-test"
    )


def test_ticket_timeout_does_not_wait_for_worker_shutdown(monkeypatch):
    entered = Event()
    release = Event()

    def blocked_lookup(_ticket_id):
        entered.set()
        release.wait(timeout=5)
        return agent_tools.TicketLookupOutput(found=False, error="late")

    monkeypatch.setattr(agent_tools, "TOOL_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(agent_tools, "_lookup_ticket_now", blocked_lookup)
    result_holder = []
    started = monotonic()
    caller = Thread(target=lambda: result_holder.append(agent_tools.lookup_ticket(482)))
    caller.start()
    assert entered.wait(timeout=1)
    caller.join(timeout=0.5)
    elapsed = monotonic() - started
    release.set()

    assert not caller.is_alive()
    assert elapsed < 0.5
    assert result_holder[0].found is False
    assert result_holder[0].error == "timeout"
    agent_tools._TOOL_EXECUTOR.shutdown(wait=True, cancel_futures=True)
    agent_tools._TOOL_EXECUTOR = agent_tools.ThreadPoolExecutor(
        max_workers=4, thread_name_prefix="agent-tool-test"
    )


def test_inventory_lookup_contract_has_one_stock_responsibility(monkeypatch):
    monkeypatch.setattr(agent_tools, "_lookup_inventory_now", lambda payload: agent_tools.InventoryLookupOutput(
        found=True,
        product_id=12,
        name="Nitrile Gloves",
        sku="GLOVE-NIT-01",
        category="ppe",
        country="USA",
        current_stock=48,
    ))

    result = agent_tools.lookup_inventory(product_query="gloves")

    assert result.found is True
    assert result.current_stock == 48
    assert result.sku == "GLOVE-NIT-01"


@pytest.mark.parametrize("ticket_id", [0, -1])
def test_ticket_contract_rejects_invalid_ids(ticket_id):
    with pytest.raises(Exception):
        agent_tools.TicketLookupInput(ticket_id=ticket_id)
