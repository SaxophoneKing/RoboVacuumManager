"""Offline-tested V1 divide exchange contract; no live adapter or HA entry point."""
import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol


class LocalSplitPort(Protocol):
    """An injected, ready, single local session; only test doubles are supplied.

    Deliver all decoded envelopes on the calling event loop, in receive order,
    including multiple replies for one ID. Return an idempotent, non-raising
    listener cleanup. Operational send/subscription failures raise OSError
    (including TimeoutError). A failed subscription must not leave a listener.
    """

    def subscribe(
        self, on_reply: Callable[[object], None], on_disconnect: Callable[[], None]
    ) -> Callable[[], None]: ...

    async def send_once(self, request: dict) -> None:
        """Attempt a single send; no internal resend, reconnect, or fallback."""
        ...


@dataclass(frozen=True)
class SplitExchangeResult:
    status: Literal['not_sent', 'accepted', 'refused', 'unknown']
    reason: str
    retry_ack_seen: bool = False
    error_code: int | None = None

    @property
    def needs_map_readback(self) -> bool:
        """An accepted command (or unknown outcome) is not a verified divide."""
        return self.status in ('accepted', 'unknown')


def _split_request(preflight: Mapping, request_id: int) -> dict:
    """Check the report's envelope and copy only the wrapped split parameters."""
    if type(request_id) is not int or request_id <= 0:
        raise ValueError('Expected a positive integer RPC ID.')
    if preflight.get('status') != 'ready' or preflight.get('sent') is not False:
        raise ValueError('Expected the ready divide preflight report.')
    payload = preflight.get('payload')
    if not isinstance(payload, Mapping) or payload.get('method') != 'split_segment':
        raise ValueError('Expected a split_segment payload.')
    params = payload.get('params')
    if not isinstance(params, Mapping) or set(params) != {'data', 'need_retry'}:
        raise ValueError('Expected wrapped split parameters.')
    data, need_retry = params['data'], params['need_retry']
    segment = preflight.get('segment')
    if (type(need_retry) is not int or need_retry != 1 or not isinstance(data, list)
            or len(data) != 5 or any(type(value) is not int for value in data)
            or type(segment) is not int or segment <= 0 or data[0] != segment
            or [data[1:3], data[3:5]] != preflight.get('endpoints_mm') or data[1:3] == data[3:5]):
        raise ValueError('Split parameters do not match the preflight report.')
    return {'id': request_id, 'method': 'split_segment', 'params': {'data': list(data), 'need_retry': 1}}


async def exchange_native_split(
    port: LocalSplitPort, preflight: Mapping, *, request_id: int, timeout: float = 15.0
) -> SplitExchangeResult:
    """Exercise a single-send divide against an injected port, not a live client.

    The caller owns fresh ID allocation for the session. Geometry, map identity,
    authorization, dispatch serialization and map read-back are separate gates;
    envelope validation here does not make a report safe for live use.
    """
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('Expected a timeout in (0, 60] seconds.')
    request = _split_request(preflight, request_id)
    loop = asyncio.get_running_loop()
    terminal = loop.create_future()
    deadline = None
    ack_seen = False

    def on_reply(reply: object) -> None:
        nonlocal ack_seen
        if (deadline is None or loop.time() >= deadline or terminal.done()
                or not isinstance(reply, Mapping)):
            return
        reply_id = reply.get('id')
        if type(reply_id) is not int or reply_id != request_id:
            return
        # Use the decoded envelope before a one-result RPC helper can
        # unwrap the result and drop later replies for the same ID.
        error = reply.get('error')
        if error is not None:
            code = error.get('code') if isinstance(error, Mapping) else None
            if reply.get('result') is None and type(code) is int and code != 0:
                terminal.set_result(SplitExchangeResult('refused', 'terminal_error', ack_seen, code))
            return  # ambiguous or malformed errors are not terminal success
        result = reply.get('result')
        if result == ['retry'] or result == 'retry':
            ack_seen = True  # neither a resend instruction nor completion
        elif result == ['ok'] or result == 'ok':
            terminal.set_result(SplitExchangeResult('accepted', 'terminal_ok', ack_seen))

    def on_disconnect() -> None:
        if not terminal.done():
            status = 'unknown' if deadline is not None else 'not_sent'
            terminal.set_result(SplitExchangeResult(status, 'disconnected', ack_seen))

    try:
        unsubscribe = port.subscribe(on_reply, on_disconnect)
    except OSError:
        return SplitExchangeResult('not_sent', 'subscribe_failed')
    try:
        if terminal.done():
            return terminal.result()  # the session closed before dispatch
        deadline = loop.time() + timeout
        async with asyncio.timeout_at(deadline):
            await port.send_once(request)
            if loop.time() >= deadline:
                raise TimeoutError
            return await terminal
    except TimeoutError:
        return SplitExchangeResult('unknown', 'timeout', ack_seen)
    except OSError:
        # The write may have reached the vacuum even if the send raised.
        return SplitExchangeResult('unknown', 'send_failed', ack_seen)
    finally:
        terminal.cancel()
        unsubscribe()
