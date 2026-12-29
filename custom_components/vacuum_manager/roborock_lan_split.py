"""One split on the exact connected Core-owned V1 LAN socket; no fallback."""
import asyncio
import json

from .native_split_exchange import SplitExchangeResult, exchange_native_split
from .roborock_lan_probe import _IDS, _SESSION_CHECK_INTERVAL


def _envelope(frame):
    # Keep each RPC response (DPS 102), including intermediate responses and
    # numeric errors. The normal RPC helper resolves the first matching reply.
    try:
        message = json.loads(frame.payload)
        body = json.loads(message['dps']['102'])
        return body if isinstance(body, dict) else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def connected_split_port(device, api):
    if api is None or type(device) is not api.device_type:
        return None
    owner = getattr(device, '_channel', None)
    if type(owner) is not api.v1_type:
        return None
    local = getattr(owner, '_local_channel', None)
    if type(local) is not api.local_type:
        return None
    transport = getattr(local, '_transport', None)
    protocol = getattr(local, 'protocol_version', None)
    if transport is None or not any(protocol is version for version in api.versions):
        return None

    def current():
        return (getattr(device, '_channel', None) is owner
                and getattr(owner, '_local_channel', None) is local
                and getattr(local, '_transport', None) is transport
                and local.is_connected is True and local.protocol_version is protocol)

    return (local, protocol, current) if current() else None


async def send_lan_split(session, api, preflight, guard, *, timeout=15.0):
    """Install a direct listener and send only the payload built by preflight."""
    local, protocol, current = session
    on_reply = None
    unsubscribe = None
    monitor = None
    attempted = False
    request_id = None

    def receive(frame):
        if on_reply is not None and attempted and current():
            on_reply(_envelope(frame))

    class Port:
        def subscribe(self, listener, disconnected):
            nonlocal monitor, on_reply
            on_reply = listener

            async def watch():
                while current():
                    await asyncio.sleep(_SESSION_CHECK_INTERVAL)
                disconnected()

            monitor = asyncio.create_task(watch())
            return monitor.cancel

        async def send_once(self, request):
            nonlocal attempted
            # No yield between the final guards and calling the pinned LocalChannel.publish.
            if not current() or not guard():
                raise _BeforeDispatch
            message = api.request('split_segment', params=request['params'], request_id=request['id'])
            wire = message.encode_message(api.request_protocol, version=protocol)
            attempted = True
            await local.publish(wire)

    try:
        request_id = next(_IDS)
        if not current():
            raise _BeforeDispatch
        async with asyncio.timeout(3):
            unsubscribe = await local.subscribe(receive)
        result = await exchange_native_split(Port(), preflight, request_id=request_id, timeout=timeout)
    except _BeforeDispatch:
        result = SplitExchangeResult('not_sent', 'binding_or_session_changed')
    except Exception:
        # Never return underlying transport errors, payload, or device details.
        result = SplitExchangeResult('unknown' if attempted else 'not_sent', 'adapter_failed')
    finally:
        if unsubscribe is not None:
            unsubscribe()
        if monitor is not None:
            await asyncio.gather(monitor, return_exceptions=True)
    return result, int(attempted), request_id if attempted else None


class _BeforeDispatch(Exception):
    """A guard prevented the actual transport from being called."""
