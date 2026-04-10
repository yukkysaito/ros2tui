from __future__ import annotations

import asyncio
import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ros2tui.models import ResourceEntry, ResourceKind
from ros2tui.parsing import parse_param_list, parse_simple_list, parse_typed_list


@dataclass(frozen=True)
class CommandResult:
    stdout: str
    stderr: str
    exit_code: int

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def combined_output(self) -> str:
        parts = [part.strip() for part in (self.stdout, self.stderr) if part.strip()]
        return "\n".join(parts)


class Ros2Bridge:
    def __init__(self, setup_script: str | None = None, timeout: float = 8.0) -> None:
        setup = setup_script or os.environ.get("ROS2TUI_SETUP_SCRIPT", "/opt/ros/humble/setup.bash")
        self.setup_script = Path(setup)
        self.timeout = float(os.environ.get("ROS2TUI_COMMAND_TIMEOUT", timeout))

    def _shell_command(self, ros2_args: Sequence[str], *, stream: bool = False) -> str:
        prefix = f"source {shlex.quote(str(self.setup_script))} >/dev/null 2>&1 && export PYTHONUNBUFFERED=1 && "
        command = shlex.join(["ros2", *ros2_args])
        if stream:
            command = f"stdbuf -oL -eL {command}"
        return prefix + command

    async def _create_process(
        self, ros2_args: Sequence[str], *, stream: bool = False
    ) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            "bash",
            "-lc",
            self._shell_command(ros2_args, stream=stream),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

    async def run(self, ros2_args: Sequence[str], *, timeout: float | None = None) -> CommandResult:
        process = await self._create_process(ros2_args)
        wait_timeout = self.timeout if timeout is None else timeout
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=wait_timeout)
        except asyncio.TimeoutError:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            try:
                await process.wait()
            except ProcessLookupError:
                pass
            return CommandResult("", f"Command timed out after {wait_timeout:.1f}s", 124)
        return CommandResult(stdout.decode(errors="replace"), stderr.decode(errors="replace"), process.returncode)

    async def open_stream(self, ros2_args: Sequence[str]) -> asyncio.subprocess.Process:
        return await self._create_process(ros2_args, stream=True)

    async def snapshot(
        self,
        *,
        kinds: Sequence[ResourceKind] | None = None,
    ) -> tuple[dict[ResourceKind, list[ResourceEntry]], dict[ResourceKind, str]]:
        requested_kinds = tuple(kinds or tuple(ResourceKind))
        commands = {
            ResourceKind.NODE: ["node", "list"],
            ResourceKind.TOPIC: ["topic", "list", "-t"],
            ResourceKind.SERVICE: ["service", "list", "-t"],
            ResourceKind.PARAM: ["param", "list"],
        }
        results = await asyncio.gather(*(self.run(commands[kind]) for kind in requested_kinds))
        catalogs: dict[ResourceKind, list[ResourceEntry]] = {}
        errors: dict[ResourceKind, str] = {}

        for kind, result in zip(requested_kinds, results):
            if kind is ResourceKind.NODE:
                catalogs[kind] = [
                    ResourceEntry(kind=kind, key=name, title=name, subtitle="node")
                    for name in parse_simple_list(result.stdout)
                ]
            elif kind is ResourceKind.TOPIC:
                catalogs[kind] = [
                    ResourceEntry(kind=kind, key=name, title=name, subtitle=msg_type, meta={"type": msg_type})
                    for name, msg_type in parse_typed_list(result.stdout)
                ]
            elif kind is ResourceKind.SERVICE:
                catalogs[kind] = [
                    ResourceEntry(kind=kind, key=name, title=name, subtitle=service_type, meta={"type": service_type})
                    for name, service_type in parse_typed_list(result.stdout)
                ]
            else:
                catalogs[kind] = [
                    ResourceEntry(
                        kind=kind,
                        key=f"{node}:{param}",
                        title=param,
                        subtitle=node,
                        meta={"node": node},
                    )
                    for node, param in parse_param_list(result.stdout)
                ]

            if not result.ok and result.combined_output:
                errors[kind] = self._summarize_error(result.combined_output)

        return catalogs, errors

    @staticmethod
    def _summarize_error(text: str) -> str:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            return "unknown error"
        if any(line.startswith("Traceback ") for line in lines):
            return lines[-1]
        return lines[0]

    async def node_info(self, node_name: str) -> CommandResult:
        return await self.run(["node", "info", node_name])

    async def topic_info(self, topic_name: str) -> CommandResult:
        return await self.run(["topic", "info", topic_name, "-v"])

    async def topic_type(self, topic_name: str) -> CommandResult:
        return await self.run(["topic", "type", topic_name])

    async def service_info(self, service_name: str) -> CommandResult:
        return await self.run(["service", "info", service_name])

    async def service_type(self, service_name: str) -> CommandResult:
        return await self.run(["service", "type", service_name])

    async def param_get(self, node_name: str, parameter_name: str) -> CommandResult:
        return await self.run(["param", "get", node_name, parameter_name])

    async def param_describe(self, node_name: str, parameter_name: str) -> CommandResult:
        return await self.run(["param", "describe", node_name, parameter_name])

    async def set_param(self, node_name: str, parameter_name: str, value: str) -> CommandResult:
        return await self.run(["param", "set", node_name, parameter_name, value], timeout=max(self.timeout, 15.0))

    async def call_service(self, service_name: str, service_type: str, request_body: str) -> CommandResult:
        return await self.run(
            ["service", "call", service_name, service_type, request_body],
            timeout=max(self.timeout, 20.0),
        )

    def node_log_stream_args(self, node_name: str) -> list[str]:
        return ["topic", "echo", "/rosout"]

    def topic_echo_stream_args(self, topic_name: str) -> list[str]:
        return ["topic", "echo", topic_name]

    def topic_field_stream_args(self, topic_name: str, field_path: str) -> list[str]:
        return ["topic", "echo", topic_name, "--field", field_path]
