"""Single read-only status probe on the existing Core-owned Roborock V1 socket."""
import asyncio
from dataclasses import dataclass
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from typing import NamedTuple

# In 7.26.1, RequestMessage's normal allocator uses 10000..32767. Use a
# separate signed-16-bit range so this probe cannot match a Core RPC reply.
# Do not reuse IDs within the same Core process, even after timeouts.
_IDS = iter(range(1, 10000))
_TIMEOUT = 10.0
_SESSION_CHECK_INTERVAL = 0.2


class Bindings(NamedTuple):
    device_type: type
    v1_type: type
    local_type: type
    request: type
    request_protocol: int
    versions: tuple
    decode: object


@cache
def load_bindings():
    """Load the reviewed private API only on the exact supported version."""
    try:
        if version('python-roborock') != '7.26.1':
            return None
        from roborock.devices.device import RoborockDevice
        from roborock.devices.rpc.v1_channel import V1Channel
        from roborock.devices.transport.local_channel import LocalChannel
        from roborock.protocols.v1_protocol import LocalProtocolVersion, RequestMessage, decode_rpc_response
        from roborock.roborock_message import RoborockMessageProtocol
    except (ImportError, PackageNotFoundError):
        return None
    return Bindings(RoborockDevice, V1Channel, LocalChannel, RequestMessage,
                    RoborockMessageProtocol.GENERAL_REQUEST, tuple(LocalProtocolVersion), decode_rpc_response)


@dataclass(frozen=True)
class LanProbeResult:
    state: str
    send_attempts: int = 0
    request_id: int | None = None
    reply_id: int | None = None


def _is_status(data):
    # Keep the probe strict: accept a status dict or one wrapped status dict.
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    return (isinstance(data, dict) and type(data.get('state')) is int and data['state'] >= 0
            and type(data.get('battery')) is int and 0 <= data['battery'] <= 100)


async def probe_lan_status(device, api, *, timeout=_TIMEOUT, require_docked=False):
    """Subscribe, publish exactly once if ready, then accept only matching status.

    Never call the wrapper's RPC, subscription, connect, or close methods.
    No payload, status values, address, or exception text leaves this adapter.
    """
    if api is None or type(device) is not api.device_type:
        return LanProbeResult('unsupported')
    owner = getattr(device, '_channel', None)
    if type(owner) is not api.v1_type:
        return LanProbeResult('unsupported')
    local = getattr(owner, '_local_channel', None)
    if local is None:
        return LanProbeResult('not_connected')
    if type(local) is not api.local_type:
        return LanProbeResult('unsupported')

    def existing_session():
        return (getattr(device, '_channel', None) is owner
                and getattr(owner, '_local_channel', None) is local and local.is_connected is True)

    if not existing_session():
        return LanProbeResult('not_connected')
    protocol = local.protocol_version
    if not any(protocol is supported for supported in api.versions):
        return LanProbeResult('unsupported')

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    reply = loop.create_future()
    unsubscribe = None
    send_attempts = 0
    request_id = None
    non_status_reply = False

    def receive(frame):
        nonlocal non_status_reply
        if not send_attempts or reply.done() or loop.time() >= deadline or not existing_session():
            return
        try:
            # The library substitutes the transport sequence for an absent RPC
            # ID on an empty frame. Such an acknowledgment is not a status reply.
            if not frame.payload:
                return
            decoded = api.decode(frame)
            received_id = decoded.request_id
            if type(received_id) is not int or received_id != request_id:
                return
            if decoded.api_error is None and _is_status(decoded.data):
                status = decoded.data[0] if isinstance(decoded.data, list) else decoded.data
                # V1 states 8 and 100 are charging and charge complete.
                # The hardware test is stricter than the normal read-only probe.
                reply.set_result((received_id, not require_docked or (
                    status['state'] in (8, 100) and status.get('in_cleaning', 0) == 0)))
            else:
                non_status_reply = True
        except Exception:
            # Ignore other traffic or malformed data; never log a raw frame.
            return

    try:
        request_id = next(_IDS)
        request = api.request('get_status', params=None, request_id=request_id)
        message = request.encode_message(api.request_protocol, version=protocol)
        async with asyncio.timeout_at(deadline):
            unsubscribe = await local.subscribe(receive)
            if not existing_session():
                return LanProbeResult('not_connected')
            if loop.time() >= deadline:
                return LanProbeResult('not_sent')
            send_attempts = 1
            await local.publish(message)
            while not reply.done():
                if not existing_session():
                    return LanProbeResult('disconnected', send_attempts, request_id)
                await asyncio.wait((reply,), timeout=_SESSION_CHECK_INTERVAL)
            reply_id, allowed = reply.result()
            return LanProbeResult('matched' if allowed else 'not_docked', send_attempts, request_id, reply_id)
    except TimeoutError:
        if not send_attempts:
            return LanProbeResult('not_sent')
        return LanProbeResult('invalid_reply' if non_status_reply else 'timeout', send_attempts, request_id)
    except Exception:
        if not send_attempts:
            return LanProbeResult('not_sent')
        return LanProbeResult('send_failed', send_attempts, request_id)
    finally:
        reply.cancel()
        if unsubscribe is not None:
            unsubscribe()
