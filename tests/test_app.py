from __future__ import annotations

from ros2tui.app import Ros2TuiApp
from ros2tui.bridge import CommandResult
from ros2tui.models import ResourceEntry, ResourceKind


class FakeBridge:
    def __init__(self) -> None:
        self.snapshot_calls = []
        self.node_info_calls = 0

    async def snapshot(self, *, kinds=None):
        self.snapshot_calls.append(tuple(kinds or ()))
        return (
            {
                ResourceKind.NODE: [ResourceEntry(ResourceKind.NODE, "/demo", "/demo", "node")],
                ResourceKind.TOPIC: [
                    ResourceEntry(
                        ResourceKind.TOPIC,
                        "/value",
                        "/value",
                        "std_msgs/msg/Float32",
                        {"type": "std_msgs/msg/Float32"},
                    )
                ],
                ResourceKind.SERVICE: [],
                ResourceKind.PARAM: [],
            },
            [],
        )

    async def node_info(self, node_name: str) -> CommandResult:
        self.node_info_calls += 1
        return CommandResult(f"node: {node_name}", "", 0)

    async def topic_info(self, topic_name: str) -> CommandResult:
        return CommandResult(f"topic: {topic_name}", "", 0)

    async def topic_type(self, topic_name: str) -> CommandResult:
        return CommandResult("std_msgs/msg/Float32", "", 0)

    async def service_info(self, service_name: str) -> CommandResult:
        return CommandResult("", "", 0)

    async def service_type(self, service_name: str) -> CommandResult:
        return CommandResult("", "", 0)

    async def param_get(self, node_name: str, parameter_name: str) -> CommandResult:
        return CommandResult("", "", 0)

    async def param_describe(self, node_name: str, parameter_name: str) -> CommandResult:
        return CommandResult("", "", 0)

    async def set_param(self, node_name: str, parameter_name: str, value: str) -> CommandResult:
        return CommandResult("", "", 0)

    async def call_service(self, service_name: str, service_type: str, request_body: str) -> CommandResult:
        return CommandResult("", "", 0)

    async def open_stream(self, ros2_args):
        raise RuntimeError("streaming not needed in smoke test")

    def node_log_stream_args(self, node_name: str):
        return []

    def topic_echo_stream_args(self, topic_name: str):
        return []


async def test_app_mounts_and_selects_first_entry() -> None:
    bridge = FakeBridge()
    app = Ros2TuiApp(bridge=bridge)
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.selected_entry is not None
        assert app.selected_entry.kind is ResourceKind.NODE
        assert bridge.node_info_calls == 1


async def test_auto_refresh_does_not_reload_current_detail() -> None:
    bridge = FakeBridge()
    app = Ros2TuiApp(bridge=bridge)
    async with app.run_test() as pilot:
        await pilot.pause()
        initial_node_info_calls = bridge.node_info_calls
        app._auto_refresh()
        await pilot.pause()
        assert bridge.node_info_calls == initial_node_info_calls
