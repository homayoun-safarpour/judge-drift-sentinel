"""Validate the routing fields of a captured check/history CLI receipt."""
import json
import sys
from pathlib import Path

VERDICTS = {0: "STABLE", 2: "JUDGE_DRIFT", 3: "SYSTEM_CHANGE"}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_constant(token):
    raise ValueError(f"invalid JSON constant {token}")


def validate(mode, code, path):
    with Path(path).open(encoding="utf-8") as file:
        data = json.load(file, object_pairs_hook=unique_object, parse_constant=reject_constant)
    if type(data) is not dict or type(data.get("exit_code")) is not int:
        raise ValueError("missing integer exit_code")
    if data["exit_code"] != code or code not in VERDICTS:
        raise ValueError("receipt exit does not match comparator process")
    if mode == "check":
        if data.get("verdict") != VERDICTS[code] or "steps" in data or "slow_decay" in data:
            raise ValueError("invalid check verdict")
    elif mode == "history":
        steps = data.get("steps")
        slow_decay = data.get("slow_decay")
        if (
            type(steps) is not list or not steps or type(slow_decay) is not bool
            or "verdict" in data
        ):
            raise ValueError("invalid history envelope")
        labels = []
        for step in steps:
            if type(step) is not dict or step.get("verdict") not in VERDICTS.values():
                raise ValueError("invalid history step verdict")
            labels.append(step["verdict"])
        if slow_decay or "JUDGE_DRIFT" in labels:
            expected = 2
        else:
            expected = 3 if "SYSTEM_CHANGE" in labels else 0
        if expected != code:
            raise ValueError("conflicting history outcome")
    else:
        raise ValueError("unsupported mode")
    return VERDICTS[code]


if __name__ == "__main__":
    try:
        print(validate(sys.argv[1], int(sys.argv[2]), sys.argv[3]))
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        print(f"invalid sentinel receipt: {exc}", file=sys.stderr)
        sys.exit(1)
