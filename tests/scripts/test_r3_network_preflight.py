"""Deterministic tests for the R3 offline preflight classifier and encoding."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "cn-regression"
sys.path.insert(0, str(SCRIPTS))

from r3_preflight import _classify_network_state  # noqa: E402


def _payload(
    *,
    adapter_status: str = "Up",
    media: str = "Connected",
    admin: str = "Up",
    connection: str = "Connected",
    name: str = "WLAN",
    virtual: bool = False,
    ipv4: list[str] | None = None,
    routes: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "query_status": "PASS",
        "adapters": [
            {
                "name": name,
                "interface_index": 20,
                "status": adapter_status,
                "media_connection_state": media,
                "admin_status": admin,
                "virtual": virtual,
            }
        ],
        "ip_interfaces": [
            {
                "name": name,
                "interface_index": 20,
                "address_family": "IPv4",
                "connection_state": connection,
            }
        ],
        "routes": routes or [],
        "ip_configs": [
            {
                "name": name,
                "interface_index": 20,
                "ipv4": ipv4 if ipv4 is not None else ["192.168.1.10"],
                "ipv6": [],
                "ipv4_gateway": ["192.168.1.1"],
                "ipv6_gateway": [],
            }
        ],
    }


def test_wlan_connected_is_active():
    result = _classify_network_state(_payload())
    assert result["network_state_confirmed"] is True
    assert result["external_interfaces_absent"] is False
    assert result["active_external_interfaces"][0]["name"] == "WLAN"


def test_disconnected_wlan_with_residual_ip_and_gateway_is_not_active():
    result = _classify_network_state(
        _payload(adapter_status="Disconnected", media="Disconnected", connection="Disconnected")
    )
    assert result["network_state_confirmed"] is True
    assert result["external_interfaces_absent"] is True
    assert result["default_gateway_configs"]


def test_disabled_wlan_is_not_active():
    result = _classify_network_state(
        _payload(adapter_status="Disabled", media="Disconnected", admin="Down", connection="Disconnected")
    )
    assert result["external_interfaces_absent"] is True


def test_unconnected_ethernet_is_not_active():
    result = _classify_network_state(
        _payload(name="以太网", adapter_status="Disconnected", media="Disconnected", connection="Disconnected")
    )
    assert result["external_interfaces_absent"] is True


def test_vpn_with_active_external_route_is_active():
    result = _classify_network_state(
        _payload(
            name="VPN",
            virtual=True,
            routes=[
                {
                    "name": "VPN",
                    "interface_index": 20,
                    "destination_prefix": "0.0.0.0/0",
                    "next_hop": "10.8.0.1",
                    "state": "Alive",
                }
            ],
        )
    )
    assert result["external_interfaces_absent"] is False
    assert "alive_external_default_route" in result["active_external_interfaces"][0]["reasons"]


def test_ipv6_external_route_is_active():
    payload = _payload(ipv4=[])
    payload["routes"] = [
        {
            "name": "WLAN",
            "interface_index": 20,
            "destination_prefix": "::/0",
            "next_hop": "2001:db8::1",
            "state": "Alive",
        }
    ]
    result = _classify_network_state(payload)
    assert result["external_interfaces_absent"] is False


def test_no_external_interface_but_loopback_is_safe():
    payload = {
        "query_status": "PASS",
        "adapters": [],
        "ip_interfaces": [
            {
                "name": "Loopback Pseudo-Interface 1",
                "interface_index": 1,
                "address_family": "IPv4",
                "connection_state": "Connected",
            }
        ],
        "routes": [],
        "ip_configs": [],
    }
    result = _classify_network_state(payload)
    assert result["network_state_confirmed"] is True
    assert result["external_interfaces_absent"] is True


def test_network_query_failure_is_fail_closed():
    result = _classify_network_state(
        {"query_status": "ERROR", "error": "查询网络状态失败"}
    )
    assert result["network_state_confirmed"] is False
    assert result["external_interfaces_absent"] is False
    assert result["error"] == "查询网络状态失败"


def test_mixed_disconnected_and_active_interfaces_is_active():
    payload = _payload(
        adapter_status="Disconnected",
        media="Disconnected",
        connection="Disconnected",
    )
    payload["adapters"].append(
        {
            "name": "VPN",
            "interface_index": 42,
            "status": "Up",
            "media_connection_state": "Connected",
            "admin_status": "Up",
            "virtual": True,
        }
    )
    payload["ip_interfaces"].append(
        {
            "name": "VPN",
            "interface_index": 42,
            "address_family": "IPv4",
            "connection_state": "Connected",
        }
    )
    result = _classify_network_state(payload)
    assert result["external_interfaces_absent"] is False
    assert any(item["name"] == "VPN" for item in result["active_external_interfaces"])


def test_connected_ip_interface_without_adapter_is_fail_closed():
    payload = {
        "query_status": "PASS",
        "adapters": [],
        "ip_interfaces": [
            {
                "name": "隐藏 VPN",
                "interface_index": 77,
                "address_family": "IPv4",
                "connection_state": "Connected",
            }
        ],
        "routes": [],
        "ip_configs": [],
    }
    result = _classify_network_state(payload)
    assert result["network_state_confirmed"] is False
    assert result["external_interfaces_absent"] is False
    assert result["classification_reason"] == "active_or_uncertain_external_path"


def test_chinese_adapter_name_and_error_survive_utf8_round_trip(tmp_path):
    path = tmp_path / "中文网络状态.json"
    payload = {
        "network_adapters": {
            "active_external_interfaces": [{"name": "以太网 2"}],
        },
        "external_probe": {
            "observations": [{"error": "无法连接：目标主机不可达"}],
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if os.name != "nt":
        pytest.skip("Windows PowerShell encoding regression")
    command = (
        "$utf8=New-Object System.Text.UTF8Encoding($false);"
        "[Console]::OutputEncoding=$utf8;$OutputEncoding=$utf8;"
        f"$data=(Get-Content -LiteralPath '{path}' -Raw -Encoding UTF8 | ConvertFrom-Json);"
        "[pscustomobject]@{"
        "name=$data.network_adapters.active_external_interfaces[0].name;"
        "error=$data.external_probe.observations[0].error"
        "}|ConvertTo-Json -Compress"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        encoding="utf-8",
        errors="strict",
        timeout=30,
        check=True,
    )
    parsed = json.loads(completed.stdout)
    assert parsed == {"name": "以太网 2", "error": "无法连接：目标主机不可达"}
