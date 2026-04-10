from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Iterable, Sequence

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Footer, Header, Input, Label, ListItem, ListView, Log, OptionList, Static, TabPane, TabbedContent, TextArea

from ros2tui.bridge import CommandResult, Ros2Bridge
from ros2tui.models import ResourceEntry, ResourceKind
from ros2tui.parsing import parse_param_value, parse_topic_numeric_fields


class ResourceListItem(ListItem):
    def __init__(self, entry: ResourceEntry | None, placeholder: str | None = None) -> None:
        super().__init__(classes="resource-item")
        self.entry = entry
        if entry is None:
            self._placeholder = placeholder or ""
        else:
            self._placeholder = ""

    def compose(self) -> ComposeResult:
        if self.entry is None:
            yield Label(self._placeholder, classes="resource-placeholder")
            return
        yield Label(self.entry.title, classes="resource-title")
        if self.entry.subtitle:
            yield Label(self.entry.subtitle, classes="resource-subtitle")


class PaneResizeHandle(Static):
    def __init__(self) -> None:
        super().__init__("", id="pane-resize-handle")
        self._dragging = False

    def on_mouse_down(self, event: events.MouseDown) -> None:
        self._dragging = True
        self.capture_mouse()
        event.stop()
        self._resize_from_event(event)

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if not self._dragging:
            return
        event.stop()
        self._resize_from_event(event)

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if not self._dragging:
            return
        self._dragging = False
        self.capture_mouse(False)
        event.stop()
        self._resize_from_event(event)

    def _resize_from_event(self, event: events.MouseEvent) -> None:
        app = self.app
        shell = app.query_one("#shell", Horizontal)
        explorer = app.query_one("#explorer-pane", Vertical)
        min_width = getattr(app, "EXPLORER_MIN_WIDTH", 28)
        min_detail_width = getattr(app, "DETAIL_MIN_WIDTH", 48)
        available_width = max(shell.size.width, 1)
        max_width = max(min_width, available_width - min_detail_width - 1)
        desired_width = int(event.screen_x - shell.region.x)
        desired_width = max(min_width, min(max_width, desired_width))
        explorer.styles.width = desired_width


class Ros2TuiApp(App[None]):
    CSS_PATH = "app.tcss"
    TITLE = "ros2tui"
    SUB_TITLE = "ROS 2 Humble Inspector"
    EXPLORER_MIN_WIDTH = 28
    DETAIL_MIN_WIDTH = 48
    AUTO_REFRESH_INTERVAL = 10.0
    PARAM_AUTO_REFRESH_EVERY = 3
    FILTER_DEBOUNCE_SECONDS = 0.18
    TOPIC_STREAM_MAX_LINES = 80
    TOPIC_STREAM_MAX_CHARS = 8000
    GRAPH_WINDOW_SECONDS = 10.0
    GRAPH_SERIES_MAX_SAMPLES = 4000
    GRAPH_CHART_ROWS = 10
    GRAPH_MAX_INGEST_HZ = 12.0
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh", "Refresh"),
        Binding("/", "focus_filter", "Filter"),
        Binding("escape", "focus_active_list", "Focus list"),
        Binding("1", "show_nodes", "Nodes"),
        Binding("2", "show_topics", "Topics"),
        Binding("3", "show_services", "Services"),
        Binding("4", "show_params", "Params"),
        Binding("i", "show_info", "Info"),
        Binding("v", "show_stream", "Stream"),
        Binding("a", "show_actions", "Actions"),
        Binding("g", "show_graph", "Graph"),
        Binding("p", "toggle_stream_pause", "Pause stream"),
    ]

    def __init__(self, bridge: Ros2Bridge | None = None) -> None:
        super().__init__()
        self.bridge = bridge or Ros2Bridge()
        self.catalogs: dict[ResourceKind, list[ResourceEntry]] = {kind: [] for kind in ResourceKind}
        self.selected_entry: ResourceEntry | None = None
        self.selected_keys: dict[ResourceKind, str | None] = {kind: None for kind in ResourceKind}
        self.stream_process: asyncio.subprocess.Process | None = None
        self.stream_task: asyncio.Task[None] | None = None
        self.detail_generation = 0
        self._refresh_errors: dict[ResourceKind, str] = {}
        self._refresh_tick = 0
        self._suppress_list_selection = False
        self._filter_timer = None
        self._dirty_kinds: set[ResourceKind] = set(ResourceKind)
        self._render_signatures: dict[ResourceKind, tuple[str, tuple[tuple[str, str], ...]]] = {}
        self._stream_paused = False
        self._stream_mode: str | None = None
        self._stream_entry_key: str | None = None
        self._graph_topic_key: str | None = None
        self._graph_series_by_path: dict[str, deque[tuple[float, float]]] = {}
        self._graph_field_paths: list[str] = []
        self._graph_selected_path: str | None = None
        self._graph_selected_path_by_topic: dict[str, str] = {}
        self._suppress_graph_option_events = False
        self._graph_dirty = False
        self._last_graph_ingest_time = 0.0

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="shell"):
            with Vertical(id="explorer-pane"):
                yield Input(placeholder="Filter node/topic/service/param", id="filter-input")
                with TabbedContent(initial="nodes-tab", id="resource-tabs"):
                    with TabPane("Nodes", id="nodes-tab"):
                        yield ListView(id="node-list")
                    with TabPane("Topics", id="topics-tab"):
                        yield ListView(id="topic-list")
                    with TabPane("Services", id="services-tab"):
                        yield ListView(id="service-list")
                    with TabPane("Params", id="params-tab"):
                        yield ListView(id="param-list")
                yield Static("Refreshing ROS graph...", id="explorer-summary")
            yield PaneResizeHandle()
            with Vertical(id="detail-pane"):
                yield Static("Select a resource", id="detail-title")
                with TabbedContent(initial="info-tab", id="detail-tabs"):
                    with TabPane("Info", id="info-tab"):
                        yield Static("No resource selected.", id="detail-info")
                    with TabPane("Stream", id="stream-tab"):
                        yield Log(id="stream-log", auto_scroll=True, max_lines=600)
                    with TabPane("Actions", id="actions-tab"):
                        with Vertical(id="actions-panel"):
                            yield Static("Select a service or parameter to run an action.", id="action-hint")
                            yield Input(placeholder="Service type", id="action-type")
                            yield Input(placeholder="Parameter value", id="action-value")
                            yield TextArea("{}", id="action-body", soft_wrap=True)
                            yield Button("Run action", id="action-run", variant="primary")
                            yield Log(id="action-log", auto_scroll=True, max_lines=200)
                    with TabPane("Graph", id="graph-tab"):
                        with Horizontal(id="graph-panel"):
                            yield OptionList(id="graph-field-list")
                            with Vertical(id="graph-plot-panel"):
                                yield Static("Open Graph on a topic to inspect numeric fields.", id="graph-summary")
                                yield Static("", id="graph-chart")
        yield Footer()

    def on_mount(self) -> None:
        self._configure_action_panel(None)
        self.set_interval(self.AUTO_REFRESH_INTERVAL, self._auto_refresh)
        self.set_interval(0.5, self._tick_graph)
        self._start_refresh(force_detail=True, kinds=tuple(ResourceKind))

    async def on_unmount(self) -> None:
        await self._stop_stream()

    def action_focus_filter(self) -> None:
        self.query_one("#filter-input", Input).focus()

    def action_focus_active_list(self) -> None:
        self._focus_active_list()

    def action_refresh(self) -> None:
        self._start_refresh(force_detail=True, kinds=tuple(ResourceKind))

    def action_show_nodes(self) -> None:
        self._activate_resource_tab(ResourceKind.NODE)

    def action_show_topics(self) -> None:
        self._activate_resource_tab(ResourceKind.TOPIC)

    def action_show_services(self) -> None:
        self._activate_resource_tab(ResourceKind.SERVICE)

    def action_show_params(self) -> None:
        self._activate_resource_tab(ResourceKind.PARAM)

    def action_show_info(self) -> None:
        self._activate_detail_tab("info-tab")

    def action_show_stream(self) -> None:
        self._activate_detail_tab("stream-tab")

    def action_show_actions(self) -> None:
        self._activate_detail_tab("actions-tab")

    def action_show_graph(self) -> None:
        self._activate_detail_tab("graph-tab")
        if self.selected_entry is not None and self.selected_entry.kind is ResourceKind.TOPIC:
            self.query_one("#graph-field-list", OptionList).focus()

    def action_toggle_stream_pause(self) -> None:
        if self.selected_entry is None or self.selected_entry.kind is not ResourceKind.TOPIC:
            return
        if self.query_one("#detail-tabs", TabbedContent).active not in {"stream-tab", "graph-tab"}:
            self.query_one("#detail-tabs", TabbedContent).active = "stream-tab"
        if self._stream_paused:
            self._stream_paused = False
            self.run_worker(self._sync_stream_to_view(), exclusive=True, group="stream")
            return
        self._stream_paused = True
        self.run_worker(self._stop_stream(), exclusive=True, group="stream")

    def _auto_refresh(self) -> None:
        self._refresh_tick += 1
        kinds = {ResourceKind.NODE, ResourceKind.TOPIC, ResourceKind.SERVICE}
        kinds.add(self._active_resource_kind())
        if self.selected_entry is not None:
            kinds.add(self.selected_entry.kind)
        if self._refresh_tick % self.PARAM_AUTO_REFRESH_EVERY == 0:
            kinds.add(ResourceKind.PARAM)
        self._start_refresh(force_detail=False, kinds=tuple(kinds))

    def _tick_graph(self) -> None:
        if self.selected_entry is None or self.selected_entry.kind is not ResourceKind.TOPIC:
            return
        if self.query_one("#detail-tabs", TabbedContent).active != "graph-tab":
            return
        if self._stream_paused:
            return
        if self._prune_graph_series(time.monotonic()):
            self._graph_dirty = True
        if self._graph_dirty:
            self._render_graph()

    def _start_refresh(self, *, force_detail: bool, kinds: Sequence[ResourceKind]) -> None:
        self.run_worker(
            self._refresh_catalogs(force_detail=force_detail, kinds=kinds),
            exclusive=True,
            group="refresh",
        )

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "filter-input":
            self._schedule_filter_refresh()
        elif event.input.id in {"action-type", "action-value"}:
            self._sync_action_button_state()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if event.tabbed_content.id == "resource-tabs":
            active_kind = self._active_resource_kind()
            if active_kind in self._dirty_kinds:
                self._render_lists(kinds=(active_kind,))
            if self.selected_entry is not None and self.selected_entry.kind is active_kind:
                self._highlight_entry(self.selected_entry, activate_tab=False)
            else:
                candidate = self._preferred_entry_for_kind(active_kind)
                if candidate is not None:
                    self._select_entry(candidate, activate_tab=False)
                else:
                    self._reset_detail_tabs_for_selection()
                    self.selected_entry = None
                    self.query_one("#detail-title", Static).update(f"{active_kind.value}  no selection")
                    self.query_one("#detail-info", Static).update(
                        f"No {active_kind.value} matched the current filter."
                    )
            self._focus_active_list()
            return
        if event.tabbed_content.id == "detail-tabs":
            self.run_worker(self._sync_stream_to_view(), exclusive=True, group="stream")
            if event.tabbed_content.active == "graph-tab" and self.selected_entry is not None:
                if self.selected_entry.kind is ResourceKind.TOPIC:
                    self.query_one("#graph-field-list", OptionList).focus()
                self._render_graph()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if self._suppress_list_selection:
            return
        item = event.item
        if not isinstance(item, ResourceListItem) or item.entry is None:
            return
        self._select_entry(item.entry)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "graph-field-list" or self._suppress_graph_option_events:
            return
        self._select_graph_path_by_index(event.option_index)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "graph-field-list" or self._suppress_graph_option_events:
            return
        self._select_graph_path_by_index(event.option_index)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "action-run":
            return
        self.run_worker(self._execute_action(), exclusive=True, group="action")

    async def _refresh_catalogs(self, *, force_detail: bool, kinds: Sequence[ResourceKind]) -> None:
        current_key = self.selected_entry.key if self.selected_entry else None
        current_kind = self.selected_entry.kind if self.selected_entry else None
        catalogs, errors = await self.bridge.snapshot(kinds=kinds)
        for kind, entries in catalogs.items():
            self.catalogs[kind] = entries
        for kind in kinds:
            self._refresh_errors.pop(kind, None)
        self._refresh_errors.update(errors)
        self._render_lists(kinds=kinds)
        self._update_summary()

        candidate: ResourceEntry | None = None
        if current_kind is not None and current_key is not None:
            candidate = self._find_entry(current_kind, current_key)
        if candidate is None:
            candidate = self._first_visible_entry(preferred_kind=self._active_resource_kind())
        if candidate is not None:
            if self.selected_entry is not None and self.selected_entry.key == candidate.key:
                self.selected_entry = candidate
                self.selected_keys[candidate.kind] = candidate.key
                self._highlight_entry(candidate, activate_tab=False)
                if force_detail:
                    self._select_entry(candidate, force_reload=True, activate_tab=False)
            else:
                activate_tab = self.selected_entry is None
                self._select_entry(candidate, force_reload=force_detail, activate_tab=activate_tab)
        elif self.selected_entry is None:
            self.query_one("#detail-title", Static).update("No ROS graph resources found")
            self.query_one("#detail-info", Static).update(
                "ROS graph is empty or unavailable.\n\nStart some nodes and press `r` to refresh."
            )

    def _schedule_filter_refresh(self) -> None:
        self._dirty_kinds.update(ResourceKind)
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(self.FILTER_DEBOUNCE_SECONDS, self._apply_filter_refresh)

    def _apply_filter_refresh(self) -> None:
        self._filter_timer = None
        active_kind = self._active_resource_kind()
        self._render_lists(kinds=(active_kind,))
        if self.selected_entry is not None and self.selected_entry.kind is active_kind:
            self._highlight_entry(self.selected_entry, activate_tab=False)

    def _render_lists(self, *, kinds: Sequence[ResourceKind] | None = None) -> None:
        target_kinds = tuple(kinds or tuple(ResourceKind))
        self._suppress_list_selection = True
        try:
            for kind in target_kinds:
                self._populate_list(kind, self._filtered_entries(kind))
                self._restore_list_state(kind)
                self._dirty_kinds.discard(kind)
        finally:
            self._suppress_list_selection = False

    def _populate_list(self, kind: ResourceKind, entries: list[ResourceEntry]) -> None:
        query = self.query_one("#filter-input", Input).value.strip().lower()
        signature = (query, tuple((entry.key, entry.subtitle) for entry in entries))
        if self._render_signatures.get(kind) == signature:
            return
        self._render_signatures[kind] = signature
        list_view = self._list_view(kind)
        list_view.clear()
        if not entries:
            placeholder = f"No {kind.value}s matched"
            list_view.append(ResourceListItem(None, placeholder=placeholder))
            return
        for entry in entries:
            list_view.append(ResourceListItem(entry))

    def _filtered_entries(self, kind: ResourceKind) -> list[ResourceEntry]:
        query = self.query_one("#filter-input", Input).value.strip().lower()
        entries = self.catalogs[kind]
        if not query:
            return entries

        def matches(entry: ResourceEntry) -> bool:
            fields = [entry.title, entry.subtitle, *entry.meta.values()]
            return any(query in field.lower() for field in fields)

        return [entry for entry in entries if matches(entry)]

    def _update_summary(self) -> None:
        counts = "  ".join(f"{kind.value}:{len(self.catalogs[kind])}" for kind in ResourceKind)
        first_error = next(
            (
                f"{kind.value}: {self._refresh_errors[kind]}"
                for kind in ResourceKind
                if kind in self._refresh_errors
            ),
            None,
        )
        if first_error is not None:
            summary = f"{counts}\n{first_error}"
        else:
            summary = f"{counts}\n`r` refresh  `/` filter"
        self.query_one("#explorer-summary", Static).update(summary)

    def _find_entry(self, kind: ResourceKind, key: str) -> ResourceEntry | None:
        return next((entry for entry in self.catalogs[kind] if entry.key == key), None)

    def _first_visible_entry(self, preferred_kind: ResourceKind | None = None) -> ResourceEntry | None:
        search_order = list(ResourceKind)
        if preferred_kind is not None:
            search_order.remove(preferred_kind)
            search_order.insert(0, preferred_kind)
        for kind in search_order:
            visible_entries = self._filtered_entries(kind)
            if visible_entries:
                return visible_entries[0]
        return None

    def _preferred_entry_for_kind(self, kind: ResourceKind) -> ResourceEntry | None:
        selected_key = self.selected_keys.get(kind)
        if selected_key is not None:
            entry = self._find_entry(kind, selected_key)
            if entry is not None:
                query = self.query_one("#filter-input", Input).value.strip().lower()
                if not query:
                    return entry
                fields = [entry.title, entry.subtitle, *entry.meta.values()]
                if any(query in field.lower() for field in fields):
                    return entry
        visible_entries = self._filtered_entries(kind)
        if visible_entries:
            return visible_entries[0]
        return None

    def _list_view(self, kind: ResourceKind) -> ListView:
        list_id = {
            ResourceKind.NODE: "#node-list",
            ResourceKind.TOPIC: "#topic-list",
            ResourceKind.SERVICE: "#service-list",
            ResourceKind.PARAM: "#param-list",
        }[kind]
        return self.query_one(list_id, ListView)

    def _select_entry(
        self,
        entry: ResourceEntry,
        *,
        force_reload: bool = False,
        activate_tab: bool = True,
    ) -> None:
        if self.selected_entry == entry and not force_reload:
            self.selected_keys[entry.kind] = entry.key
            self._highlight_entry(entry, activate_tab=activate_tab)
            return
        previous_entry = self.selected_entry
        entry_changed = previous_entry is None or previous_entry.key != entry.key
        self.selected_entry = entry
        self.selected_keys[entry.kind] = entry.key
        if entry_changed and previous_entry is not None and previous_entry.kind is not entry.kind:
            self._reset_detail_tabs_for_selection()
        self.detail_generation += 1
        self._highlight_entry(entry, activate_tab=activate_tab)
        self.query_one("#detail-title", Static).update(self._detail_title(entry))
        self.run_worker(self._load_details(entry, self.detail_generation), exclusive=True, group="detail")

    def _highlight_entry(self, entry: ResourceEntry, *, activate_tab: bool) -> None:
        if activate_tab:
            tabbed = self.query_one("#resource-tabs", TabbedContent)
            tabbed.active = self._resource_tab_id(entry.kind)
        list_view = self._list_view(entry.kind)
        for index, child in enumerate(list_view.children):
            if isinstance(child, ResourceListItem) and child.entry and child.entry.key == entry.key:
                list_view.index = index
                return

    def _restore_list_state(self, kind: ResourceKind) -> None:
        selected_key = self.selected_keys.get(kind)
        if selected_key is None:
            return
        list_view = self._list_view(kind)
        for index, child in enumerate(list_view.children):
            if isinstance(child, ResourceListItem) and child.entry and child.entry.key == selected_key:
                list_view.index = index
                return

    def _active_resource_kind(self) -> ResourceKind:
        active_tab = self.query_one("#resource-tabs", TabbedContent).active
        return {
            "nodes-tab": ResourceKind.NODE,
            "topics-tab": ResourceKind.TOPIC,
            "services-tab": ResourceKind.SERVICE,
            "params-tab": ResourceKind.PARAM,
        }.get(active_tab, ResourceKind.NODE)

    def _resource_tab_id(self, kind: ResourceKind) -> str:
        return {
            ResourceKind.NODE: "nodes-tab",
            ResourceKind.TOPIC: "topics-tab",
            ResourceKind.SERVICE: "services-tab",
            ResourceKind.PARAM: "params-tab",
        }[kind]

    async def _load_details(self, entry: ResourceEntry, generation: int) -> None:
        self._prepare_graph_state(entry)
        self.query_one("#detail-info", Static).update("Loading...")

        if entry.kind is ResourceKind.NODE:
            info = await self.bridge.node_info(entry.title)
            if generation != self.detail_generation:
                return
            self.query_one("#detail-info", Static).update(self._format_result("ros2 node info", info))
            self._configure_action_panel(entry)
            await self._sync_stream_to_view()
            return

        if entry.kind is ResourceKind.TOPIC:
            info, topic_type = await asyncio.gather(
                self.bridge.topic_info(entry.title),
                self.bridge.topic_type(entry.title),
            )
            if generation != self.detail_generation:
                return
            topic_type_text = topic_type.stdout.strip() or entry.meta.get("type", "")
            if topic_type_text:
                entry.meta["type"] = topic_type_text
            info_text = self._format_result("ros2 topic info -v", info)
            if topic_type_text:
                info_text = f"Topic type\n{topic_type_text}\n\n{info_text}"
            self.query_one("#detail-info", Static).update(info_text)
            self._configure_action_panel(entry)
            await self._sync_stream_to_view()
            return

        if entry.kind is ResourceKind.SERVICE:
            info, service_type = await asyncio.gather(
                self.bridge.service_info(entry.title),
                self.bridge.service_type(entry.title),
            )
            if generation != self.detail_generation:
                return
            service_type_text = service_type.stdout.strip() or entry.meta.get("type", "")
            if service_type_text:
                entry.meta["type"] = service_type_text
            info_text = self._format_result("ros2 service info", info)
            if service_type_text:
                info_text = f"Service type\n{service_type_text}\n\n{info_text}"
            self.query_one("#detail-info", Static).update(info_text)
            self._configure_action_panel(entry)
            await self._sync_stream_to_view()
            return

        node_name = entry.meta["node"]
        value_result, describe_result = await asyncio.gather(
            self.bridge.param_get(node_name, entry.title),
            self.bridge.param_describe(node_name, entry.title),
        )
        if generation != self.detail_generation:
            return
        value_text = parse_param_value(value_result.stdout) if value_result.ok else ""
        info_text = self._format_result("ros2 param describe", describe_result)
        if value_result.combined_output:
            info_text = f"Current value\n{value_result.combined_output.strip()}\n\n{info_text}"
        self.query_one("#detail-info", Static).update(info_text)
        self._configure_action_panel(entry, current_value=value_text)
        await self._sync_stream_to_view()

    async def _sync_stream_to_view(self) -> None:
        entry = self.selected_entry
        active_detail_tab = self.query_one("#detail-tabs", TabbedContent).active
        if entry is None:
            await self._stop_stream()
            return
        if entry.kind is ResourceKind.TOPIC:
            if active_detail_tab not in {"stream-tab", "graph-tab"}:
                await self._stop_stream()
                return
        elif active_detail_tab != "stream-tab":
            await self._stop_stream()
            return
        if entry.kind is ResourceKind.TOPIC and self._stream_paused:
            await self._stop_stream()
            return
        spec = self._stream_spec_for_entry(entry)
        if spec is None:
            await self._stop_stream()
            self._update_stream_status("Streaming is available for nodes and topics.")
            return
        mode, ros2_args = spec
        if self._stream_entry_key == entry.key and self._stream_mode == mode and self.stream_task is not None:
            return
        await self._start_stream(entry, ros2_args, mode=mode)

    def _stream_spec_for_entry(self, entry: ResourceEntry) -> tuple[str, list[str]] | None:
        if entry.kind is ResourceKind.NODE:
            return ("node-log", self.bridge.node_log_stream_args(entry.title))
        if entry.kind is ResourceKind.TOPIC:
            return ("topic-latest", self.bridge.topic_echo_stream_args(entry.title))
        return None

    async def _start_stream(
        self, entry: ResourceEntry, ros2_args: list[str], *, mode: str
    ) -> None:
        await self._stop_stream()
        log = self.query_one("#stream-log", Log)
        log.clear()
        log.write_line("Starting stream...")
        try:
            process = await self.bridge.open_stream(ros2_args)
        except Exception as exc:
            log.write_line(f"[stream error] {exc}")
            return
        if self.selected_entry is None or self.selected_entry.key != entry.key:
            process.terminate()
            await process.wait()
            return
        self.stream_process = process
        self._stream_entry_key = entry.key
        self._stream_mode = mode
        self.stream_task = asyncio.create_task(self._pump_stream(entry, process, mode))

    async def _pump_stream(
        self, entry: ResourceEntry, process: asyncio.subprocess.Process, mode: str
    ) -> None:
        log = self.query_one("#stream-log", Log)
        block_lines: list[str] = []
        try:
            assert process.stdout is not None
            while True:
                raw_line = await process.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode(errors="replace").rstrip("\n")
                if line == "---":
                    self._handle_stream_block(entry, mode, block_lines)
                    block_lines = []
                    continue
                block_lines.append(line)
            if block_lines:
                self._handle_stream_block(entry, mode, block_lines)
            assert process.stderr is not None
            stderr_text = (await process.stderr.read()).decode(errors="replace").strip()
            if stderr_text:
                for line in stderr_text.splitlines():
                    log.write_line(f"[stderr] {line}")
        except asyncio.CancelledError:
            raise
        finally:
            if self.stream_process is process:
                self.stream_process = None
                self.stream_task = None
                self._stream_entry_key = None
                self._stream_mode = None

    def _handle_stream_block(self, entry: ResourceEntry, mode: str, block_lines: list[str]) -> None:
        if not block_lines:
            return
        if mode == "node-log":
            self._render_node_log_block(entry, block_lines)
            return
        if mode == "topic-latest":
            self._render_topic_block(block_lines)
            return

    def _render_node_log_block(self, entry: ResourceEntry, block_lines: list[str]) -> None:
        fields = self._parse_key_value_block(block_lines)
        logger_name = fields.get("name", "")
        if not self._matches_node_logger(entry.title, logger_name):
            return
        level = self._rosout_level_label(fields.get("level", ""))
        message = fields.get("msg", "")
        location = fields.get("function") or fields.get("file") or ""
        parts = [f"[{level}]"]
        if logger_name:
            parts.append(logger_name)
        if message:
            parts.append(message)
        line = " ".join(parts)
        if location:
            line = f"{line}  ({location})"
        self.query_one("#stream-log", Log).write_line(line)

    def _render_topic_block(self, block_lines: list[str]) -> None:
        if self.query_one("#detail-tabs", TabbedContent).active == "graph-tab":
            self._ingest_topic_graph_block(block_lines)
        log = self.query_one("#stream-log", Log)
        rendered = self._truncate_topic_block(block_lines)
        log.clear()
        for line in rendered:
            log.write_line(line)

    def _truncate_topic_block(self, block_lines: list[str]) -> list[str]:
        limited_lines = block_lines[: self.TOPIC_STREAM_MAX_LINES]
        text = "\n".join(limited_lines)
        truncated = False
        if len(block_lines) > self.TOPIC_STREAM_MAX_LINES:
            truncated = True
        if len(text) > self.TOPIC_STREAM_MAX_CHARS:
            text = text[: self.TOPIC_STREAM_MAX_CHARS].rstrip()
            truncated = True
        rendered = text.splitlines() if text else []
        if truncated:
            rendered.append("")
            rendered.append("[truncated latest message]")
        return rendered

    def _parse_key_value_block(self, block_lines: list[str]) -> dict[str, str]:
        fields: dict[str, str] = {}
        current_key: str | None = None
        for raw_line in block_lines:
            if not raw_line:
                continue
            if raw_line.startswith("  ") and current_key is not None:
                fields[current_key] = f"{fields[current_key]} {raw_line.strip()}".strip()
                continue
            if ":" not in raw_line:
                continue
            key, value = raw_line.split(":", 1)
            current_key = key.strip()
            fields[current_key] = value.strip()
        return fields

    def _matches_node_logger(self, node_name: str, logger_name: str) -> bool:
        logger_name = logger_name.strip()
        if not logger_name:
            return False
        node_leaf = node_name.rsplit("/", 1)[-1]
        node_path = node_name.strip("/")
        candidates = {node_leaf, node_path, node_name}
        return any(
            logger_name == candidate
            or logger_name.startswith(f"{candidate}.")
            or logger_name.endswith(f".{candidate}")
            for candidate in candidates
            if candidate
        )

    def _rosout_level_label(self, value: str) -> str:
        return {
            "10": "DEBUG",
            "20": "INFO",
            "30": "WARN",
            "40": "ERROR",
            "50": "FATAL",
        }.get(value.strip(), value.strip() or "LOG")

    def _reset_detail_tabs_for_selection(self) -> None:
        self._stream_paused = False
        self.query_one("#detail-tabs", TabbedContent).active = "info-tab"
        self.query_one("#stream-log", Log).clear()
        self.run_worker(self._stop_stream(), exclusive=True, group="stream")

    def _activate_resource_tab(self, kind: ResourceKind) -> None:
        self.query_one("#resource-tabs", TabbedContent).active = self._resource_tab_id(kind)
        if kind in self._dirty_kinds:
            self._render_lists(kinds=(kind,))
        self._focus_active_list()

    def _activate_detail_tab(self, tab_id: str) -> None:
        self.query_one("#detail-tabs", TabbedContent).active = tab_id

    def _focus_active_list(self) -> None:
        self._list_view(self._active_resource_kind()).focus()

    def _update_stream_status(self, message: str) -> None:
        log = self.query_one("#stream-log", Log)
        log.clear()
        log.write_line(message)

    async def _stop_stream(self) -> None:
        if self.stream_task is not None:
            self.stream_task.cancel()
            try:
                await self.stream_task
            except asyncio.CancelledError:
                pass
            self.stream_task = None
        if self.stream_process is not None and self.stream_process.returncode is None:
            self.stream_process.terminate()
            try:
                await asyncio.wait_for(self.stream_process.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                self.stream_process.kill()
                await self.stream_process.wait()
        self.stream_process = None
        self._stream_entry_key = None
        self._stream_mode = None

    def _prepare_graph_state(self, entry: ResourceEntry) -> None:
        if entry.kind is ResourceKind.TOPIC:
            if self._graph_topic_key != entry.key:
                self._graph_topic_key = entry.key
                self._graph_series_by_path = {}
                self._graph_field_paths = []
                self._graph_selected_path = self._graph_selected_path_by_topic.get(entry.key)
                self._graph_dirty = True
                self._last_graph_ingest_time = 0.0
                self._refresh_graph_field_list()
            self._render_graph()
            return
        self._graph_topic_key = None
        self._graph_series_by_path = {}
        self._graph_field_paths = []
        self._graph_selected_path = None
        self._graph_dirty = True
        self._last_graph_ingest_time = 0.0
        self._refresh_graph_field_list()
        self._render_graph()

    def _ingest_topic_graph_block(self, block_lines: list[str]) -> None:
        if self.selected_entry is None or self.selected_entry.kind is not ResourceKind.TOPIC:
            return
        now = time.monotonic()
        min_period = 1.0 / self.GRAPH_MAX_INGEST_HZ
        if now - self._last_graph_ingest_time < min_period:
            return
        self._last_graph_ingest_time = now
        numeric_fields = parse_topic_numeric_fields("\n".join(block_lines))
        if not numeric_fields:
            if not self._graph_field_paths:
                self._render_graph()
            return
        new_paths = [path for path in numeric_fields if path not in self._graph_series_by_path]
        for path in new_paths:
            self._graph_series_by_path[path] = deque(maxlen=self.GRAPH_SERIES_MAX_SAMPLES)
            self._graph_field_paths.append(path)
        for path, value in numeric_fields.items():
            self._append_graph_sample(path, value, now)
        if new_paths:
            self._graph_field_paths.sort()
            self._refresh_graph_field_list()
        if self._graph_selected_path not in self._graph_field_paths:
            self._set_graph_selected_path(self._graph_field_paths[0])
        if self.query_one("#detail-tabs", TabbedContent).active == "graph-tab":
            self._render_graph()

    def _refresh_graph_field_list(self) -> None:
        field_list = self.query_one("#graph-field-list", OptionList)
        self._suppress_graph_option_events = True
        try:
            field_list.clear_options()
            if self._graph_field_paths:
                field_list.add_options(self._graph_field_paths)
                if self._graph_selected_path in self._graph_field_paths:
                    field_list.highlighted = self._graph_field_paths.index(self._graph_selected_path)
                else:
                    field_list.highlighted = 0
            else:
                field_list.highlighted = None
        finally:
            self._suppress_graph_option_events = False

    def _select_graph_path_by_index(self, index: int) -> None:
        if index < 0 or index >= len(self._graph_field_paths):
            return
        self._set_graph_selected_path(self._graph_field_paths[index])
        self._render_graph()

    def _set_graph_selected_path(self, path: str | None) -> None:
        self._graph_selected_path = path
        if self._graph_topic_key is not None and path is not None:
            self._graph_selected_path_by_topic[self._graph_topic_key] = path
        self._graph_dirty = True

    def _render_graph(self) -> None:
        chart = self.query_one("#graph-chart", Static)
        summary = self.query_one("#graph-summary", Static)
        if self.selected_entry is None or self.selected_entry.kind is not ResourceKind.TOPIC:
            chart.update("")
            summary.update("Open Graph on a topic to inspect numeric fields.")
            self._graph_dirty = False
            return
        if not self._graph_field_paths:
            chart.update("")
            summary.update("Waiting for numeric primitive fields in topic messages.")
            self._graph_dirty = False
            return
        if self._graph_selected_path not in self._graph_field_paths:
            self._set_graph_selected_path(self._graph_field_paths[0])
            self._refresh_graph_field_list()
        assert self._graph_selected_path is not None
        self._prune_graph_series(time.monotonic())
        samples = list(self._graph_series_by_path.get(self._graph_selected_path, ()))
        if not samples:
            chart.update("")
            summary.update(f"{self._graph_selected_path}\nNo samples yet.")
            self._graph_dirty = False
            return
        values = [value for _, value in samples]
        chart.update(self._render_graph_chart(samples))
        summary.update(
            f"{self._graph_selected_path}\n"
            f"window:{self.GRAPH_WINDOW_SECONDS:.0f}s  samples:{len(samples)}  "
            f"last:{values[-1]:.4g}  min:{min(values):.4g}  max:{max(values):.4g}"
        )
        self._graph_dirty = False

    def _append_graph_sample(self, path: str, value: float, now: float) -> None:
        self._graph_series_by_path[path].append((now, value))
        self._prune_graph_series(now)
        if path == self._graph_selected_path:
            self._graph_dirty = True

    def _prune_graph_series(self, now: float) -> bool:
        cutoff = now - self.GRAPH_WINDOW_SECONDS
        pruned = False
        for series in self._graph_series_by_path.values():
            while series and series[0][0] < cutoff:
                series.popleft()
                pruned = True
        return pruned

    def _render_graph_chart(self, samples: list[tuple[float, float]]) -> str:
        chart_widget = self.query_one("#graph-chart", Static)
        width = max(chart_widget.size.width, 40)
        plot_width = max(20, width - 11)
        rows = self.GRAPH_CHART_ROWS
        latest_time = samples[-1][0]
        window_start = latest_time - self.GRAPH_WINDOW_SECONDS
        buckets: list[list[float]] = [[] for _ in range(plot_width)]
        for timestamp, value in samples:
            normalized = (timestamp - window_start) / self.GRAPH_WINDOW_SECONDS
            column = min(plot_width - 1, max(0, int(normalized * (plot_width - 1))))
            buckets[column].append(value)
        column_values: list[float | None] = [
            sum(bucket) / len(bucket) if bucket else None
            for bucket in buckets
        ]
        values = [value for value in column_values if value is not None]
        if not values:
            return ""
        min_value = min(values)
        max_value = max(values)
        if min_value == max_value:
            min_value -= 0.5
            max_value += 0.5
        span = max_value - min_value
        grid = [[" " for _ in range(plot_width)] for _ in range(rows)]
        for column, value in enumerate(column_values):
            if value is None:
                continue
            ratio = (value - min_value) / span
            row = rows - 1 - round(ratio * (rows - 1))
            grid[row][column] = "*"
        lines: list[str] = []
        for row in range(rows):
            label_value = max_value - (span * row / (rows - 1))
            axis = "+" if row == rows - 1 else "|"
            lines.append(f"{label_value:>7.3g} {axis}{''.join(grid[row])}")
        lines.append(f"{'':>8} +{'-' * plot_width}")
        lines.append(f"{'':>9}{'t-10s':<8}{'now':>{max(plot_width - 8, 3)}}")
        return "\n".join(lines)

    def _configure_action_panel(self, entry: ResourceEntry | None, *, current_value: str = "") -> None:
        hint = self.query_one("#action-hint", Static)
        type_input = self.query_one("#action-type", Input)
        value_input = self.query_one("#action-value", Input)
        body = self.query_one("#action-body", TextArea)
        button = self.query_one("#action-run", Button)
        action_log = self.query_one("#action-log", Log)

        action_log.clear()
        type_input.display = False
        value_input.display = False
        body.display = False
        button.display = False

        if entry is None:
            hint.update("Select a service or parameter to run an action.")
            button.disabled = True
            return

        if entry.kind is ResourceKind.SERVICE:
            hint.update("Edit the request body and run `ros2 service call`.")
            type_input.display = True
            body.display = True
            button.display = True
            type_input.value = entry.meta.get("type", "")
            body.text = "{}"
            button.label = "Call service"
            self._sync_action_button_state()
            return

        if entry.kind is ResourceKind.PARAM:
            node_name = entry.meta["node"]
            hint.update(f"Set `{entry.title}` on `{node_name}` with `ros2 param set`.")
            value_input.display = True
            button.display = True
            value_input.value = current_value
            button.label = "Set parameter"
            self._sync_action_button_state()
            return

        if entry.kind is ResourceKind.TOPIC:
            hint.update("Topic actions will fit here next: publish helpers, QoS presets, and richer graph decoders.")
        else:
            hint.update("Node actions will fit here next: lifecycle transitions, log-level changes, and more.")
        button.disabled = True

    def _sync_action_button_state(self) -> None:
        button = self.query_one("#action-run", Button)
        if self.selected_entry is None:
            button.disabled = True
            return
        if self.selected_entry.kind is ResourceKind.SERVICE:
            service_type = self.query_one("#action-type", Input).value.strip()
            button.disabled = not service_type
            return
        if self.selected_entry.kind is ResourceKind.PARAM:
            value = self.query_one("#action-value", Input).value.strip()
            button.disabled = not value
            return
        button.disabled = True

    async def _execute_action(self) -> None:
        entry = self.selected_entry
        if entry is None:
            return

        action_log = self.query_one("#action-log", Log)
        action_log.clear()

        if entry.kind is ResourceKind.SERVICE:
            service_type = self.query_one("#action-type", Input).value.strip()
            request_body = self.query_one("#action-body", TextArea).text.strip() or "{}"
            action_log.write_line(f"Calling {entry.title} ...")
            result = await self.bridge.call_service(entry.title, service_type, request_body)
            action_log.write_lines(self._result_lines(result))
            return

        if entry.kind is ResourceKind.PARAM:
            node_name = entry.meta["node"]
            value = self.query_one("#action-value", Input).value.strip()
            action_log.write_line(f"Setting {entry.title} on {node_name} ...")
            result = await self.bridge.set_param(node_name, entry.title, value)
            action_log.write_lines(self._result_lines(result))
            if result.ok:
                self.run_worker(self._load_details(entry, self.detail_generation), exclusive=True, group="detail")

    def _detail_title(self, entry: ResourceEntry) -> str:
        if entry.kind is ResourceKind.PARAM:
            return f"param  {entry.meta['node']} :: {entry.title}"
        return f"{entry.kind.value}  {entry.title}"

    def _format_result(self, command_name: str, result: CommandResult) -> str:
        body = result.combined_output or "(no output)"
        if result.ok:
            return f"{command_name}\n\n{body}"
        return f"{command_name}\n\nexit: {result.exit_code}\n\n{body}"

    def _result_lines(self, result: CommandResult) -> Iterable[str]:
        if result.ok:
            yield "[ok]"
        else:
            yield f"[exit {result.exit_code}]"
        body = result.combined_output or "(no output)"
        for line in body.splitlines():
            yield line


def main() -> None:
    Ros2TuiApp().run()
