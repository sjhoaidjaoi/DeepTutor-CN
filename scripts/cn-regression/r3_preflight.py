"""Check the Phase 01-R3 symlink and offline test prerequisites."""

from __future__ import annotations

import argparse
from datetime import datetime
import ipaddress
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import time


REPO = Path(__file__).resolve().parents[2]
PROVIDER_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DASHSCOPE_API_KEY",
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "COHERE_API_KEY",
    "XAI_API_KEY",
    "AZURE_OPENAI_API_KEY",
)


def _extended(path: Path) -> str:
    absolute = str(path.resolve())
    return absolute if absolute.startswith("\\\\?\\") else "\\\\?\\" + absolute


def _registry() -> dict[str, object]:
    import winreg

    values: dict[str, object] = {}
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
        ) as key:
            for name in ("AllowDevelopmentWithoutDevLicense", "AllowAllTrustedApps"):
                try:
                    values[name] = int(winreg.QueryValueEx(key, name)[0])
                except FileNotFoundError:
                    values[name] = None
    except OSError as exc:
        values["error"] = f"{type(exc).__name__}: {exc}"
    return values


def _symlink_probe(root: Path) -> dict[str, object]:
    basic = root / "basic"
    basic.mkdir()
    file_target = basic / "target.txt"
    file_target.write_text("unchanged", encoding="utf-8")
    file_link = basic / "file-link.txt"
    directory_target = basic / "directory-target"
    directory_target.mkdir()
    marker = directory_target / "marker.txt"
    marker.write_text("preserved", encoding="utf-8")
    directory_link = basic / "directory-link"

    long_parent = root / "long-路径" / ("nested-" + "x" * 36)
    for _ in range(7):
        long_parent /= "segment-" + "y" * 32
    long_target_dir = long_parent / "target"
    long_link_dir = long_parent / "links"
    os.makedirs(_extended(long_target_dir), exist_ok=True)
    os.makedirs(_extended(long_link_dir), exist_ok=True)
    long_file = long_target_dir / "long-target.txt"
    long_file_link = long_link_dir / "long-file-link.txt"
    long_dir_target = long_target_dir / "directory"
    os.makedirs(_extended(long_dir_target), exist_ok=True)
    long_dir_marker = long_dir_target / "marker.txt"
    with open(_extended(long_dir_marker), "w", encoding="utf-8") as stream:
        stream.write("long-preserved")
    long_directory_link = long_link_dir / "long-directory-link"
    result: dict[str, object] = {
        "developer_mode_registry": _registry(),
        "filesystem": "NTFS",
        "symlink_evaluation": subprocess.run(
            ["fsutil", "behavior", "query", "SymlinkEvaluation"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip().splitlines(),
    }
    try:
        with open(_extended(long_file), "w", encoding="utf-8") as stream:
            stream.write("long-unchanged")
        os.symlink(file_target, file_link)
        file_ok = (
            os.path.islink(file_link)
            and file_link.read_text(encoding="utf-8") == "unchanged"
        )
        file_link.unlink()
        file_safe = file_target.read_text(encoding="utf-8") == "unchanged"

        os.symlink(directory_target, directory_link, target_is_directory=True)
        directory_ok = (
            os.path.islink(directory_link)
            and (directory_link / "marker.txt").read_text(encoding="utf-8") == "preserved"
        )
        directory_link.rmdir()
        directory_safe = marker.read_text(encoding="utf-8") == "preserved"

        os.symlink(_extended(long_file), _extended(long_file_link))
        long_file_ok = (
            os.path.islink(_extended(long_file_link))
            and open(_extended(long_file_link), encoding="utf-8").read() == "long-unchanged"
        )
        os.unlink(_extended(long_file_link))
        long_file_safe = os.path.isfile(_extended(long_file))

        os.symlink(
            _extended(long_dir_target),
            _extended(long_directory_link),
            target_is_directory=True,
        )
        long_directory_ok = (
            os.path.islink(_extended(long_directory_link))
            and open(_extended(long_dir_marker), encoding="utf-8").read()
            == "long-preserved"
        )
        os.rmdir(_extended(long_directory_link))
        long_directory_safe = os.path.isfile(_extended(long_dir_marker))
        result.update(
            {
                "status": "PASS"
                if all(
                    (
                        file_ok,
                        file_safe,
                        directory_ok,
                        directory_safe,
                        long_file_ok,
                        long_file_safe,
                        long_directory_ok,
                        long_directory_safe,
                    )
                )
                else "FAIL",
                "file_symlink": bool(file_ok),
                "file_target_preserved": bool(file_safe),
                "directory_symlink": bool(directory_ok),
                "directory_target_preserved": bool(directory_safe),
                "long_path_file_symlink": bool(long_file_ok),
                "long_path_file_target_preserved": bool(long_file_safe),
                "long_path_directory_symlink": bool(long_directory_ok),
                "long_path_directory_target_preserved": bool(long_directory_safe),
                "long_file_path_length": len(_extended(long_file_link)),
                "long_directory_path_length": len(_extended(long_directory_link)),
            }
        )
    except OSError as exc:
        result.update(
            {
                "status": "BLOCKED",
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
    return result


def _loopback_probe() -> dict[str, object]:
    records: dict[str, object] = {}
    for host, family in (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)):
        with socket.socket(family, socket.SOCK_STREAM) as server:
            server.bind((host, 0))
            server.listen()
            port = server.getsockname()[1]
            with socket.create_connection((host, port), timeout=2):
                records[host] = "PASS"
    return records


def _is_external_address(value: object) -> bool:
    text = str(value or "").split("%", 1)[0]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return not (
        address.is_loopback
        or address.is_link_local
        or address.is_unspecified
    )


def _classify_network_state(payload: dict[str, object]) -> dict[str, object]:
    """Classify live network paths without trusting stale Get-NetIPConfiguration."""
    if payload.get("query_status") != "PASS":
        return {
            **payload,
            "query_status": str(payload.get("query_status") or "UNKNOWN"),
            "network_state_confirmed": False,
            "active_external_interfaces": [],
            "external_interfaces_absent": False,
            "classification_reason": "network_query_failed",
        }

    adapters = payload.get("adapters") or []
    interfaces = payload.get("ip_interfaces") or []
    routes = payload.get("routes") or []
    configs = payload.get("ip_configs") or []
    if not all(isinstance(rows, list) for rows in (adapters, interfaces, routes, configs)):
        return {
            **payload,
            "network_state_confirmed": False,
            "active_external_interfaces": [],
            "external_interfaces_absent": False,
            "classification_reason": "invalid_network_payload",
        }

    adapter_by_index = {
        int(item["interface_index"]): item
        for item in adapters
        if isinstance(item, dict) and "interface_index" in item
    }
    interface_by_index: dict[int, list[dict[str, object]]] = {}
    uncertain: list[str] = []
    for item in interfaces:
        if not isinstance(item, dict) or "interface_index" not in item:
            uncertain.append("ip_interface_missing_index")
            continue
        interface_by_index.setdefault(int(item["interface_index"]), []).append(item)

    config_by_index = {
        int(item["interface_index"]): item
        for item in configs
        if isinstance(item, dict) and "interface_index" in item
    }
    for index, rows in interface_by_index.items():
        if index == 1:
            continue
        if index not in adapter_by_index and any(
            str(item.get("connection_state") or "").lower() == "connected"
            for item in rows
        ):
            uncertain.append(f"connected_ip_interface_without_adapter:{index}")

    active: dict[int, dict[str, object]] = {}
    for index, adapter in adapter_by_index.items():
        status = str(adapter.get("status") or "").lower()
        media = str(adapter.get("media_connection_state") or "").lower()
        admin = str(adapter.get("admin_status") or "").lower()
        if index == 1 or "loopback" in str(adapter.get("name") or "").lower():
            continue
        connected = status == "up" and media == "connected" and admin in {"up", ""}
        if status == "up" and media not in {"connected", "disconnected"}:
            uncertain.append(f"adapter_{index}_media_state_unknown:{media}")
        if connected:
            config = config_by_index.get(index, {})
            addresses = [
                address
                for key in ("ipv4", "ipv6")
                for address in (config.get(key) or [])
                if _is_external_address(address)
            ]
            interface_states = interface_by_index.get(index, [])
            if not interface_states or not any(
                str(item.get("connection_state") or "").lower() == "connected"
                for item in interface_states
            ):
                uncertain.append(f"adapter_{index}_ip_interface_not_confirmed")
            active[index] = {
                "name": str(adapter.get("name") or config.get("name") or index),
                "interface_index": index,
                "addresses": addresses,
                "reasons": ["adapter_up_and_media_connected"],
                "virtual": bool(adapter.get("virtual")),
            }

    for route in routes:
        if not isinstance(route, dict):
            uncertain.append("invalid_route")
            continue
        state = str(route.get("state") or "").lower()
        if state not in {"alive", "0"}:
            if state not in {"dead", "invalid", "1", "2"}:
                uncertain.append(f"route_state_unknown:{state}")
            continue
        index = int(route.get("interface_index") or 0)
        next_hop = str(route.get("next_hop") or "")
        if index == 1 or not next_hop or not _is_external_address(next_hop):
            continue
        adapter = adapter_by_index.get(index)
        if adapter is None:
            uncertain.append(f"route_{index}_adapter_missing")
            continue
        status = str(adapter.get("status") or "").lower()
        media = str(adapter.get("media_connection_state") or "").lower()
        if status != "up" or media != "connected":
            uncertain.append(f"route_{index}_adapter_not_connected")
            continue
        record = active.setdefault(
            index,
            {
                "name": str(adapter.get("name") or route.get("name") or index),
                "interface_index": index,
                "addresses": [],
                "reasons": [],
                "virtual": bool(adapter.get("virtual")),
            },
        )
        reasons = record["reasons"]
        assert isinstance(reasons, list)
        if "alive_external_default_route" not in reasons:
            reasons.append("alive_external_default_route")

    up_adapters = [
        item
        for item in adapters
        if isinstance(item, dict) and str(item.get("status") or "").lower() == "up"
    ]
    default_gateway_configs = [
        item
        for item in configs
        if isinstance(item, dict)
        and (
            any(_is_external_address(value) for value in (item.get("ipv4_gateway") or []))
            or any(_is_external_address(value) for value in (item.get("ipv6_gateway") or []))
        )
    ]
    return {
        **payload,
        "query_status": "PASS",
        "up_adapters": up_adapters,
        "default_gateway_configs": default_gateway_configs,
        "network_state_confirmed": not uncertain,
        "active_external_interfaces": list(active.values()),
        "external_interfaces_absent": not active and not uncertain,
        "uncertain_observations": uncertain,
        "classification_reason": (
            "no_active_external_path"
            if not active and not uncertain
            else "active_or_uncertain_external_path"
        ),
    }


def _adapter_state() -> dict[str, object]:
    script = r"""
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
try {
  $adapters = @(Get-NetAdapter -ErrorAction Stop | ForEach-Object {
    [pscustomobject]@{
      name=$_.Name
      description=$_.InterfaceDescription
      interface_index=[int]$_.InterfaceIndex
      status=[string]$_.Status
      media_connection_state=[string]$_.MediaConnectionState
      admin_status=[string]$_.AdminStatus
      hardware=[bool]$_.HardwareInterface
      virtual=[bool]$_.Virtual
    }
  })
  $ipInterfaces = @(Get-NetIPInterface -ErrorAction Stop | ForEach-Object {
    [pscustomobject]@{
      name=$_.InterfaceAlias
      interface_index=[int]$_.InterfaceIndex
      address_family=[string]$_.AddressFamily
      connection_state=[string]$_.ConnectionState
      admin_status=[string]$_.AdminStatus
      interface_metric=[int]$_.InterfaceMetric
    }
  })
  $routes = @(Get-NetRoute -ErrorAction Stop | Where-Object {
    $_.DestinationPrefix -eq '0.0.0.0/0' -or $_.DestinationPrefix -eq '::/0'
  } | ForEach-Object {
    [pscustomobject]@{
      name=$_.InterfaceAlias
      interface_index=[int]$_.InterfaceIndex
      destination_prefix=[string]$_.DestinationPrefix
      next_hop=[string]$_.NextHop
      state=[string]$_.State
      route_metric=[int]$_.RouteMetric
      interface_metric=[int]$_.InterfaceMetric
    }
  })
  $configs = @(Get-NetIPConfiguration -ErrorAction Stop | ForEach-Object {
    [pscustomobject]@{
      name=$_.InterfaceAlias
      interface_index=[int]$_.InterfaceIndex
      ipv4=@($_.IPv4Address | ForEach-Object { [string]$_.IPAddress })
      ipv6=@($_.IPv6Address | ForEach-Object { [string]$_.IPAddress })
      ipv4_gateway=@($_.IPv4DefaultGateway | ForEach-Object { [string]$_.NextHop })
      ipv6_gateway=@($_.IPv6DefaultGateway | ForEach-Object { [string]$_.NextHop })
    }
  })
  [pscustomobject]@{
    query_status='PASS'
    adapters=$adapters
    ip_interfaces=$ipInterfaces
    routes=$routes
    ip_configs=$configs
  } | ConvertTo-Json -Depth 8 -Compress
} catch {
  [pscustomobject]@{
    query_status='ERROR'
    error=('{0}: {1}' -f $_.Exception.GetType().FullName, $_.Exception.Message)
  } | ConvertTo-Json -Depth 4 -Compress
}
"""
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        encoding="utf-8",
        errors="strict",
        timeout=30,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return {
            "query_status": "UNKNOWN",
            "error": completed.stderr[-2000:],
            "network_state_confirmed": False,
            "active_external_interfaces": [],
            "external_interfaces_absent": False,
            "classification_reason": "powershell_query_failed",
        }
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        return {
            "query_status": "UNKNOWN",
            "error": f"{type(exc).__name__}: {exc}",
            "raw_stdout_excerpt": completed.stdout[-2000:],
            "network_state_confirmed": False,
            "active_external_interfaces": [],
            "external_interfaces_absent": False,
            "classification_reason": "powershell_json_invalid",
        }
    return _classify_network_state(payload)


def _external_probe(timeout: float = 0.75) -> dict[str, object]:
    targets = [
        ("192.0.2.1", 9),
        ("198.51.100.1", 9),
        ("203.0.113.1", 9),
        ("2001:db8::1", 9),
    ]
    reached = []
    observations = []
    for host, port in targets:
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect((host, port))
            reached.append(host)
            observations.append({"host": host, "result": "CONNECTED"})
        except OSError as exc:
            observations.append(
                {
                    "host": host,
                    "result": "BLOCKED_OR_UNREACHABLE",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    return {
        "provider_contacted": False,
        "targets_connected": reached,
        "all_external_probes_blocked": not reached,
        "observations": observations,
    }


def main() -> int:
    from r2_preflight import token_identity

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, default=REPO / ".pytest_tmp")
    parser.add_argument("--json", type=Path)
    parser.add_argument(
        "--require-offline",
        action="store_true",
        help="Fail unless external interfaces are inactive and all external probes fail.",
    )
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="r3-preflight-", dir=args.scratch))
    symlink = _symlink_probe(root)
    loopback = _loopback_probe()
    adapters = _adapter_state()
    external = _external_probe()
    offline_ready = bool(
        adapters.get("external_interfaces_absent")
        and external.get("all_external_probes_blocked")
        and all(value == "PASS" for value in loopback.values())
    )
    result = {
        "phase": "01-R3",
        "recorded_at": datetime.now().astimezone().isoformat(),
        "host": platform.platform(),
        "token": token_identity(),
        "symlink": symlink,
        "loopback": loopback,
        "network_adapters": adapters,
        "external_probe": external,
        "provider_environment_names_present": [
            name for name in PROVIDER_KEYS if name in os.environ
        ],
        "offline_ready": offline_ready,
        "scratch": str(root),
    }
    symlink_ok = symlink.get("status") == "PASS"
    passed = symlink_ok and (offline_ready if args.require_offline else True)
    result["status"] = (
        "PASS" if passed and symlink_ok else "BLOCKED" if not passed else "PASS"
    )
    result["symlink_preflight_status"] = "PASS" if symlink_ok else "BLOCKED"
    result["offline_preflight_status"] = "PASS" if offline_ready else "BLOCKED"
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
