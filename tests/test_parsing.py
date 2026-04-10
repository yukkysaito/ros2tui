from ros2tui.parsing import extract_numeric_sample, parse_numeric_scalar_text, parse_param_list, parse_param_value, parse_topic_numeric_fields, parse_typed_list


def test_parse_typed_list() -> None:
    text = "/chatter [std_msgs/msg/String]\n/clock [rosgraph_msgs/msg/Clock]\n"
    assert parse_typed_list(text) == [
        ("/chatter", "std_msgs/msg/String"),
        ("/clock", "rosgraph_msgs/msg/Clock"),
    ]


def test_parse_param_list() -> None:
    text = "/demo:\n  use_sim_time\n  rate\n/other:\n  enabled\n"
    assert parse_param_list(text) == [
        ("/demo", "rate"),
        ("/demo", "use_sim_time"),
        ("/other", "enabled"),
    ]


def test_parse_param_value() -> None:
    text = "Integer value is: 42\n"
    assert parse_param_value(text) == "42"


def test_extract_numeric_sample() -> None:
    assert extract_numeric_sample("data: 1.25") == 1.25
    assert extract_numeric_sample("value: -4e2") == -400.0
    assert extract_numeric_sample("name: chatter") is None


def test_parse_topic_numeric_fields() -> None:
    text = """
header:
  stamp:
    sec: 10
    nanosec: 20
pose:
  position:
    x: 1.5
    y: -2.0
enabled: true
covariance:
  - 1.0
  - 2.0
"""
    assert parse_topic_numeric_fields(text) == {
        "header.stamp.sec": 10.0,
        "header.stamp.nanosec": 20.0,
        "pose.position.x": 1.5,
        "pose.position.y": -2.0,
        "covariance[0]": 1.0,
        "covariance[1]": 2.0,
    }


def test_parse_numeric_scalar_text() -> None:
    assert parse_numeric_scalar_text("1.25\n") == 1.25
    assert parse_numeric_scalar_text("x: 2\n") == 2.0
    assert parse_numeric_scalar_text("flag: true\n") is None
