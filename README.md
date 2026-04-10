# ros2tui

`ros2tui` is a keyboard-first TUI for ROS 2 Humble built with `textual`.

It gives you a fast split view for:

- `node`, `topic`, `service`, `param` discovery
- `info` and live `stream` views
- `service call` and `param set`
- rolling graphs for numeric fields inside topic messages

The design goal is simple: stay inside a terminal and inspect a running ROS graph without bouncing between many `ros2` CLI commands.

## Highlights

- Split-pane explorer: resource list on the left, details on the right
- Keyboard-first workflow for field work and SSH sessions
- Mouse-resizable left pane
- `node` log streaming from `/rosout`
- `topic` live preview with a latest-message view
- Topic graphing for nested numeric fields such as `pose.position.x`
- Service call and parameter edit scaffolding built in
- Works with ROS 2 CLI, so it fits existing Humble environments

## Demo Mental Model

Left side:

- `Nodes`
- `Topics`
- `Services`
- `Params`

Right side:

- `Info`
- `Stream`
- `Actions`
- `Graph`

Typical usage:

1. Open a topic
2. Press `g`
3. Pick a numeric field path
4. Watch the last 10 seconds scroll by

## Install

### With `pipx`

```bash
pipx install git+https://github.com/yukkysaito/ros2tui.git
```

Then run:

```bash
ros2tui
```

### From a local checkout

```bash
python3 -m pip install -e .
ros2tui
```

## ROS Setup

`ros2tui` sources a ROS setup script internally before calling `ros2`.

Default:

```bash
/opt/ros/humble/setup.bash
```

Override it when you need your overlay workspace:

```bash
ROS2TUI_SETUP_SCRIPT=/path/to/your/install/setup.bash ros2tui
```

That is the recommended way when your topics use custom message types.

## Controls

### Navigation

- `1/2/3/4`: switch `Nodes / Topics / Services / Params`
- `i/v/a/g`: switch `Info / Stream / Actions / Graph`
- `/`: focus the filter box
- `esc`: return focus to the active list
- Arrow keys: move through lists and graph fields
- `Enter`: activate the current selection in list-like widgets
- `q`: quit

### Refresh and Streaming

- `r`: full refresh
- `p`: pause or resume topic streaming

### Mouse

- Drag the vertical splitter between the panes to resize the explorer

## What You Can Inspect

### Nodes

- `ros2 node info`
- `/rosout` log stream formatted as `INFO/WARN/ERROR/...`

### Topics

- `ros2 topic info -v`
- latest message preview
- numeric field selection and rolling graph view

### Services

- `ros2 service info`
- `ros2 service type`
- editable request body and direct call action

### Params

- `ros2 param get`
- `ros2 param describe`
- value editing with `ros2 param set`

## Packaging Notes

The package exposes a console entry point:

```bash
ros2tui
```

So `pipx`, `pip install`, and editable installs all work without extra wrapper scripts.

## Development

```bash
python3 -m pip install -e '.[dev]'
python3 -m compileall src tests
pytest -q
```

## Project Structure

```text
src/ros2tui/app.py       Textual app and UI state
src/ros2tui/bridge.py    Async wrapper around ROS 2 CLI
src/ros2tui/parsing.py   Resource and topic parsing helpers
src/ros2tui/app.tcss     UI styling
```

## Roadmap

- richer graph rendering
- better publish helpers for topics
- typed action forms for services and params
- history and presets for common operations

## License

Apache-2.0
