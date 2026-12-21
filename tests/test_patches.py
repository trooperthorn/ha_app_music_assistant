"""The build-time edits of the server (no network)."""

from __future__ import annotations

import ast
import asyncio
import enum
import os
import re
import sys
import time
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "music_assistant_lm" / "patches"))

import folder_browser as folders  # noqa: E402
import hass_source_select as patch  # noqa: E402
import library_trash as trash  # noqa: E402
import play_source_steer as steer  # noqa: E402
import playlist_bridge as bridge  # noqa: E402
import sendspin_availability as availability  # noqa: E402
import sendspin_cast_delay as cast_delay  # noqa: E402
import sendspin_cast_status as cast_status  # noqa: E402
import sendspin_discovery_status as discovery  # noqa: E402
import sendspin_non_audio_clients as non_audio  # noqa: E402
import sendspin_opus_bitrate as opus  # noqa: E402
import sendspin_source_status as source_status  # noqa: E402
import sendspin_timing_status as timing  # noqa: E402

# streams_audio_2_11_1.py and sendspin_player_2_11_1.py are verbatim pinned
# copies of upstream, which deliberately uses PEP 758
# parenthesis-free multi-exception syntax (`except A, B:`, server PR #4254).
# That syntax is only valid on Python 3.14+ (the server's own requires-python
# and the container's venv); any test that compile()s or ast.parse()s one of
# these fixtures, or a patch result derived from one, cannot run below 3.14.
requires_py314 = pytest.mark.skipif(
    sys.version_info < (3, 14),
    reason="fixtures use PEP 758 syntax, valid only on Python 3.14+",
)

# the modules exactly as the pinned server release ships them
UPSTREAM = ROOT / "tests" / "fixtures" / "hass_player_2_11_1.py"
QUEUE_LOADER = ROOT / "tests" / "fixtures" / "queue_loader_2_11_1.py"
STREAMS_AUDIO = ROOT / "tests" / "fixtures" / "streams_audio_2_11_1.py"
# aiosendspin as server 2.11.1 pins it (aiosendspin[server]==14.0.0)
AIOSENDSPIN_CODECS = ROOT / "tests" / "fixtures" / "aiosendspin_codecs_14_0_0.py"
AIOSENDSPIN_PLAYER_V1 = ROOT / "tests" / "fixtures" / "aiosendspin_player_v1_14_0_0.py"
AIOSENDSPIN_TYPES = ROOT / "tests" / "fixtures" / "aiosendspin_types_14_0_0.py"
AIOSENDSPIN_PLAYER_MODEL = ROOT / "tests" / "fixtures" / "aiosendspin_player_model_14_0_0.py"
AIOSENDSPIN_CLIENT = ROOT / "tests" / "fixtures" / "aiosendspin_client_14_0_0.py"
SENDSPIN_PLAYER = ROOT / "tests" / "fixtures" / "sendspin_player_2_11_1.py"
PLAYER_MODEL = ROOT / "tests" / "fixtures" / "models_player_2_11_1.py"
QUEUE_HELPERS = ROOT / "tests" / "fixtures" / "player_queues_helpers_2_11_1.py"
BUILTIN_PROVIDER = ROOT / "tests" / "fixtures" / "builtin_provider_2_11_1.py"
CHROMECAST_SENDSPIN_BRIDGE = ROOT / "tests" / "fixtures" / "chromecast_sendspin_bridge_2_11_1.py"
SENDSPIN_PROVIDER = ROOT / "tests" / "fixtures" / "sendspin_provider_2_11_1.py"
SENDSPIN_SOURCE_PROVIDER = ROOT / "tests" / "fixtures" / "sendspin_sources_2_11_1.py"


@requires_py314
def test_current_sendspin_output_delay_wire_is_native_in_pinned_aiosendspin() -> None:
    """aiosendspin 11 ships what sendspin_output_delay_compat used to backport.

    The compat patch was retired at server 2.10.14: the current-spec delay command with
    its pre-rename fallback, state-advertised volume/mute, read-only volume reports and the
    client/state format are upstream now. This keeps the guarantees the patch's test made,
    against the unpatched pinned modules, so a regression upstream still fails here.
    """
    assert not (ROOT / "music_assistant_lm" / "patches" / "sendspin_output_delay_compat.py").exists()
    assert "sendspin_output_delay_compat.py" not in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    types_source = AIOSENDSPIN_TYPES.read_text(encoding="utf-8")
    model_source = AIOSENDSPIN_PLAYER_MODEL.read_text(encoding="utf-8")
    role_source = AIOSENDSPIN_PLAYER_V1.read_text(encoding="utf-8")
    provider_source = SENDSPIN_PLAYER.read_text(encoding="utf-8")
    assert 'SET_OUTPUT_DELAY = "set_output_delay"' in types_source
    assert 'SET_STATIC_DELAY = "set_static_delay"' in types_source
    # a pre-rename static_delay_ms report lands on output_delay_ms
    assert '_LEGACY_DELAY_KEY = "static_delay_ms"' in model_source
    assert "format: SupportedAudioFormat | None = None" in model_source
    # read-only volume and mute reports apply; supported_commands only gates commands
    assert "Reported volume and mute apply even when not settable" in role_source
    assert "self._apply_state_format(state)" in role_source
    # MA gates the delay setting on either spelling and follows the advertised commands
    assert "_OUTPUT_DELAY_COMMANDS = frozenset({PlayerCommand.SET_OUTPUT_DELAY, PlayerCommand.SET_STATIC_DELAY})" in (
        provider_source
    )
    assert "player_role.set_output_delay(config_value)" in provider_source
    assert "self._sync_control_features(role.state_supported_commands)" in provider_source

    role_tree = ast.parse(role_source)
    role_class = next(node for node in role_tree.body if isinstance(node, ast.ClassDef) and node.name == "PlayerV1Role")
    methods = [node for node in role_class.body if isinstance(node, ast.FunctionDef)
               and node.name in ("set_volume", "set_mute", "set_output_delay")]
    assert len(methods) == 3
    class_source = "class Role:\n" + "\n".join(
        "\n".join("    " + line for line in ast.unparse(method).splitlines()) for method in methods
    )
    commands = SimpleNamespace(
        VOLUME="volume", MUTE="mute", SET_STATIC_DELAY="set_static_delay", SET_OUTPUT_DELAY="set_output_delay"
    )
    namespace = {
        "PlayerCommand": commands,
        "ServerCommandMessage": lambda payload: payload,
        "ServerCommandPayload": lambda player: player,
        "PlayerCommandPayload": lambda **kwargs: kwargs,
    }
    exec(class_source, namespace)  # noqa: S102
    role = namespace["Role"]()
    sent = []
    role._client = SimpleNamespace(send_message=sent.append)
    role.state_supported_commands = ["volume", "mute", "set_output_delay"]
    role.set_volume(42)
    role.set_mute(True)
    role.set_output_delay(250)
    assert sent == [
        {"command": "volume", "volume": 42},
        {"command": "mute", "mute": True},
        {"command": "set_output_delay", "output_delay_ms": 250},
    ]
    sent.clear()
    # a legacy client still gets a delay command it can act on; the model serializes
    # output_delay_ms under the static_delay_ms wire key for that command
    role.state_supported_commands = ["set_static_delay"]
    role.set_output_delay(250)
    assert sent == [{"command": "set_static_delay", "output_delay_ms": 250}]
    assert 'd["static_delay_ms"] = d.pop("output_delay_ms")' in model_source
    sent.clear()
    role.state_supported_commands = []
    role.set_volume(42)
    role.set_output_delay(250)
    assert sent == []


@requires_py314
def test_sendspin_occupied_client_updates_music_assistant_availability() -> None:
    client_source = AIOSENDSPIN_CLIENT.read_text(encoding="utf-8")
    player_source = SENDSPIN_PLAYER.read_text(encoding="utf-8")
    client_patched = availability.apply(client_source, availability.CLIENT_MODULE)
    player_patched = availability.apply(player_source, availability.PLAYER_MODULE)
    assert availability.apply(client_patched, availability.CLIENT_MODULE) == client_patched
    assert availability.apply(player_patched, availability.PLAYER_MODULE) == player_patched
    assert "sendspin_availability.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    assert "self._attr_available = sendspin_client.available" in player_patched
    with pytest.raises(SystemExit, match="anchor found 0 times"):
        availability.apply("class SendspinClient: pass", availability.CLIENT_MODULE)

    tree = ast.parse(client_patched)
    client_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinClient")
    methods = [
        node for node in client_class.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name in ("set_availability", "handle_availability_change")
    ]
    assert len(methods) == 2
    runtime = {"ClientAvailabilityChangedEvent": lambda available: ("availability", available)}
    method_source = "\n".join(
        f"    {line}" for method in methods for line in ast.unparse(method).splitlines()
    )
    exec("from __future__ import annotations\nclass TestClient:\n" + method_source, runtime)  # noqa: S102
    updates = []
    events = []
    transitions = []
    test_client = runtime["TestClient"]()
    test_client._available = True
    test_client._roles = {}
    test_client._client_id = "occupied-speaker"
    test_client._signal_event = events.append
    test_client._server = type("Server", (), {
        "_signal_client_updated": lambda self, client_id: updates.append(client_id),
    })()

    async def transition():
        transitions.append("solo-stopped")

    test_client._leave_to_solo_group = transition
    asyncio.run(test_client.handle_availability_change(False))
    assert test_client._available is False
    assert updates == ["occupied-speaker"]
    assert events == [("availability", False)]
    assert transitions == ["solo-stopped"]
    asyncio.run(test_client.handle_availability_change(True))
    assert test_client._available is True
    assert updates == ["occupied-speaker", "occupied-speaker"]
    assert transitions == ["solo-stopped"]  # returning available never auto-rejoins
    # a client/state that repeats the current availability publishes nothing
    asyncio.run(test_client.set_availability(True))
    assert updates == ["occupied-speaker", "occupied-speaker"]


@requires_py314
def test_sendspin_source_status_and_guarded_stop() -> None:
    original = SENDSPIN_SOURCE_PROVIDER.read_text(encoding="utf-8")
    patched = source_status.apply(original)
    assert source_status.apply(patched) == patched
    assert '"sendspin_source/status"' in patched
    assert "required_scope=Scope.CONFIG_PROVIDERS_READ" in patched
    assert "self._status_unsubscribe()" in patched
    assert "sendspin_source_status.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="Sendspin source status anchor found 0 times"):
        source_status.apply("class SendspinSources: pass")
    # registered when the provider starts following its clients, released when it stops
    start = patched.split("    def start(self) -> None:", 1)[1].split("    async def stop(self) -> None:", 1)[0]
    assert '"sendspin_source/status"' in start
    assert '"sendspin_source/stop"' in start
    assert "required_scope=Scope.PLAYERS_CONTROL" in start
    assert "self._stop_unsubscribe()" in patched

    tree = ast.parse(patched)
    provider = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinSources")
    method = next(node for node in provider.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "source_status")
    method_source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())
    runtime = {
        "cast": cast,
        "time": time,
        "TARGET_LATENCY_MS": 500,
        "create_uri": lambda media_type, instance, item: f"{instance}://{media_type}/{item}",
        "MediaType": type("MediaType", (), {"AUDIO_SOURCE": "audio_source"}),
        "PlayerCommandFailed": RuntimeError,
    }
    exec("from __future__ import annotations\nclass Provider:\n" + method_source, runtime)  # noqa: S102

    client = type("Client", (), {"client_id": "source-a", "info_or_none": type("Info", (), {"name": "Turntable"})()})()
    session = type(
        "Session",
        (),
        {
            "player_id": "living-room",
            "owner_player_id": "living-room",
            "playback_session_id": "session-1",
            "bridge": type("Bridge", (), {"occupancy_us": 72_600})(),
            "ingest_task": type("Task", (), {"done": lambda self: False})(),
            "pcm_received": type("Event", (), {"is_set": lambda self: True})(),
            "last_pcm_monotonic": time.monotonic() - 0.05,
        },
    )()
    state = type("State", (), {"session": session, "signal": type("Signal", (), {"value": "present"})()})()
    instance = runtime["Provider"]()
    instance._clients = {"source-a": state}
    instance.provider = type(
        "Sendspin", (),
        {"instance_id": "sendspin--1", "server_api": type("Server", (), {"connected_clients": [client]})()},
    )()
    instance._get_source_role = lambda _: object()
    instance._unloading = False
    result = asyncio.run(instance.source_status())
    assert result["api_version"] == 1
    # the module's fixed target at 2.11.1; the fixture must still define it
    assert result["target_latency_ms"] == 500
    assert "\nTARGET_LATENCY_MS = 500\n" in original
    assert result["sources"][0]["signal"] == "present"
    assert result["sources"][0]["selected_player_id"] == "living-room"
    assert result["sources"][0]["source_uri"] == "sendspin--1://audio_source/source-a"
    assert result["sources"][0]["playback_session_id"] == "session-1"
    assert result["sources"][0]["receiving_pcm"] is True
    assert 0 <= result["sources"][0]["last_pcm_age_ms"] < 1000
    assert result["sources"][0]["bridge_buffer_ms"] == 73
    assert "measured_latency_ms" not in result
    session.last_pcm_monotonic = time.monotonic() - 3
    stale = asyncio.run(instance.source_status())
    assert stale["sources"][0]["receiving_pcm"] is False
    assert stale["sources"][0]["last_pcm_age_ms"] >= 2000
    assert stale["sources"][0]["bridge_buffer_ms"] is None

    stop_method = next(node for node in provider.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "stop_source")
    stop_source = "\n".join(f"    {line}" for line in ast.unparse(stop_method).splitlines())
    exec("from __future__ import annotations\nclass StopProvider:\n" + stop_source, runtime)  # noqa: S102
    stops = []
    checks = []

    async def deselect_source(player_id, **kwargs):
        stops.append((player_id, kwargs))

    stopper = runtime["StopProvider"]()
    stopper._clients = instance._clients
    stopper.provider = instance.provider
    stopper.mass = type("Mass", (), {
        "player_queues": type("Queues", (), {"_check_player_permission": lambda self, player: checks.append(player)})(),
        "players": type("Players", (), {"deselect_source": staticmethod(deselect_source)})(),
    })()
    with pytest.raises(RuntimeError, match="selection changed"):
        asyncio.run(stopper.stop_source("source-a", "stale-session"))
    assert not stops
    asyncio.run(stopper.stop_source("source-a", "session-1"))
    assert checks == ["living-room"]
    assert stops == [("living-room", {
        "provider_instance_id": "sendspin--1",
        "source_id": "source-a",
        "playback_session_id": "session-1",
    })]


@requires_py314
def test_sendspin_non_audio_roles_never_create_audio_player() -> None:
    original = SENDSPIN_PROVIDER.read_text(encoding="utf-8")
    patched = non_audio.apply(discovery.apply(original))
    assert non_audio.apply(patched) == patched
    assert "sendspin_non_audio_clients.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="Sendspin non-audio anchor found 0 times"):
        non_audio.apply("class SendspinProvider: pass")

    tree = ast.parse(patched)
    provider = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinProvider")
    method = next(node for node in provider.body if isinstance(node, ast.FunctionDef) and node.name == "_create_player")
    method_source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())

    class Audio:
        def __init__(self, *_: object, **__: object) -> None:
            self.static_delay_default_ms = None
            self.session_only = False
            self.device_info = None

    class Display:
        is_web_player = False
        session_only = True
        device_info = None

        def __init__(self, *_: object, **__: object) -> None:
            self._attr_supported_features = {"set_members"}

    class Source:
        session_only = True
        device_info = None

        def __init__(self, *_: object, **__: object) -> None:
            pass

    kinds = type(
        "Kinds", (),
        {"DISPLAY": "display", "VISUALIZER": "visualizer", "LIGHT": "light", "CONTROLLER": "controller"},
    )
    runtime = {
        "SendspinPlayer": Audio,
        "SendspinVisualizerPlayer": Display,
        "SendspinSourcePlayer": Source,
        "SendspinMultiChannelPlayer": Audio,
        "SendspinBasePlayer": object,
        "MULTI_CHANNEL_ID_PREFIX": "multichannel_",
        "CONF_UNDERLYING_PLAYER_ID": "underlying_player_id",
        "PlayerType": kinds,
        "ProtocolRole": type("ProtocolRole", (), {"NATIVE": "native"}),
        "role_family": lambda role: role.split("@", 1)[0],
    }
    exec("from __future__ import annotations\nclass Provider:\n" + method_source, runtime)  # noqa: S102
    instance = runtime["Provider"]()
    bridge_maps = sorted(
        {node.attr for node in ast.walk(method) if isinstance(node, ast.Attribute) and node.attr.startswith("_bridge_")}
    )
    assert bridge_maps, "the pinned _create_player no longer reads its bridge maps"
    for attr in bridge_maps:
        setattr(instance, attr, {})
    instance._device_role = lambda player: "audio"
    stored = type("Config", (), {"get_protocol_value": lambda self, *_: None})()
    instance.mass = type("Mass", (), {"config": stored})()

    def create(*roles: str, product_name: str | None = None) -> object:
        device_info = type("DeviceInfo", (), {"product_name": product_name})() if product_name else None
        info = type("Info", (), {"device_info": device_info})()
        client = type("Client", (), {"negotiated_role_ids": roles, "info": info})()
        return instance._create_player("test-client", client, None)

    assert isinstance(create("player@v1"), Audio)
    assert isinstance(create("source@v1"), Source)
    # the server's own classification at 2.11.1, which the patch must leave alone
    for role, kind in (
        ("metadata@v1", "display"), ("artwork@v1", "display"), ("color@v1", "light"),
        ("visualizer@v1", "visualizer"), ("controller@v1", "controller"),
    ):
        result = create(role)
        assert isinstance(result, Display), role
        assert result._attr_type == kind
        assert result._attr_supported_features == {"set_members"}
        assert result.is_web_player is False
    # the patch: a role family the server does not know, and no roles at all
    for roles in (("telemetry@v1",), ()):
        unknown = create(*roles)
        assert isinstance(unknown, Display), roles
        assert unknown._attr_type == "display"
        assert unknown._attr_supported_features == set()
    artwork_display = create("artwork@v1", product_name="Music Assistant Display")
    assert artwork_display.is_web_player is True
    assert artwork_display._attr_private is True
    browser_display = create("metadata@v1", product_name="Music Assistant Display")
    assert isinstance(browser_display, Display)
    assert browser_display.is_web_player is True
    assert browser_display._attr_private is True


@requires_py314
def test_sendspin_discovery_status_is_read_only_and_admin_scoped() -> None:
    patched = discovery.apply(SENDSPIN_PROVIDER.read_text(encoding="utf-8"))
    assert discovery.apply(patched) == patched
    assert "sendspin_discovery_status.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    assert '"sendspin/discovery_status"' in patched
    assert '"sendspin/display_capabilities"' in patched
    assert "required_scope=Scope.CONFIG_PROVIDERS_READ" in patched
    assert "required_scope=Scope.PLAYERS_CONTROL" in patched
    # 2.11.1 dropped the SENDSPIN_SERVER_PORT constant; a leftover reference would only fail when called
    assert "SENDSPIN_SERVER_PORT" not in patched
    with pytest.raises(SystemExit, match="Sendspin discovery anchor found 0 times"):
        discovery.apply("class SendspinProvider: pass")

    tree = ast.parse(patched)
    provider = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinProvider")
    capabilities_method = next(
        node for node in provider.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "display_capabilities"
    )
    capabilities_source = "\n".join(f"    {line}" for line in ast.unparse(capabilities_method).splitlines())
    capabilities_runtime: dict[str, object] = {}
    exec("from __future__ import annotations\nclass Provider:\n" + capabilities_source, capabilities_runtime)  # noqa: S102
    assert asyncio.run(capabilities_runtime["Provider"]().display_capabilities()) == {
        "api_version": 1, "browser_display_pairing": True,
    }
    method = next(node for node in provider.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "discovery_status")
    method_source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())

    def manual_url(address: str) -> str:
        if address == "bad":
            raise ValueError("invalid address")
        if "://" in address:
            return address
        return f"ws://{address}/sendspin"

    runtime = {
        "_manual_client_url": manual_url,
        "urlsplit": __import__("urllib.parse", fromlist=["urlsplit"]).urlsplit,
        "CONF_ALLOW_LEGACY_CLIENTS": "allow_legacy_clients",
    }
    exec("from __future__ import annotations\nclass Provider:\n" + method_source, runtime)  # noqa: S102
    instance = runtime["Provider"]()
    instance._manual_ip_config = (
        "192.168.1.10", "bad", "ws://user:pass@192.168.1.11:8927/secret?token=abc",
    )
    instance.server_port = 8927
    instance.server_api = type(
        "Server",
        (),
        {
            "_tcp_site": object(),
            "_mdns_service": object(),
            "_mdns_browser": None,
            "_mdns_client_urls": {"Living Room._sendspin._tcp.local.": "ws://192.168.1.20:8927/sendspin?token=hidden"},
            "clients": [object(), object()],
            "connected_clients": [object()],
        },
    )()
    instance.mass = type("Mass", (), {"streams": type("Streams", (), {"bind_ip": "127.0.0.1", "publish_ip": "192.168.1.2"})()})()
    instance.config = type("Config", (), {"get_value": lambda self, *_: False})()
    status = asyncio.run(instance.discovery_status())
    assert status["api_version"] == 1
    assert status["listener_active"] is True
    assert status["advertising_active"] is True
    assert status["client_discovery_active"] is False
    assert status["connected_clients"] == 1
    assert status["manual_addresses"] == [
        {"address": "ws://192.168.1.10", "valid": True},
        {"address": "[invalid address]", "valid": False},
        {"address": "ws://192.168.1.11:8927", "valid": True},
    ]
    assert status["discovered_services"] == [
        {"name": "Living Room._sendspin._tcp.local.", "url": "ws://192.168.1.20:8927"},
    ]
    assert not any(secret in str(status) for secret in ("user", "pass", "secret", "token", "hidden"))
    assert status["legacy_clients_allowed"] is False
    assert "pairing" not in str(status).lower()


@requires_py314
def test_sendspin_timing_reports_are_observed_not_inferred_from_config() -> None:
    original = SENDSPIN_PLAYER.read_text(encoding="utf-8")
    patched = timing.apply(cast_delay.apply(opus.apply(original, opus.EDITS[opus.PROVIDER])))
    assert timing.apply(patched) == patched
    assert "sendspin_timing_status.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="Sendspin timing anchor found 0 times"):
        timing.apply("class SendspinPlayer: pass")
    assert "self.extra_attributes.pop(key, None)" in patched

    tree = ast.parse(patched)
    player = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinPlayer")
    method = next(node for node in player.body if isinstance(node, ast.FunctionDef) and node.name == "event_cb")
    method_source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())

    class Event:
        def __init__(self, **values):
            self.__dict__.update(values)

    class VolumeChangedEvent(Event):
        pass

    class OutputDelayChangedEvent(Event):
        pass

    class RequiredLeadTimeChangedEvent(Event):
        pass

    class MinBufferChangedEvent(Event):
        pass

    namespace = {
        "VolumeChangedEvent": VolumeChangedEvent,
        "OutputDelayChangedEvent": OutputDelayChangedEvent,
        "RequiredLeadTimeChangedEvent": RequiredLeadTimeChangedEvent,
        "MinBufferChangedEvent": MinBufferChangedEvent,
        "time": __import__("time"),
        "CONF_SENDSPIN_STATIC_DELAY": "sendspin_static_delay",
    }
    exec("from __future__ import annotations\nclass Player:\n" + method_source, namespace)  # noqa: S102
    instance = namespace["Player"]()
    instance.extra_attributes = {}
    instance.logger = type("Logger", (), {"debug": lambda self, *_: None})()
    instance.config = type(
        "Config", (), {"values": {"sendspin_static_delay": 260}, "get_value": lambda self, *_: 260}
    )()
    instance.static_delay_default_ms = 0
    changes: list[str] = []
    instance.update_state = lambda: changes.append("event")
    instance.event_cb(None, OutputDelayChangedEvent(output_delay_ms=260))
    instance.event_cb(None, RequiredLeadTimeChangedEvent(required_lead_time_ms=125))
    instance.event_cb(None, MinBufferChangedEvent(min_buffer_ms=80))
    assert instance.extra_attributes["sendspin_output_delay_ms"] == 260
    assert instance.extra_attributes["sendspin_startup_lead_ms"] == 125
    assert instance.extra_attributes["sendspin_min_buffer_ms"] == 80
    assert instance.extra_attributes["sendspin_timing_reported_at"] > 0
    assert changes == ["event", "event", "event"]


@requires_py314
def test_sendspin_timing_reported_before_the_protocol_is_attached_is_kept() -> None:
    import asyncio
    from types import SimpleNamespace

    patched = timing.apply(cast_delay.apply(opus.apply(SENDSPIN_PLAYER.read_text(encoding="utf-8"), opus.EDITS[opus.PROVIDER])))
    player = next(node for node in ast.parse(patched).body if isinstance(node, ast.ClassDef) and node.name == "SendspinPlayer")
    method = next(node for node in player.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "on_attach")
    source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())
    namespace = {
        "time": __import__("time"),
        "PlayerPersistentState": lambda: SimpleNamespace(output_delay_ms=0, required_lead_time_ms=250, min_buffer_ms=1000),
    }
    exec("from __future__ import annotations\nclass Base:\n    async def on_attach(self, player): pass\n", namespace)  # noqa: S102
    exec("from __future__ import annotations\nclass Protocol(Base):\n" + source, namespace)  # noqa: S102
    protocol = namespace["Protocol"]()
    protocol.extra_attributes = {}
    protocol.stop_taking_volume_reports = lambda: None
    protocol.control_features_pinned = True
    protocol._player_role = SimpleNamespace(
        get_player_volume=lambda: None, get_player_muted=lambda: None, state_supported_commands=[],
        output_delay_ms=180, required_lead_time_ms=250, min_buffer_ms=400,
    )
    asyncio.run(protocol.on_attach(None))
    reported_at = protocol.extra_attributes.pop("sendspin_timing_reported_at")
    # the lead time equals the role's default, so nothing says that it was reported
    assert protocol.extra_attributes == {"sendspin_output_delay_ms": 180, "sendspin_min_buffer_ms": 400}
    assert reported_at > 0


def test_player_publishes_the_timing_of_a_bridge_on_another_protocol() -> None:
    """A player only publishes its device protocol's attributes; the Cast bridge is not that protocol."""
    from types import SimpleNamespace

    patched = timing.apply(PLAYER_MODEL.read_text(encoding="utf-8"), timing.PLAYER_MODEL)
    assert timing.apply(patched, timing.PLAYER_MODEL) == patched
    with pytest.raises(SystemExit, match="Sendspin timing anchor found 0 times"):
        timing.apply("class Player: pass", timing.PLAYER_MODEL)
    player = next(node for node in ast.parse(patched).body if isinstance(node, ast.ClassDef) and node.name == "Player")
    method = next(node for node in player.body if isinstance(node, ast.FunctionDef) and node.name == "_extra_attributes")
    source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())
    namespace: dict = {}
    exec("from __future__ import annotations\nclass Player:\n" + source, namespace)  # noqa: S102
    cast = SimpleNamespace(extra_attributes={"sendspin_cast_state": "playing"})
    bridge = SimpleNamespace(extra_attributes={"sendspin_output_delay_ms": 260, "private": "x"})
    instance = namespace["Player"]()
    instance.device_protocol = cast
    instance._protocols = {"cast": cast, "bridge": bridge}
    assert instance._extra_attributes == {"sendspin_cast_state": "playing", "sendspin_output_delay_ms": 260}
    # the timing goes with the bridge, and nothing was written to the device protocol
    del instance._protocols["bridge"]
    assert instance._extra_attributes == {"sendspin_cast_state": "playing"}
    instance.device_protocol = None
    assert instance._extra_attributes == {}


@requires_py314
def test_timing_main_patches_both_files_once(tmp_path: Path) -> None:
    player = tmp_path / "player.py"
    model = tmp_path / "model.py"
    player.write_bytes(SENDSPIN_PLAYER.read_bytes())
    model.write_bytes(PLAYER_MODEL.read_bytes())
    assert timing.main(["x", str(player), str(model)]) == 0
    first = (player.read_bytes(), model.read_bytes())
    assert all(timing.MARKER.encode() in text for text in first)
    assert timing.main(["x", str(player), str(model)]) == 0
    assert (player.read_bytes(), model.read_bytes()) == first
    with pytest.raises(SystemExit, match="expected no paths or 2"):
        timing.main(["x", str(player)])


def test_sendspin_switch_is_advertised_by_the_pinned_aiosendspin() -> None:
    """The retired sendspin_controller_switch patch must stay unnecessary.

    aiosendspin's controller group role advertises `switch` itself from 14.0.0
    (as pinned by server 2.11.1), so the patch that added it to the server's
    own command list was removed. If a later release drops it here, bring the
    patch back instead of losing the command silently.
    """
    group_role = ROOT / "tests" / "fixtures" / "aiosendspin_controller_group_14_0_0.py"
    source = group_role.read_text(encoding="utf-8")
    method = source.split("def _get_supported_commands(", 1)[1].split("\n    def ", 1)[0]
    assert "MediaCommand.SWITCH" in method
    assert "sendspin_controller_switch" not in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")


@requires_py314
def test_cast_receiver_states_reach_player_without_log_text() -> None:
    original = CHROMECAST_SENDSPIN_BRIDGE.read_text(encoding="utf-8")
    patched = cast_status.apply(original)
    assert cast_status.apply(patched) == patched
    assert "sendspin_cast_status.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="Cast status anchor found 0 times"):
        cast_status.apply("class SendspinCastController: pass")

    tree = ast.parse(patched)
    controller = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinCastController")

    class BaseController:
        def __init__(self, namespace):
            self.namespace = namespace

    class Logger:
        def error(self, *_args):
            pass

    namespace = {
        "BaseController": BaseController,
        "SENDSPIN_CAST_NAMESPACE": "cast",
        "_CAST_LOG_LEVEL_MAP": {},
        "logging": __import__("logging"),
    }
    exec("from __future__ import annotations\n" + ast.unparse(controller), namespace)  # noqa: S102
    seen: list[str] = []
    receiver = namespace["SendspinCastController"](Logger(), on_cast_status=seen.append)
    for state in ("connecting", "connected", "playing", "stopped", "error", "unknown"):
        receiver._handle_status({"state": state, "message": "private receiver diagnostic"})
    assert seen == ["connecting", "connected", "playing", "stopped", "error"]

    bridge = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinChromecastBridge")
    methods = [
        node
        for node in bridge.body
        if isinstance(node, ast.FunctionDef)
        and node.name in {"_publish_cast_receiver_status", "_clear_cast_receiver_status", "_on_stream_start", "_start_launch"}
    ]
    method_source = "\n".join("\n".join(f"    {line}" for line in ast.unparse(method).splitlines()) for method in methods)

    class PlayerCommandFailed(Exception):
        pass

    runtime = {"PlayerCommandFailed": PlayerCommandFailed}
    exec("from __future__ import annotations\nclass Bridge:\n" + method_source, runtime)  # noqa: S102
    def protocol():
        return type("Protocol", (), {"extra_attributes": {}, "update_state": lambda self: seen.append("event")})()

    # before the Cast protocol is attached to a player, the state is kept on the Cast protocol
    cast_protocol = protocol()
    cast_protocol.player = None
    bridge_instance = runtime["Bridge"]()
    bridge_instance.cast_player = cast_protocol
    bridge_instance._cast_status_protocol = None
    bridge_instance._cast_status_stopped = False
    bridge_instance._publish_cast_receiver_status("connecting")
    assert cast_protocol.extra_attributes == {"sendspin_cast_state": "connecting"}
    # once attached it goes to the player's device protocol, the only one whose
    # extra attributes server 2.11 serves, even when that is not the Cast protocol
    player = protocol()
    cast_protocol.player = type("Owner", (), {"device_protocol": player})()
    seen.clear()
    bridge_instance._publish_cast_receiver_status("connecting")
    bridge_instance._publish_cast_receiver_status("connecting")
    # one event for the protocol that lost the state, one for the protocol that got it
    assert seen == ["event", "event"]
    assert cast_protocol.extra_attributes == {}
    bridge_instance._publish_cast_receiver_status("error", "launch_timeout")
    assert player.extra_attributes["sendspin_cast_failure"] == "launch_timeout"
    bridge_instance._publish_cast_receiver_status("error", "private receiver diagnostic")
    assert player.extra_attributes == {
        "sendspin_cast_state": "error",
        "sendspin_cast_failure": "receiver_error",
    }
    bridge_instance._publish_cast_receiver_status("connected")
    assert player.extra_attributes == {"sendspin_cast_state": "connected"}
    bridge_instance._publish_cast_receiver_status("error", "device_unavailable")
    assert player.extra_attributes["sendspin_cast_failure"] == "device_unavailable"
    assert 'self._resolve_cast_app_ready(PlayerCommandFailed(f"{self.cast_player.display_name} is unavailable."))' in patched
    # 2.11 resolves the waiting command on a launch timeout itself; the patch only adds the state
    timeout_branch = patched.split("        except TimeoutError:\n", 1)[1].split("        except Exception as err:", 1)[0]
    assert timeout_branch.count('self._publish_cast_receiver_status("error", "launch_timeout")') == 1
    assert timeout_branch.count("self._resolve_cast_app_ready(") == 1
    assert 'self._resolve_cast_app_ready(PlayerCommandFailed(f"Failed to launch Sendspin on {self.cast_player.display_name}."))' in patched
    # the launch exception path and the receiver-refused path both publish launch_failed
    assert patched.count('self._publish_cast_receiver_status("error", "launch_failed")') == 2
    assert seen[-5:] == ["event"] * 5

    class BridgeLogger:
        def debug(self, *_args):
            pass

        def warning(self, *_args):
            pass

    failed: list[BaseException] = []
    bridge_instance.logger = BridgeLogger()
    bridge_instance.cast_player = type(
        "CastPlayer", (), {"available": False, "display_name": "Kitchen TV", "player": cast_protocol.player}
    )()
    bridge_instance.ensure_cast_app_ready = lambda: None
    bridge_instance._resolve_cast_app_ready = failed.append
    bridge_instance._cast_app_connected = False
    bridge_instance._launch_task = None
    bridge_instance._on_stream_start(type("Request", (), {"connection_reason": "playback"})())
    assert isinstance(failed[0], PlayerCommandFailed)
    assert "unavailable" in str(failed[0])
    assert player.extra_attributes["sendspin_cast_failure"] == "device_unavailable"


def _cast_bridge(reply: str = "start", refusal: str | None = None):
    """The whole patched bridge class on a Cast protocol that answers a launch as given."""
    import contextlib
    import logging
    import typing
    tree = ast.parse(cast_status.apply(CHROMECAST_SENDSPIN_BRIDGE.read_text(encoding="utf-8")))
    source = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinChromecastBridge")
    namespace = {
        "asyncio": asyncio, "suppress": contextlib.suppress, "cast": typing.cast, "logging": logging,
        "PlayerCommandFailed": type("PlayerCommandFailed", (Exception,), {}),
        "LAUNCH_CANCELLED": "CANCELLED", "APP_LAUNCH_TIMEOUT": 0.01, "SENDSPIN_CAST_APP_ID": "app",
        "CONF_SENDSPIN_UNSUPPORTED": "sendspin_unsupported", "holds_bridge_client": lambda *_args: False,
        "_identify_message": dict,
    }
    exec("from __future__ import annotations\n" + ast.unparse(source), namespace)  # noqa: S102

    updates: list[dict] = []
    stored: dict[str, object] = {}
    tasks: list[asyncio.Task] = []

    def create_task(coro):
        tasks.append(asyncio.get_running_loop().create_task(coro, eager_start=True))
        return tasks[-1]

    def launch_app(_app_id, *, force_launch, callback_function):
        if reply != "silence":
            callback_function(reply == "start", None)

    receiver = SimpleNamespace(launch_app=launch_app, launch_failure=SimpleNamespace(reason=refusal))
    cast_player = SimpleNamespace(
        protocol_id="cc", display_name="TV", available=True, extra_attributes={}, on_app_status_changed=None,
        cancel_pending_app_quit=lambda: None, unregister_client_handler=lambda _handler: None,
        cc=SimpleNamespace(app_id=None, socket_client=SimpleNamespace(receiver_controller=receiver)),
    )
    cast_player.update_state = lambda: updates.append(dict(cast_player.extra_attributes))
    cast_player.player = SimpleNamespace(device_protocol=cast_player)
    mass = SimpleNamespace(
        loop=asyncio.get_running_loop(), create_task=create_task,
        config=SimpleNamespace(
            get_protocol_value=lambda _id, key: stored.get(key),
            set_protocol_value=lambda _id, key, value: stored.__setitem__(key, value),
        ),
    )
    provider = SimpleNamespace(mass=mass, logger=logging.getLogger("test"))
    bridge = namespace["SendspinChromecastBridge"](provider, cast_player, SimpleNamespace(), "client")

    async def evaluate_bridge(_protocol):
        # the bridge manager stops the bridge of a device that was marked unsupported
        await bridge.stop()

    provider.bridge_manager = SimpleNamespace(evaluate_bridge=evaluate_bridge)
    bridge._sendspin_client = None
    return bridge, cast_player, updates, tasks


@requires_py314
@pytest.mark.parametrize(
    ("reply", "refusal", "reason"),
    [("silence", None, "launch_timeout"), ("refuse", "CAST_INIT_TIMEOUT", "launch_failed")],
)
def test_cast_launch_failure_keeps_its_own_reason_when_sendspin_is_withdrawn(reply, refusal, reason) -> None:
    async def scenario():
        bridge, cast_player, updates, tasks = _cast_bridge(reply, refusal)
        await bridge._launch_sendspin_app()
        await asyncio.gather(*tasks)
        return cast_player, updates

    cast_player, updates = asyncio.run(scenario())
    # the device lost its Sendspin output, and the player still says why
    assert cast_player.extra_attributes == {"sendspin_cast_state": "error", "sendspin_cast_failure": reason}
    assert "audio_unsupported" not in str(updates)


@requires_py314
def test_cast_fatal_audio_error_is_the_one_reported_as_unsupported_audio() -> None:
    async def scenario():
        bridge, cast_player, _updates, _tasks = _cast_bridge()
        await bridge._handle_fatal_audio_error()
        return cast_player

    cast_player = asyncio.run(scenario())
    assert cast_player.extra_attributes == {"sendspin_cast_state": "error", "sendspin_cast_failure": "audio_unsupported"}


@requires_py314
def test_cast_receiver_state_goes_away_with_its_bridge() -> None:
    async def scenario(state, reason=None, attached=True):
        bridge, cast_player, updates, _tasks = _cast_bridge()
        cast_player.extra_attributes["other"] = 1
        bridge._publish_cast_receiver_status(state, reason)
        if not attached:
            cast_player.player = None
        updates.clear()
        await bridge.stop()
        # a status the Cast thread had queued before the bridge stopped
        bridge._publish_cast_receiver_status("playing")
        return cast_player.extra_attributes, updates

    # switching the Sendspin output off leaves nothing behind, whatever was shown
    for state, reason in (("playing", None), ("connected", None), ("error", "receiver_error")):
        assert asyncio.run(scenario(state, reason)) == ({"other": 1}, [{"other": 1}])
    # a detached protocol is cleared too, but not updated: that would have it matched to a player
    assert asyncio.run(scenario("playing", attached=False)) == ({"other": 1}, [])


@requires_py314
def test_cast_bridge_delay_is_configurable_before_receiver_connects() -> None:
    source = SENDSPIN_PLAYER.read_text(encoding="utf-8")
    patched = cast_delay.apply(source)
    assert cast_delay.apply(patched) == patched
    assert "cast_bridge_manager.get_bridge_by_client_id(self.protocol_id) is not None" in patched
    assert "if cast_bridge or self.supports_static_delay:" in patched
    # the entry the gate guards is the server's own, with its own range constants
    assert "range=(MIN_SENDSPIN_STATIC_DELAY, MAX_SENDSPIN_STATIC_DELAY)" in patched
    assert "sendspin_cast_delay.py" in (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="Cast delay anchor found 0 times"):
        cast_delay.apply("class SendspinPlayer: pass")

    tree = ast.parse(patched)
    player = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SendspinPlayer")
    method = next(node for node in player.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "get_config_entries")
    # the helper the patch calls must exist on the same class in the pinned release
    assert any(isinstance(node, ast.FunctionDef) and node.name == "_get_cast_bridge_manager" for node in player.body)
    method_source = "\n".join(f"    {line}" for line in ast.unparse(method).splitlines())
    namespace = {
        "ConfigEntry": lambda **kwargs: kwargs,
        "ConfigEntryType": type("ConfigEntryType", (), {"INTEGER": "integer", "LABEL": "label", "STRING": "string"}),
        "CONF_SENDSPIN_STATIC_DELAY": "sendspin_static_delay",
        "MIN_SENDSPIN_STATIC_DELAY": 0,
        "MAX_SENDSPIN_STATIC_DELAY": 5000,
        "_OUTPUT_DELAY_COMMANDS": frozenset({"set_output_delay", "set_static_delay"}),
        "_CROSSFADE_DIFFERENT_SAMPLE_RATES_HIDDEN": {"key": "crossfade_hidden"},
        "BridgePlayerRole": type("BridgePlayerRole", (), {}),
        "PlayerPersistentState": object,
        "cast": lambda _type, value: value,
    }
    class_source = "class Base:\n    async def get_config_entries(self): return []\nclass Player(Base):\n" + method_source
    exec(class_source, namespace)  # noqa: S102
    instance = namespace["Player"]()
    instance.static_delay_default_ms = 330
    instance.protocol_id = "cast-bridge-id"
    instance.playback_quality_codecs = ()
    instance._player_role = None
    instance.supports_static_delay = False
    instance.api = type("Api", (), {"is_connected": True})()
    instance.provider = type("Provider", (), {"is_virtual_player": lambda self, _: False})()

    def delay_entries() -> list[dict]:
        entries = asyncio.run(instance.get_config_entries())
        return [entry for entry in entries if entry["key"] == "sendspin_static_delay"]

    known_bridges = {"cast-bridge-id": object()}
    bridge_manager = type("Manager", (), {"get_bridge_by_client_id": lambda self, client_id: known_bridges.get(client_id)})()
    # an idle Cast bridge: no live role, but the Chromecast provider knows this protocol id
    instance._get_cast_bridge_manager = lambda: bridge_manager
    entries = delay_entries()
    assert len(entries) == 1
    assert entries[0]["default_value"] == 330
    assert entries[0]["range"] == (0, 5000)
    # some other bridge the Cast manager does not know, and no Chromecast provider at all
    instance.protocol_id = "airplay-bridge-id"
    assert delay_entries() == []
    instance._get_cast_bridge_manager = lambda: None
    assert delay_entries() == []
    # a live role that takes a delay still gets the entry without any bridge
    instance.supports_static_delay = True
    assert len(delay_entries()) == 1


def test_the_fixture_matches_the_pinned_server_release() -> None:
    dockerfile = (ROOT / "music_assistant_lm" / "Dockerfile").read_text(encoding="utf-8")
    assert 'ARG SERVER_VERSION="2.11.1"' in dockerfile, (
        "the server moved; refresh the tests/fixtures/*_<version>.py copies from the new "
        "release and re-check the anchors in music_assistant_lm/patches/*.py"
    )


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
}


def test_design_doc_lists_every_build_time_script_with_the_right_counts() -> None:
    """docs/design.md must name every script in patches/ and count them correctly.

    The list there is the one place a reader learns what the image changes in the
    server, and it drifted once already (two scripts missing and a stale count),
    so a script added or removed without a matching doc edit fails here.
    """
    design = (ROOT / "docs" / "design.md").read_text(encoding="utf-8")
    section = design.split("## Build-time edits of the server", 1)[1].split("\n## ", 1)[0]
    anchor_part = section.split("Anchor patches:", 1)[1].split("Plugin providers:", 1)[0]
    plugin_part = section.split("Plugin providers:", 1)[1]
    bullet = re.compile(r"^- `([a-z0-9_]+\.py)`:", re.MULTILINE)
    anchors = set(bullet.findall(anchor_part))
    plugins = set(bullet.findall(plugin_part))
    scripts = {path.name for path in (ROOT / "music_assistant_lm" / "patches").glob("*.py")}
    assert anchors | plugins == scripts, (
        f"missing from docs/design.md: {sorted(scripts - anchors - plugins)}; "
        f"listed but absent: {sorted((anchors | plugins) - scripts)}"
    )
    assert not anchors & plugins
    match = re.search(
        r"Today there are (\w+): (\w+) anchor patches .*?and (\w+) plugin\s+providers",
        section,
        re.DOTALL,
    )
    assert match, "the 'Today there are N: X anchor patches ... and Y plugin providers' sentence is gone"
    total, anchor_count, plugin_count = (_NUMBER_WORDS[word] for word in match.groups())
    assert (total, anchor_count, plugin_count) == (len(scripts), len(anchors), len(plugins))


def test_apply_adds_source_mirroring_and_select_source() -> None:
    patched = patch.apply(UPSTREAM.read_text(encoding="utf-8"))

    tree = ast.parse(patched)
    player = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "HomeAssistantPlayer")
    methods = {node.name for node in player.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
    assert "select_source" in methods
    assert "_set_hass_source_list" in methods

    assert 'elif key == "source_list":' in patched
    assert 'self._extra_attributes["hass_source"]' in patched
    assert 'service="select_source"' in patched
    # from 2.11 the Home Assistant player is a protocol object: its entity id is protocol_id
    assert 'target={"entity_id": self.protocol_id}' in patched
    assert "self.player_id" not in patched
    assert "from music_assistant_models.errors import PlayerCommandFailed" in patched
    # the External passive source the provider adds for next/previous stays
    assert 'if x.id == "External"]' in patched


def test_apply_is_idempotent() -> None:
    once = patch.apply(UPSTREAM.read_text(encoding="utf-8"))
    assert patch.apply(once) == once


def test_apply_refuses_a_provider_that_moved() -> None:
    with pytest.raises(SystemExit, match="anchor found 0 times"):
        patch.apply("class HomeAssistantPlayer:\n    pass\n")


@requires_py314
def test_steer_marks_queue_items_and_prefers_their_provider() -> None:
    loader = steer.apply(QUEUE_LOADER.read_text(encoding="utf-8"), steer.EDITS[steer.QUEUE_LOADER])
    audio = steer.apply(STREAMS_AUDIO.read_text(encoding="utf-8"), steer.EDITS[steer.STREAMS_AUDIO])

    for text in (loader, audio):
        ast.parse(text)
    loader_tree = ast.parse(loader)
    names = {node.name for node in ast.walk(loader_tree) if isinstance(node, ast.FunctionDef)}
    assert "_play_source_steer" in names
    assert "_play_source_provider" in names
    # the request's uri is read before it resolves to the library item
    assert loader.index("steer_uri, strict_provider = self._play_source_steer(item)") < loader.index(
        "media_item = await self._resolve_play_media_entry(requested, playback_user)"
    )
    # and a str request reaches the resolver without its local-only prefix
    assert "                    if isinstance(requested, str):\n                        requested = steer_uri\n" in loader
    # every item of the request is marked: the map is keyed by the resolved entries the queue is built from
    assert "steered.update((id(x), steer_value) for x in resolved_items)" in loader
    assert "if steer := steered.get(id(resolved)):" in loader
    assert 'queue_item.extra_attributes["preferred_provider"] = steer_provider' in loader
    assert 'queue_item.extra_attributes["strict_provider"] = steer_provider' in loader
    # the streams side pins the item's copy on that provider before the candidates are ranked
    assert "pinned = steer_copies[0] if steer_copies else pinned" in audio
    assert audio.index("pinned = steer_copies[0] if steer_copies else pinned") < audio.index(
        "def streamdetail_candidates("
    )
    # the pin is what ranks first in the pinned server; "preferred" is only a set of accounts
    assert "pinned=pinned," in audio
    # strict applies to initial candidates, cached details, capacity retry candidates,
    # and disables on-demand cross-provider matching.
    assert "# strict plays may never reuse details from another provider" in audio
    assert "and not strict_stream_provider.is_streaming_provider" in audio
    assert "if not provider.is_streaming_provider" in audio
    assert "not strict_provider  # trooperthorn: play_source_steer" in audio
    assert "Local-only provider {strict_provider!r} cannot serve" in audio
    assert "or not cached_provider.available" in audio


def test_steer_pins_the_copy_on_the_named_provider() -> None:
    """The steer must rank first under the pinned server's own ordering, whatever the user's accounts."""
    import textwrap
    from dataclasses import dataclass, replace

    # the block the patch adds after the policy is read, run as written
    block = next(
        replacement for anchor, replacement in steer.EDITS[steer.STREAMS_AUDIO]
        if "steer_copies = sorted(" in replacement
    )
    block = textwrap.dedent(block.split("\n", 1)[1])

    class StreamSourceMode(enum.Enum):
        BEST_QUALITY = "best_quality"
        BEST_QUALITY_PER_TRACK = "best_quality_per_track"
        PREFER_LOCAL = "prefer_local"

    @dataclass(frozen=True)
    class Policy:
        mode: StreamSourceMode = StreamSourceMode.BEST_QUALITY
        upgrade_below: int | None = None

    def mapping(instance: str, item_id: str, available: bool = True):
        return SimpleNamespace(
            provider_instance=instance, provider_domain=instance.split("--")[0], item_id=item_id,
            available=available, audio_format=None, quality=0,
        )

    disk = mapping("filesystem_local--one", "Music/b.flac")
    disk_other = mapping("filesystem_local--one", "Music/a.flac")
    gone = mapping("filesystem_local--one", "Music/0.flac", available=False)
    spotify = mapping("spotify--one", "abc")

    def run(extra: dict, strict: str | None, policy: Policy, native_pin=None):
        scope = {
            "strict_provider": strict,
            "queue_item": SimpleNamespace(extra_attributes=extra),
            "media_item": SimpleNamespace(provider_mappings=[spotify, disk, disk_other, gone]),
            "pinned": native_pin,
            "policy": policy,
            "replace": replace,
            "StreamSourceMode": StreamSourceMode,
        }
        exec(block, scope)  # noqa: S102 - the patch's own replacement text
        return scope["pinned"], scope["policy"]

    per_track = Policy(StreamSourceMode.BEST_QUALITY_PER_TRACK, upgrade_below=3)
    # no steer: the server's own pin and policy are left alone
    assert run({}, None, per_track, ("spotify--one", "abc")) == (("spotify--one", "abc"), per_track)
    # a steer pins an available copy on that provider, the same one at every selection,
    # and holds it against per-track ranking and quality upgrades
    pinned, policy = run({"preferred_provider": "filesystem_local--one"}, None, per_track, ("spotify--one", "abc"))
    assert pinned == ("filesystem_local--one", "Music/a.flac")
    assert policy == Policy(StreamSourceMode.BEST_QUALITY, None)
    # a steer the item has no copy for changes nothing: the others serve it
    assert run({"preferred_provider": "tidal--one"}, None, per_track) == (None, per_track)
    # a strict steer may name the domain, and never leaves an upgrade search on
    pinned, policy = run({"strict_provider": "filesystem_local"}, "filesystem_local", per_track)
    assert pinned == ("filesystem_local--one", "Music/a.flac")
    assert run({}, "tidal", per_track)[1].upgrade_below is None

    # the pinned server's ranking key: the pin outranks local preference, the user's accounts and quality
    tree = ast.parse((ROOT / "tests" / "fixtures" / "stream_sources_2_11_1.py").read_text(encoding="utf-8"))
    sort_key = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_sort_key")
    for argument in sort_key.args.args:
        argument.annotation = None
    sort_key.returns = None
    scope = {"StreamSourceMode": StreamSourceMode, "quality_tier": lambda audio_format: 0}
    exec(ast.unparse(sort_key), scope)  # noqa: S102 - one pure function of the pinned server
    key = scope["_sort_key"]
    policy = Policy(StreamSourceMode.PREFER_LOCAL)
    owned = ["spotify--one"]
    spotify.quality = 10
    pin = ("filesystem_local--one", "Music/a.flac")
    ranked = sorted(
        [("spotify--one", spotify, True), ("filesystem_local--one", disk, False), ("filesystem_local--one", disk_other, False)],
        key=lambda c: key(c[0], c[1], c[2], pin, owned, policy),
    )
    assert ranked[0][1] is disk_other
    # without the pin the user's own streaming account wins once local is not preferred: the case the steer exists for
    unpinned = sorted(
        [("spotify--one", spotify, True), ("filesystem_local--one", disk_other, False)],
        key=lambda c: key(c[0], c[1], c[2], None, owned, Policy()),
    )
    assert unpinned[0][1] is spotify


@requires_py314
def test_strict_steer_discards_cross_provider_buffer_before_acquisition() -> None:
    audio = steer.apply(STREAMS_AUDIO.read_text(encoding="utf-8"), steer.EDITS[steer.STREAMS_AUDIO])
    tree = ast.parse(audio)
    method = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_get_audio_buffer"
    )
    source = "from __future__ import annotations\nclass Controller:\n" + "\n".join(
        f"    {line}" if line else "" for line in ast.unparse(method).splitlines()
    )

    class AudioError(Exception):
        pass

    class MediaNotFoundError(Exception):
        pass

    class ProviderStreamLimitError(AudioError):
        provider_instance = "filesystem_local--one"

    class Track:
        pass

    class AudioBuffer:
        calls: list[str] = []
        fail_once = False

        @staticmethod
        async def get_buffer(**kwargs):
            AudioBuffer.calls.append(kwargs["streamdetails"].provider)
            if AudioBuffer.fail_once:
                AudioBuffer.fail_once = False
                raise ProviderStreamLimitError()
            return object()

    async def playback_sources(mass, queue_item):
        return SimpleNamespace(allowed=None, preferred=[], usable=None)

    namespace = {
        "asyncio": asyncio,
        "AudioError": AudioError,
        "AudioBuffer": AudioBuffer,
        "MediaNotFoundError": MediaNotFoundError,
        "ProviderStreamLimitError": ProviderStreamLimitError,
        "Track": Track,
        "partial": __import__("functools").partial,
        "playback_sources": playback_sources,
        "ResourceTemporarilyUnavailable": type("ResourceTemporarilyUnavailable", (Exception,), {}),
        "RetriesExhausted": type("RetriesExhausted", (Exception,), {}),
        "AudioNotWanted": type("AudioNotWanted", (Exception,), {}),
        "ProviderPlayingElsewhereError": type("ProviderPlayingElsewhereError", (ProviderStreamLimitError,), {}),
        "MusicProvider": type("MusicProvider", (), {}),
        "STREAM_SLOT_MATCH_TIMEOUT": 1,
    }
    exec(source, namespace)  # noqa: S102
    ctl = namespace["Controller"]()
    local = SimpleNamespace(
        instance_id="filesystem_local--one", domain="filesystem_local",
        available=True, is_streaming_provider=False,
    )
    spotify = SimpleNamespace(
        instance_id="spotify--one", domain="spotify",
        available=True, is_streaming_provider=True,
    )
    providers = {local.instance_id: local, spotify.instance_id: spotify}
    ctl.mass = SimpleNamespace(
        get_provider=lambda key, return_unavailable=False: providers.get(key),
        player_queues=SimpleNamespace(
            queue_data_or_none=lambda queue_id: None,
            track_fully_buffered=lambda queue_id, queue_item_id: None,
            release_unneeded_audio=lambda queue_id: None,
            has_stream_slot_to_take_over=lambda provider, queue_id: False,
            refuse_held_stream_slot=lambda provider, queue_id: None,
            register_audio_buffer=lambda *args: None,
            wants_audio=lambda *args: True,
        ),
    )
    ctl._source_selection = SimpleNamespace(
        get_stream_providers=lambda mapping, usable: (local,),
        has_alternative_match_providers=lambda item, allowed: False,
    )

    async def nothing(*args, **kwargs):
        return None

    ctl._release_unneeded_sources = nothing
    ctl._refuse_source_playing_elsewhere = nothing
    ctl._may_release_audio = lambda *args: True
    ctl._stream_slot_undecided = lambda *args: False

    def details(provider):
        return SimpleNamespace(
            provider=provider, seek_position=0, fade_in=False,
            prefer_album_loudness=False, queue_session_id=None, buffer=None,
        )

    async def get_stream_details(*args, **kwargs):
        return details(local.instance_id)

    ctl.get_stream_details = get_stream_details
    item = SimpleNamespace(
        extra_attributes={"strict_provider": local.instance_id},
        streamdetails=details(spotify.instance_id),
        media_item=SimpleNamespace(provider_mappings=[
            SimpleNamespace(available=True)
        ]),
        queue_id="queue", queue_item_id="queue-item", name="Song",
    )
    asyncio.run(ctl._get_audio_buffer(item, 0, "test", 0, True, False, None, None))
    assert AudioBuffer.calls == [local.instance_id]
    assert item.streamdetails.provider == local.instance_id

    # A saturated local source may be retried, but cannot trigger a Spotify match.
    AudioBuffer.calls.clear()
    AudioBuffer.fail_once = True
    asyncio.run(ctl._get_audio_buffer(item, 0, "capacity retry", 1, True, False, None, None))
    assert AudioBuffer.calls == [local.instance_id, local.instance_id]


@requires_py314
def test_strict_steer_contract_rejects_bad_targets_and_consumes_m3u_marker() -> None:
    loader = steer.apply(QUEUE_LOADER.read_text(encoding="utf-8"), steer.EDITS[steer.QUEUE_LOADER])
    tree = ast.parse(loader)
    methods = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in {"_play_source_steer", "_play_source_provider"}
    }
    source = "from __future__ import annotations\nclass Ctl:\n" + "\n".join(
        "\n".join(f"    {line}" if line else "" for line in ast.unparse(methods[name]).splitlines())
        for name in ("_play_source_steer", "_play_source_provider")
    )

    class InvalidDataError(Exception):
        pass

    namespace = {"InvalidDataError": InvalidDataError}
    exec(source, namespace)  # noqa: S102
    ctl = namespace["Ctl"]()

    class Provider:
        def __init__(self, instance_id, domain, *, available=True, streaming=False):
            self.instance_id = instance_id
            self.domain = domain
            self.available = available
            self.is_streaming_provider = streaming

    local = Provider("filesystem_local--abc", "filesystem_local")
    spotify = Provider("spotify--abc", "spotify", streaming=True)
    unavailable = Provider("filesystem_local--gone", "filesystem_local", available=False)
    providers = {item.instance_id: item for item in (local, spotify, unavailable)}
    providers["filesystem_local"] = local
    ctl.mass = type("Mass", (), {"get_provider": lambda self, key, return_unavailable=False: providers.get(key)})()

    uri = "filesystem_local--abc://track/Music/example.flac"
    assert ctl._play_source_steer(f"local-only:{uri}") == (uri, "filesystem_local--abc")
    assert ctl._play_source_provider(uri, "filesystem_local--abc") == "filesystem_local--abc"
    assert ctl._play_source_provider(uri, "filesystem_local") == "filesystem_local"
    # Ordinary source steering still accepts streaming providers and remains a preference.
    assert ctl._play_source_provider("spotify--abc://track/1", None) == "spotify--abc"
    with pytest.raises(InvalidDataError, match="expected local-only:<provider-uri>"):
        ctl._play_source_steer("local-only:garbage")
    with pytest.raises(InvalidDataError, match="unavailable or is a streaming provider"):
        ctl._play_source_provider("spotify--abc://track/1", "spotify--abc")
    with pytest.raises(InvalidDataError, match="unavailable or is a streaming provider"):
        ctl._play_source_provider(uri, "filesystem_local--gone")

    class Mapping:
        def __init__(self, domain, item_id, instance=""):
            self.provider_domain = domain
            self.provider_instance = instance
            self.item_id = item_id

    marker = Mapping("local_only", "filesystem_local--abc")
    real = Mapping("filesystem_local", "Music/example.flac", "filesystem_local--abc")
    item = type("Item", (), {"uri": uri, "provider_mappings": {marker, real}})()
    assert ctl._play_source_steer(item) == (uri, "filesystem_local--abc")
    assert item.provider_mappings == {real}


def _extracted(source: str, name: str, namespace: dict, *, cls: str | None = None):
    """Return one function of a patched module, executed on its own."""
    scope = ast.parse(source).body
    if cls is not None:
        scope = next(node for node in scope if isinstance(node, ast.ClassDef) and node.name == cls).body
    node = next(n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    exec("from __future__ import annotations\n" + ast.unparse(node), namespace)  # noqa: S102
    return namespace[name]


def test_steer_local_only_playlist_entries_are_strict_however_they_are_queued() -> None:
    """The marker is on the tracks of a playlist; the play request itself only names the playlist."""
    from types import SimpleNamespace

    class QueueItem(SimpleNamespace):
        @classmethod
        def from_media_item(cls, queue_id, media_item):
            return cls(queue_id=queue_id, media_item=media_item, extra_attributes={})

    helpers = steer.apply(QUEUE_HELPERS.read_text(encoding="utf-8"), steer.EDITS[steer.QUEUE_HELPERS])
    build = _extracted(helpers, "build_queue_item", {"QueueItem": QueueItem, "Track": (), "MediaItemMetadata": object})

    def attributes(*mappings):
        item = SimpleNamespace(provider_mappings=[SimpleNamespace(provider_domain=d, item_id=i) for d, i in mappings])
        return build("queue", item, userid=None).extra_attributes

    local = ("filesystem_local", "Music/example.flac")
    strict = {"preferred_provider": "filesystem_local--abc", "strict_provider": "filesystem_local--abc"}
    assert attributes(local, ("local_only", "filesystem_local--abc")) == strict
    assert attributes(local, ("spotify", "1")) == {}
    assert build("queue", SimpleNamespace(), userid=None).extra_attributes == {}
    # a marker that names no single source must refuse the play, not widen it
    refused = {"preferred_provider": "local_only", "strict_provider": "local_only"}
    assert attributes(local, ("local_only", "")) == refused
    assert attributes(local, ("local_only", "a"), ("local_only", "b")) == refused


@requires_py314
def test_steer_local_only_entry_is_not_swapped_for_its_library_item() -> None:
    """With its source away an entry was looked up in the library, whose item has the Spotify copy."""
    import asyncio
    from types import SimpleNamespace

    source = steer.apply(BUILTIN_PROVIDER.read_text(encoding="utf-8"), steer.EDITS[steer.BUILTIN])
    listed = SimpleNamespace(provider_mappings=[SimpleNamespace(available=False)])
    library_item = object()

    async def get_library_item_by_prov_id(item_id, provider):
        return library_item

    controller = SimpleNamespace(get_library_item_by_prov_id=get_library_item_by_prov_id)
    resolve = _extracted(
        source,
        "_resolve_playlist_item",
        {
            "construct_media_item_from_playlist_item": lambda item, mass: listed,
            "MediaType": type("MediaType", (str,), {"SOUND_EFFECT": "sound_effect"}),
            "InvalidDataError": ValueError,
        },
        cls="BuiltinProvider",
    )
    provider = SimpleNamespace(mass=SimpleNamespace(music=SimpleNamespace(get_controller=lambda media_type: controller)))

    def entry(*domains):
        providers = [SimpleNamespace(domain=d, item_id="x", instance_id="") for d in domains]
        return SimpleNamespace(metadata={}, providers=providers)

    assert asyncio.run(resolve(provider, entry("filesystem_local"))) is library_item
    assert asyncio.run(resolve(provider, entry("local_only", "filesystem_local"))) is listed
    # nor does the repair at startup drop the marker
    assert '*(p for p in item.providers if p.domain == "local_only"),' in source
    assert "item.providers = enriched.providers\n" not in source


def test_steer_is_idempotent_and_refuses_a_moved_module() -> None:
    once = steer.apply(QUEUE_LOADER.read_text(encoding="utf-8"), steer.EDITS[steer.QUEUE_LOADER])
    assert steer.apply(once, steer.EDITS[steer.QUEUE_LOADER]) == once
    with pytest.raises(SystemExit, match="anchor found 0 times"):
        steer.apply("class PlayerQueuesController:\n    pass\n", steer.EDITS[steer.QUEUE_LOADER])


@requires_py314
def test_steer_main_patches_every_file_once(tmp_path: Path) -> None:
    paths = []
    for fixture in (QUEUE_LOADER, STREAMS_AUDIO, QUEUE_HELPERS, BUILTIN_PROVIDER):
        paths.append(tmp_path / fixture.name)
        paths[-1].write_bytes(fixture.read_bytes())
    argv = ["x", *map(str, paths)]
    assert steer.main(argv) == 0
    first = [path.read_bytes() for path in paths]
    assert all(steer.MARKER.encode() in text and b"\r\n" not in text for text in first)
    assert steer.main(argv) == 0
    assert [path.read_bytes() for path in paths] == first
    with pytest.raises(SystemExit, match="expected 4 paths"):
        steer.main(argv[:2])


@requires_py314
def test_opus_bitrate_reaches_the_encoder_and_the_config() -> None:
    codecs = opus.apply(AIOSENDSPIN_CODECS.read_text(encoding="utf-8"), opus.EDITS[opus.CODECS])
    role = opus.apply(AIOSENDSPIN_PLAYER_V1.read_text(encoding="utf-8"), opus.EDITS[opus.PLAYER_ROLE])
    provider = opus.apply(SENDSPIN_PLAYER.read_text(encoding="utf-8"), opus.EDITS[opus.PROVIDER])
    for text in (codecs, role, provider):
        ast.parse(text)

    # the encoder reads the option once it opens its context
    assert "self._encoder.bit_rate = int(bit_rate)" in codecs
    assert codecs.index('self._encoder.format = "s16"') < codecs.index("self._encoder.bit_rate = int(bit_rate)")
    # the role hands the option to the pool and to the stream requirements
    role_tree = ast.parse(role)
    names = {node.name for node in ast.walk(role_tree) if isinstance(node, ast.FunctionDef)}
    assert {"set_opus_bit_rate", "_opus_options"} <= names
    assert "options=self._opus_options()," in role
    assert "transform_options=(" in role
    # the provider exposes and applies the setting on every config update
    assert "key=CONF_SENDSPIN_OPUS_BITRATE" in provider
    assert provider.index("entries.append(quality_entry)") < provider.index("key=CONF_SENDSPIN_OPUS_BITRATE")
    compile(provider, "player.py", "exec")
    assert provider.index("self._apply_opus_bitrate()") < provider.index("await self._apply_preferred_format()")


def test_opus_bitrate_is_idempotent_and_refuses_a_moved_module() -> None:
    once = opus.apply(AIOSENDSPIN_CODECS.read_text(encoding="utf-8"), opus.EDITS[opus.CODECS])
    assert opus.apply(once, opus.EDITS[opus.CODECS]) == once
    with pytest.raises(SystemExit, match="anchor found 0 times"):
        opus.apply("class OpusEncoder:\n    pass\n", opus.EDITS[opus.CODECS])


@requires_py314
def test_opus_bitrate_main_patches_all_three_once(tmp_path: Path) -> None:
    targets = []
    for fixture in (AIOSENDSPIN_CODECS, AIOSENDSPIN_PLAYER_V1, SENDSPIN_PLAYER):
        target = tmp_path / fixture.name
        target.write_bytes(fixture.read_bytes())
        targets.append(target)
    assert opus.main(["x", *map(str, targets)]) == 0
    first = [target.read_bytes() for target in targets]
    assert all(opus.MARKER.encode() in text and b"\r\n" not in text for text in first)
    assert opus.main(["x", *map(str, targets)]) == 0
    assert [target.read_bytes() for target in targets] == first


def test_folder_browser_manifest_and_module_are_valid() -> None:
    import json

    manifest = json.loads(folders.MANIFEST_JSON)
    assert manifest["type"] == "plugin"
    assert manifest["domain"] == "folder_browser"
    assert manifest["codeowners"] == ["@trooperthorn"]
    # this backs the Filesystem provider's folder-picker setup flow; a user
    # disabling it would silently break that flow, so it must not be
    # disableable
    assert manifest["builtin"] is True
    assert manifest["allow_disable"] is False
    compile(folders.INIT_PY, "folder_browser/__init__.py", "exec")

    tree = ast.parse(folders.INIT_PY)
    provider = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "FolderBrowserProvider")
    methods = {node.name for node in provider.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
    assert "browse_path" in methods
    assert "loaded_in_mass" in methods
    assert "unload" in methods

    # the command name and scope are a contract with the fork frontend's
    # folder picker; carried over unchanged from the retired browse_path.py
    # anchor patch
    assert '"config/providers/browse_path"' in folders.INIT_PY
    assert "required_scope=Scope.CONFIG_PROVIDERS_WRITE" in folders.INIT_PY

    strings = json.loads(folders.STRINGS_JSON)
    assert strings["manifest"]["description"] == manifest["description"]


def test_folder_browser_offers_only_folders_a_local_files_source_accepts() -> None:
    """The 2.11 setup flow refuses /share and bare /music, so neither may be offered."""
    import posixpath

    def location(path, name, usage="media"):
        return SimpleNamespace(path=path, name=name, usage=usage)

    class Storage:
        """The storage controller calls the plugin makes, with the drive of this app mounted."""

        locations: list = []

        async def refresh(self):
            self.locations = [
                location("/media", "Media folder"), location("/music/USB", "USB"),
                location("/data", "Data", "data"),
            ]

        def get_locations(self):
            return self.locations

        async def is_available(self, path):
            return path != "/media"

        def can_hold_music_source(self, path, manages_all_sources):
            assert manages_all_sources is True  # the command requires the scope that says so
            return any(f"{path}/".startswith(f"{loc.path}/") for loc in self.locations if loc.usage == "media")

        async def list_folders(self, path):
            if not self.can_hold_music_source(path, True):
                raise ValueError(f"Not inside a storage location: {path}")
            return ["Albums", "Singles"]

    body = folders.INIT_PY.split("class FolderBrowserProvider(PluginProvider):\n", 1)[1]
    namespace = {
        "asyncio": asyncio, "os": SimpleNamespace(path=posixpath), "StorageUsage": SimpleNamespace(MEDIA="media"),
    }
    exec("from __future__ import annotations\nclass Ctl:\n" + body, namespace)  # noqa: S102
    ctl = namespace["Ctl"]()
    ctl.mass = SimpleNamespace(storage=Storage())

    roots = [
        {"path": "/media", "label": "Media folder", "present": False},
        {"path": "/music/USB", "label": "USB", "present": True},
    ]
    assert asyncio.run(ctl.browse_path()) == {"roots": roots, "path": None, "parent": None, "folders": []}
    assert asyncio.run(ctl.browse_path("/music/USB/")) == {
        "roots": roots, "path": "/music/USB", "parent": None,
        "folders": [
            {"name": "Albums", "path": "/music/USB/Albums"}, {"name": "Singles", "path": "/music/USB/Singles"},
        ],
    }
    assert asyncio.run(ctl.browse_path("/music/USB/Albums"))["parent"] == "/music/USB"
    for refused in ("/share", "/music", "/data", "/music/USB/../../etc"):
        with pytest.raises(ValueError, match="Not inside"):
            asyncio.run(ctl.browse_path(refused))


def test_folder_browser_main_writes_once_and_is_idempotent(tmp_path: Path) -> None:
    providers_dir = tmp_path / "providers"
    providers_dir.mkdir()
    assert folders.main(["folder_browser.py", str(providers_dir)]) == 0
    provider_dir = providers_dir / "folder_browser"
    manifest_once = (provider_dir / "manifest.json").read_bytes()
    strings_once = (provider_dir / "strings.json").read_bytes()
    init_once = (provider_dir / "__init__.py").read_bytes()
    assert b"\r\n" not in manifest_once
    assert b"\r\n" not in strings_once
    assert b"\r\n" not in init_once
    assert folders.main(["folder_browser.py", str(providers_dir)]) == 0
    assert (provider_dir / "manifest.json").read_bytes() == manifest_once
    assert (provider_dir / "strings.json").read_bytes() == strings_once
    assert (provider_dir / "__init__.py").read_bytes() == init_once


def test_main_writes_once_and_keeps_line_endings(tmp_path: Path) -> None:
    target = tmp_path / "player.py"
    target.write_bytes(UPSTREAM.read_bytes())
    assert patch.main(["x", str(target)]) == 0
    first = target.read_bytes()
    assert b"\r\n" not in first
    assert patch.MARKER.encode() in first
    assert patch.main(["x", str(target)]) == 0
    assert target.read_bytes() == first


# library_trash: the methods are exercised for real by lifting the plugin's
# class body onto a stub with the two things the code touches (mass, logger)


def _library_trash_provider(base: Path):
    """A LibraryTrashProvider stand-in carrying only the trash methods from the plugin."""
    import asyncio
    import logging
    import os
    import shutil
    from collections.abc import Callable

    body = trash.INIT_PY.split("class LibraryTrashProvider(PluginProvider):\n", 1)[1]

    class InvalidDataError(Exception):
        pass

    class MediaNotFoundError(Exception):
        pass

    def is_safe_path(path: str, base_path: str | None = None) -> bool:
        norm_path = os.path.normpath(path)
        if norm_path.startswith("..") or "/../" in norm_path or "\\..\\" in norm_path:
            return False
        if base_path is None:
            return True
        norm_base = os.path.normpath(base_path)
        if not Path(norm_path).is_absolute():
            norm_path = os.path.normpath(os.path.join(norm_base, norm_path))
        try:
            return os.path.commonpath((norm_base, norm_path)) == norm_base
        except ValueError:
            return False

    class Provider:
        def __init__(self, base_path: str | None) -> None:
            if base_path is not None:
                self.base_path = base_path

    class Mass:
        def __init__(self) -> None:
            self.providers = {"fs": Provider(str(base)), "spotify": Provider(None)}

        def get_provider(self, instance: str):
            return self.providers.get(instance)

    namespace = {
        "asyncio": asyncio,
        "os": os,
        "shutil": shutil,
        "Any": object,
        "Callable": Callable,
        "TRASH_DIR": ".music-assistant-trash",
        "InvalidDataError": InvalidDataError,
        "MediaNotFoundError": MediaNotFoundError,
        "is_safe_path": is_safe_path,
    }
    exec("class Ctl:\n" + body, namespace)  # noqa: S102
    ctl = namespace["Ctl"]()
    ctl.mass = Mass()
    ctl.logger = logging.getLogger("test")
    ctl.errors = (InvalidDataError, MediaNotFoundError)
    return ctl


def test_library_trash_manifest_and_module_are_valid() -> None:
    import json

    manifest = json.loads(trash.MANIFEST_JSON)
    assert manifest["type"] == "plugin"
    assert manifest["domain"] == "library_trash"
    assert manifest["codeowners"] == ["@trooperthorn"]
    # this backs the Duplicates page's trash actions; a user disabling it
    # would silently break that flow, so it must not be disableable
    assert manifest["builtin"] is True
    assert manifest["allow_disable"] is False
    compile(trash.INIT_PY, "library_trash/__init__.py", "exec")

    tree = ast.parse(trash.INIT_PY)
    provider = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "LibraryTrashProvider")
    methods = {node.name for node in provider.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
    assert {"trash_move", "trash_list", "trash_restore", "trash_empty", "loaded_in_mass", "unload"} <= methods

    # the command names and scope are a contract with the fork frontend's
    # Duplicates page; carried over unchanged from the retired music_trash.py
    # anchor patch
    for name in ("move", "list", "restore", "empty"):
        assert f'"music/trash/{name}"' in trash.INIT_PY
    assert trash.INIT_PY.count("required_scope=Scope.LIBRARY_MANAGE") == 4
    assert "from music_assistant.helpers.security import is_safe_path" in trash.INIT_PY

    strings = json.loads(trash.STRINGS_JSON)
    assert strings["manifest"]["description"] == manifest["description"]


def test_library_trash_main_writes_once_and_is_idempotent(tmp_path: Path) -> None:
    providers_dir = tmp_path / "providers"
    providers_dir.mkdir()
    assert trash.main(["library_trash.py", str(providers_dir)]) == 0
    provider_dir = providers_dir / "library_trash"
    manifest_once = (provider_dir / "manifest.json").read_bytes()
    strings_once = (provider_dir / "strings.json").read_bytes()
    init_once = (provider_dir / "__init__.py").read_bytes()
    assert b"\r\n" not in manifest_once
    assert b"\r\n" not in strings_once
    assert b"\r\n" not in init_once
    assert trash.main(["library_trash.py", str(providers_dir)]) == 0
    assert (provider_dir / "manifest.json").read_bytes() == manifest_once
    assert (provider_dir / "strings.json").read_bytes() == strings_once
    assert (provider_dir / "__init__.py").read_bytes() == init_once


def test_library_trash_moves_lists_restores_and_empties(tmp_path: Path) -> None:
    import asyncio

    base = tmp_path / "music"
    (base / "Artist" / "Album").mkdir(parents=True)
    song = base / "Artist" / "Album" / "01.mp3"
    song.write_bytes(b"mp3")
    sheet = base / "Artist" / "Album" / "Album.cue"
    sheet.write_bytes(b"cue")
    ctl = _library_trash_provider(base)
    run = asyncio.run

    # relative and absolute paths both land in the dot folder, path kept
    assert run(ctl.trash_move("fs", "Artist/Album/01.mp3")) == {
        "path": os.path.join("Artist", "Album", "01.mp3"),
        "trashed_path": os.path.join("Artist", "Album", "01.mp3"),
    }
    assert run(ctl.trash_move("fs", str(sheet)))["trashed_path"].endswith("Album.cue")
    trash = base / ".music-assistant-trash"
    assert not song.exists() and (trash / "Artist" / "Album" / "01.mp3").read_bytes() == b"mp3"

    # a second file with the same path is kept beside the first, never over it
    song.write_bytes(b"again")
    assert run(ctl.trash_move("fs", "Artist/Album/01.mp3"))["trashed_path"].endswith("01 (1).mp3")

    listed = run(ctl.trash_list("fs"))
    assert [item["path"] for item in listed] == sorted(
        [
            os.path.join("Artist", "Album", "01 (1).mp3"),
            os.path.join("Artist", "Album", "01.mp3"),
            os.path.join("Artist", "Album", "Album.cue"),
        ],
        key=str.casefold,
    )
    assert all(item["size"] > 0 and item["trashed_at"] > 0 for item in listed)

    # restore puts one back; a second restore to the same place is refused
    assert run(ctl.trash_restore("fs", "Artist/Album/01.mp3"))["path"] == os.path.join("Artist", "Album", "01.mp3")
    assert song.read_bytes() == b"mp3"
    sheet.write_bytes(b"new cue")
    with pytest.raises(ctl.errors, match="exists"):
        run(ctl.trash_restore("fs", "Artist/Album/Album.cue"))
    assert sheet.read_bytes() == b"new cue"

    # what is refused: other providers, paths outside the folder, the folder
    # itself, a file already in the trash, a missing file
    for provider, path in (("spotify", "x"), ("nope", "x")):
        with pytest.raises(ctl.errors, match="not a Filesystem provider"):
            run(ctl.trash_move(provider, path))
    for bad in ("../outside.mp3", str(tmp_path / "outside.mp3"), ".", ""):
        with pytest.raises(ctl.errors, match="outside"):
            run(ctl.trash_move("fs", bad))
    with pytest.raises(ctl.errors, match="already in the trash"):
        run(ctl.trash_move("fs", ".music-assistant-trash/Artist/Album/Album.cue"))
    with pytest.raises(ctl.errors, match="not a file"):
        run(ctl.trash_move("fs", "Artist/Album"))
    with pytest.raises(ctl.errors, match="outside"):
        run(ctl.trash_restore("fs", "../Artist/Album/01.mp3"))

    # empty deletes the folder and reports the count; an empty trash lists nothing
    assert run(ctl.trash_empty("fs")) == {"deleted": 2}
    assert not trash.exists()
    assert run(ctl.trash_list("fs")) == []
    assert run(ctl.trash_empty("fs")) == {"deleted": 0}
    assert song.read_bytes() == b"mp3"


def test_playlist_bridge_manifest_and_module_are_valid() -> None:
    import json

    manifest = json.loads(bridge.MANIFEST_JSON)
    assert manifest["type"] == "plugin"
    assert manifest["domain"] == "playlist_bridge"
    assert manifest["codeowners"] == ["@trooperthorn"]
    compile(bridge.INIT_PY, "playlist_bridge/__init__.py", "exec")
    assert '"playlist_bridge/archive_playlists"' in bridge.INIT_PY
    # the old command name stays registered for fork frontends that still call it
    assert '"playlist_bridge/migrate_playlist"' in bridge.INIT_PY
    assert bridge.INIT_PY.count("required_scope=Scope.LIBRARY_WRITE") == 2
    # a long bulk archive job must never jump ahead of interactive tasks
    assert "priority=True" not in bridge.INIT_PY.split("async def archive_playlists")[1].split("async def _archive_playlists")[0]
    # server 2.11 dropped or reshaped everything the fork's own migration called
    # (is_safe_name, the builtin import_playlist return value, the matching
    # call's signature and playlists.tracks); none of it may come back
    for gone in ("is_safe_name", "match_imported_playlist_tracks", "builtin.import_playlist", "playlists.tracks("):
        assert gone not in bridge.INIT_PY, gone
    # translation_owner must come from the base Provider property
    # (f"provider.{domain}"), not the bare domain, or the background task's
    # translation key never resolves
    assert "translation_owner=self.translation_owner" in bridge.INIT_PY

    strings = json.loads(bridge.STRINGS_JSON)
    assert strings["manifest"]["description"] == manifest["description"]
    assert strings["background_task"] == {"playlist_bridge_archive": "Archive playlists ({0})"}


# playlist_bridge behavior: the real server package is not installed in this
# test environment, so exec the plugin's class body onto stand-ins for the
# handful of server names it actually touches at runtime, same technique as
# _library_trash_provider above. Annotations are postponed (the plugin
# itself carries `from __future__ import annotations`) so server-only types
# used only as type hints (BackgroundTask) never
# need real stand-ins; only names used in executable statements do.


class _StubMusicAssistantError(Exception):
    pass


class _StubInsufficientPermissionsError(_StubMusicAssistantError):
    pass


# stands in for the server's current_user context variable
_ACTING_USER: ContextVar = ContextVar("acting_user", default=None)


class _User:
    def __init__(self, user_id: str, scopes: tuple[str, ...] = ("LIBRARY_WRITE",)) -> None:
        self.user_id = user_id
        self.scopes = scopes


class _StubPlaylistMatchPolicy(enum.StrEnum):
    """The values of music_assistant_models.enums.PlaylistMatchPolicy at 1.1.264."""

    EXACT = "exact"
    SAME_RECORDING = "same_recording"
    BEST_EFFORT = "best_effort"


def _playlist_bridge_provider():
    """A PlaylistBridgeProvider stand-in carrying only the plugin's own methods."""
    import logging

    body = bridge.INIT_PY.split("class PlaylistBridgeProvider(PluginProvider):\n", 1)[1]

    calls: dict[str, list] = {"progress": [], "failures": [], "report": []}

    def update_current_task_progress_from_index(current, total, text=None):
        calls["progress"].append((current, total, text))

    def report_current_task_failure(message):
        calls["failures"].append(message)

    def set_current_task_report(markdown):
        calls["report"].append(markdown)

    namespace = {
        "MusicAssistantError": _StubMusicAssistantError,
        "InvalidDataError": _StubMusicAssistantError,
        "InsufficientPermissions": _StubInsufficientPermissionsError,
        "PlaylistMatchPolicy": _StubPlaylistMatchPolicy,
        "Scope": enum.Enum("Scope", "LIBRARY_WRITE"),
        "get_current_user": _ACTING_USER.get,
        "set_current_user": _ACTING_USER.set,
        "has_scope": lambda user, scope: scope.name in user.scopes,
        "update_current_task_progress_from_index": update_current_task_progress_from_index,
        "report_current_task_failure": report_current_task_failure,
        "set_current_task_report": set_current_task_report,
    }
    exec("from __future__ import annotations\n\nclass Ctl:\n" + body, namespace)  # noqa: S102
    ctl = namespace["Ctl"]()
    ctl.logger = logging.getLogger("test")
    ctl.translation_owner = "provider.playlist_bridge"
    return ctl, calls


class _Mapping:
    def __init__(self, provider_domain: str, provider_instance: str, item_id: str = "x") -> None:
        self.provider_domain = provider_domain
        self.provider_instance = provider_instance
        self.item_id = item_id


class _Playlist:
    def __init__(self, item_id, name, mappings, is_dynamic=False, private_to=None, owner=None) -> None:
        self.access = type("Access", (), {"owner": owner})() if owner else None
        self.private_to = private_to
        self.item_id = item_id
        self.name = name
        self.provider_mappings = mappings
        self.is_dynamic = is_dynamic


def test_migrate_playlist_forwards_to_the_server_command() -> None:
    import asyncio

    forwarded: list[tuple] = []

    class _Playlists:
        async def migrate_playlist(self, db_playlist_id, destination_provider="builtin", name=None, match_policy=None):
            forwarded.append((db_playlist_id, destination_provider, name, match_policy))
            return "task"

    ctl, _calls = _playlist_bridge_provider()
    ctl.mass = type("Mass", (), {"music": type("Music", (), {"playlists": _Playlists()})()})()

    # the argument order of the released frontend call: id, destination, policy, name
    assert asyncio.run(ctl.migrate_playlist("10", "spotify1", "exact", "Copy")) == "task"
    assert asyncio.run(ctl.migrate_playlist("11", "builtin")) == "task"
    assert forwarded == [
        ("10", "spotify1", "Copy", _StubPlaylistMatchPolicy.EXACT),
        ("11", "builtin", None, _StubPlaylistMatchPolicy.SAME_RECORDING),
    ]
    with pytest.raises(_StubMusicAssistantError, match="not a playlist match policy"):
        asyncio.run(ctl.migrate_playlist("12", "builtin", "anything goes"))
    assert len(forwarded) == 2


def test_the_stubbed_match_policy_matches_the_pinned_models() -> None:
    enums = (ROOT / "tests" / "fixtures" / "music_assistant_models_enums_1_1_264.py").read_text(encoding="utf-8")
    block = enums.split("class PlaylistMatchPolicy(StrEnum):", 1)[1].split("\nclass ", 1)[0]
    values = set(re.findall(r'^    [A-Z_]+ = "([a-z_]+)"$', block, flags=re.MULTILINE))
    assert values == {member.value for member in _StubPlaylistMatchPolicy}


class _ArchivePlaylistsController:
    """The self.mass.music.playlists surface _archive_playlists calls."""

    def __init__(self, playlists, fail_item_ids: set[str] | None = None) -> None:
        self._playlists = playlists
        self._fail_item_ids = fail_item_ids or set()
        self.exported: list[str] = []
        self.imported: list[tuple[str, bool]] = []
        self.owners: list[str | None] = []

    @staticmethod
    def _acting_user_id():
        user = _ACTING_USER.get()
        return user.user_id if user else None

    async def library_items(self, *, limit, offset, summary):
        # as on the server: without a user every playlist is listed
        assert summary is False
        user_id = self._acting_user_id()
        visible = [p for p in self._playlists if user_id is None or p.private_to in (None, user_id)]
        return visible[offset : offset + limit]

    async def iter_library_items(self):
        for playlist in self._playlists:
            yield playlist

    async def export_playlist(self, item_id):
        self.exported.append(item_id)
        if item_id in self._fail_item_ids:
            raise _StubMusicAssistantError(f"item {item_id} failed")
        return f"m3u:{item_id}"

    async def import_playlist(self, m3u_data, library_matching=False):
        self.imported.append((m3u_data, library_matching))
        self.owners.append(self._acting_user_id())
        return _Playlist(f"new-{m3u_data}", m3u_data, [])


def _archive_provider(playlists, fail_item_ids=None, users=("ann",)):
    ctl, calls = _playlist_bridge_provider()
    controller = _ArchivePlaylistsController(playlists, fail_item_ids)
    accounts = {user.user_id: user for user in (_User(u) if isinstance(u, str) else u for u in users)}

    async def get_user(user_id):
        return accounts.get(user_id)

    ctl.mass = SimpleNamespace(
        music=SimpleNamespace(playlists=controller),
        webserver=SimpleNamespace(auth=SimpleNamespace(get_user=get_user)),
    )
    return ctl, controller, calls


def test_archive_playlists_skips_dynamic_builtin_only_mismatched_and_already_archived() -> None:
    import asyncio

    playlists = [
        _Playlist("1", "Dynamic Mix", [_Mapping("spotify", "spotify1")], is_dynamic=True),
        _Playlist("2", "Local Copy", [_Mapping("builtin", "builtin")]),
        _Playlist("3", "Apple Playlist", [_Mapping("apple_music", "apple1")]),
        _Playlist("4", "Already Archived", [_Mapping("spotify", "spotify1")]),
        _Playlist("5", "Already Archived", [_Mapping("builtin", "builtin")]),
        _Playlist("6", "New Playlist", [_Mapping("spotify", "spotify1")]),
    ]
    ctl, controller, calls = _archive_provider(playlists)

    asyncio.run(ctl._archive_playlists("spotify", "ann"))

    # only playlist 6 is spotify-sourced, not dynamic, not builtin-only, and
    # its name is not already a builtin playlist (playlist 4 shares its name
    # with builtin playlist 5, so it is skipped as already archived; playlist
    # 5 itself is also builtin-only, so the builtin-only count is 2: playlists
    # 2 and 5)
    assert controller.exported == ["6"]
    assert len(controller.imported) == 1
    assert controller.imported[0][1] is False  # library_matching=False
    report = calls["report"][-1]
    assert "Archived: 1" in report
    assert "Skipped (dynamic): 1" in report
    assert "Skipped (builtin-only): 2" in report
    assert "Skipped (provider mismatch): 1" in report
    assert "Skipped (already archived): 1" in report
    assert "Failed: 0" in report


def test_archive_playlists_reports_a_failure_and_continues() -> None:
    import asyncio

    playlists = [
        _Playlist("1", "Bad Playlist", [_Mapping("spotify", "spotify1")]),
        _Playlist("2", "Good Playlist", [_Mapping("spotify", "spotify1")]),
    ]
    ctl, controller, calls = _archive_provider(playlists, fail_item_ids={"1"})

    # a single bad playlist must not abort the run: the second is still archived
    asyncio.run(ctl._archive_playlists(None, "ann"))

    assert controller.exported == ["1", "2"]
    assert len(controller.imported) == 1
    assert calls["failures"] == ["Bad Playlist: item 1 failed"]
    report = calls["report"][-1]
    assert "Archived: 1" in report
    assert "Failed: 1" in report
    assert "Bad Playlist" in report


def test_archive_playlists_acts_as_the_user_that_asked_for_it() -> None:
    """The task worker clears the user context, and a run without a user sees everything."""
    playlists = [
        _Playlist("1", "Ann's secret", [_Mapping("spotify", "spotify--ann")], private_to="ann"),
        # Ann's private local playlist must not make Bob's of the same name count as archived
        _Playlist("2", "Party", [_Mapping("builtin", "builtin")], private_to="ann"),
        _Playlist("3", "Party", [_Mapping("spotify", "spotify--bob")], private_to="bob"),
        # more than one page, so the listing must be read to its end
        *(_Playlist(str(n), f"Mix {n}", [_Mapping("tidal", "tidal--home")]) for n in range(10, 520)),
    ]
    ctl, controller, calls = _archive_provider(playlists, users=("ann", "bob"))
    queued = []
    ctl.mass.tasks = type("Tasks", (), {"run_background_task": lambda self, **kwargs: queued.append(kwargs)})()

    async def ask(user):
        _ACTING_USER.set(user)
        await ctl.archive_playlists(None)

    asyncio.run(ask(_User("bob")))
    # the handler runs in the worker's context, which has no user
    asyncio.run(queued[0]["handler"]())

    assert queued[0]["user_id"] == "bob"
    assert controller.exported == ["3", *(str(n) for n in range(10, 520))]
    assert set(controller.owners) == {"bob"}
    assert "secret" not in str(calls)

    # a second member gets a run of its own instead of the first one's task
    asyncio.run(ask(_User("ann")))
    assert queued[1]["task_id"] != queued[0]["task_id"]


def test_archive_playlists_does_not_take_another_members_copy_for_its_own() -> None:
    local, spotify = [_Mapping("builtin", "builtin")], [_Mapping("spotify", "spotify--bob")]
    playlists = [
        # Ann's copy of her own "Workout" is shared with members, so Bob sees it
        _Playlist("1", "Workout", local, owner="ann"),
        _Playlist("2", "Workout", spotify),
        # his own copy, and one from before 2.11 that belongs to the whole home
        _Playlist("3", "Party", local, owner="bob"),
        _Playlist("4", "Party", spotify),
        _Playlist("5", "Chill", local),
        _Playlist("6", "Chill", spotify),
    ]
    ctl, controller, _calls = _archive_provider(playlists, users=("ann", "bob"))
    asyncio.run(ctl._archive_playlists(None, "bob"))
    assert controller.exported == ["2"]


def test_archive_playlists_refuses_an_account_that_lost_its_rights() -> None:
    playlists = [_Playlist("1", "Mix", [_Mapping("spotify", "spotify1")])]
    # removed or disabled, or demoted, while the task was waiting
    for users in ((), (_User("ann", scopes=()),)):
        ctl, controller, _calls = _archive_provider(playlists, users=users)
        with pytest.raises(_StubInsufficientPermissionsError, match="no longer"):
            asyncio.run(ctl._archive_playlists(None, "ann"))
        assert controller.exported == []
    # and there is no run without a user at all
    with pytest.raises(_StubInsufficientPermissionsError, match="requires a user"):
        asyncio.run(ctl.archive_playlists(None))


def test_archive_playlists_task_id_is_deterministic_for_source_provider() -> None:
    import asyncio

    ctl, _calls = _playlist_bridge_provider()
    captured = []

    class _Tasks:
        def run_background_task(self, **kwargs):
            captured.append(kwargs)
            return kwargs

    ctl.mass = type("Mass", (), {"tasks": _Tasks()})()

    async def ask(source_provider):
        _ACTING_USER.set(_User("ann"))
        await ctl.archive_playlists(source_provider)

    asyncio.run(ask("spotify"))
    asyncio.run(ask("spotify"))
    asyncio.run(ask(None))

    # same user and source_provider -> same task id, so a double-click is deduped by
    # the tasks controller instead of starting a second overlapping run
    assert captured[0]["task_id"] == captured[1]["task_id"] == "playlist_bridge_archive_ann_spotify"
    assert captured[2]["task_id"] == "playlist_bridge_archive_ann_all"
    # a long bulk job must never jump ahead of interactive tasks
    assert captured[0].get("priority", False) is False


def test_playlist_bridge_main_writes_once_and_is_idempotent(tmp_path: Path) -> None:
    providers_dir = tmp_path / "providers"
    providers_dir.mkdir()
    assert bridge.main(["playlist_bridge.py", str(providers_dir)]) == 0
    provider_dir = providers_dir / "playlist_bridge"
    manifest_once = (provider_dir / "manifest.json").read_bytes()
    strings_once = (provider_dir / "strings.json").read_bytes()
    init_once = (provider_dir / "__init__.py").read_bytes()
    assert b"\r\n" not in manifest_once
    assert b"\r\n" not in strings_once
    assert b"\r\n" not in init_once
    assert bridge.main(["playlist_bridge.py", str(providers_dir)]) == 0
    assert (provider_dir / "manifest.json").read_bytes() == manifest_once
    assert (provider_dir / "strings.json").read_bytes() == strings_once
    assert (provider_dir / "__init__.py").read_bytes() == init_once
