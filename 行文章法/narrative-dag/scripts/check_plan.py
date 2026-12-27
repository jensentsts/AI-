#!/usr/bin/env python3
"""Check a narrative dependency graph, then replay the proposed reading order."""

import argparse
import json
import sys
from graphlib import CycleError, TopologicalSorter
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"JSON 键重复，后一个值会覆盖前一个值 [{key}]")
        result[key] = value
    return result


def record(value, where, fields=None):
    require(isinstance(value, dict), f"{where} 应为 JSON 对象")
    if fields is not None:
        extra = value.keys() - set(fields.split())
        require(not extra, f"{where} 有未知字段 {sorted(extra)}")
    return value


def text(value, where):
    require(isinstance(value, str) and value.strip(), f"{where} 需要非空文本")
    return value


def ids(value, where, valid):
    require(isinstance(value, list), f"{where} 应是 ID 数组")
    for key in value:
        text(key, where)
        require(key in valid, f"{where} 引用了未登记的 ID {key}")
    require(len(value) == len(set(value)), f"{where} 中的 ID 重复")
    return set(value)


def ancestors(keys, graph):
    """Include each requested node and all of its prerequisites."""
    pending, result = list(keys), set()
    while pending:
        key = pending.pop()
        if key not in result:
            result.add(key)
            pending.extend(graph[key])
    return result


def check_graph(plan):
    record(plan, "计划", "audience k0 nodes targets objects max_depth steps")
    text(plan.get("audience"), "audience")
    seen = set()
    for field in ("k0", "nodes", "objects"):
        entries = record(plan.get(field), field)
        require(entries, f"{field} 不能为空")
        for key in entries:
            text(key, field)
            require(key == key.strip() and key not in seen, f"ID 重复或首尾有空格 [{key}]")
            seen.add(key)

    knowledge = plan["k0"].keys() | plan["nodes"].keys()
    graph = {}
    for key, root in plan["k0"].items():
        record(root, key, "text test")
        text(root.get("text"), f"{key}.text")
        text(root.get("test"), f"{key}.test 先验判断")
        graph[key] = []
    for key, node in plan["nodes"].items():
        record(node, key, "text needs")
        text(node.get("text"), f"{key}.text")
        require(ids(node.get("needs"), f"{key}.needs", knowledge),
                f"{key} 零入度却不在 K0，补前置或核实受众先验")
        graph[key] = node["needs"]

    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        raise ValueError("知识依赖成环 " + " → ".join(error.args[1])) from None

    targets = ids(plan.get("targets"), "targets", plan["nodes"])
    require(targets, "请指定要讲清的目标节点")
    for key, obj in plan["objects"].items():
        record(obj, key, "name initial needs")
        text(obj.get("name"), f"{key}.name")
        text(obj.get("initial"), f"{key}.initial")
        targets.update(ids(obj.get("needs", []), f"{key}.needs", knowledge))
    unused = knowledge - ancestors(targets, graph)
    require(not unused, f"以下知识与目标和对象均无依赖路径 {sorted(unused)}")
    return graph, order


def replay(plan, graph):
    steps = plan.get("steps")
    require(isinstance(steps, list) and steps, "缺少 steps 排程，单独验图请用 --graph-only")
    limit = plan.get("max_depth", 1)
    require(type(limit) is int and limit >= 0, "max_depth 应为非负整数")
    objects = plan["objects"]
    states = {key: obj["initial"] for key, obj in objects.items()}
    known, appeared, positions = set(plan["k0"]), set(), set()
    previous, focus, stack, order = set(), None, [], []

    for index, step in enumerate(steps, 1):
        record(step, f"第 {index} 步", "at uses teach on focus op changes bridge enter resume")
        at = text(step.get("at"), f"第 {index} 步的 at")
        require(at not in positions, f"位置重复 [{at}]")
        positions.add(at)
        text(step.get("op"), f"{at}.op 阐述手段")
        uses = ids(step.get("uses", []), f"{at}.uses", graph)
        require(uses <= known, f"{at} 提前调用 {sorted(uses - known)}")
        on = ids(step.get("on", []), f"{at}.on", objects)
        appeared.update(on)
        for obj in sorted(on):
            missing = set(objects[obj].get("needs", [])) - known
            require(not missing, f"{at} 对象 {obj} 出场前缺 {sorted(missing)}")

        active = uses | on
        if "teach" in step:
            key = text(step["teach"], f"{at}.teach")
            require(key in plan["nodes"], f"{at} 未登记的新知识 {key}")
            require(key not in known, f"{at} 重复解锁 {key}，回顾请用 uses")
            missing = set(graph[key]) - known
            require(not missing, f"{at} 解锁 {key} 前缺 {sorted(missing)}")
            active.add(key)
        next_focus = text(step.get("focus"), f"{at}.focus")
        require(next_focus in active, f"{at} 焦点 {next_focus} 未在活跃集中")
        if "bridge" in step:
            text(step["bridge"], f"{at}.bridge")
        require(not previous or previous & active or "bridge" in step,
                f"{at} 与上一步无交集，请补过渡，必要的切场用 bridge 说明")

        require(not ("enter" in step and "resume" in step), f"{at} 不能同时入栈和出栈")
        if "enter" in step:
            goal = text(step["enter"], f"{at}.enter")
            require(focus is not None, f"{at} 尚无主线可挂起")
            require(len(stack) < limit, f"{at} 插叙超过深度 {limit}")
            require(goal in plan["nodes"] and goal not in known, f"{at} 插叙应补未解锁节点 {goal}")
            if stack:
                parent, _, allowed = stack[-1]
                require(goal != parent and goal in allowed, f"{at} 插叙 {goal} 偏离上层目标 {parent}")
            stack.append((goal, focus, ancestors([goal], graph)))
        if "resume" in step:
            goal = text(step["resume"], f"{at}.resume")
            require(stack and stack[-1][0] == goal, f"{at} 出栈顺序不符 {goal}")
            _, anchor, _ = stack.pop()
            require(goal in uses, f"{at} 回主线时未使用插叙结果 {goal}")
            require(anchor in active, f"{at} 回主线时丢失原焦点 {anchor}")

        changes = record(step.get("changes", {}), f"{at}.changes")
        for obj, change in changes.items():
            where = f"{at} 对象 {obj}"
            require(obj in on, f"{where} 未在场却改变了状态")
            record(change, where, "from cause via to")
            for field in ("from", "cause", "via", "to"):
                text(change.get(field), f"{where}.{field}")
            require(change["from"] == states[obj], f"{where} 起态应为「{states[obj]}」")
            states[obj] = change["to"]

        if "teach" in step:
            key = step["teach"]
            if stack:
                goal, _, allowed = stack[-1]
                require(key in allowed, f"{at} 讲解 {key} 偏离插叙目标 {goal}")
            known.add(key)
            order.append(key)
        previous, focus = active, next_focus

    if stack:
        raise ValueError(f"插叙未返回主线 {[frame[0] for frame in stack]}")
    require(known == graph.keys(), f"知识未排入正文 {sorted(graph.keys() - known)}")
    require(appeared == objects.keys(), f"对象从未出场 {sorted(objects.keys() - appeared)}")
    return order, states


def main():
    parser = argparse.ArgumentParser(description="核对知识 DAG、段落次序、状态与焦点交接")
    parser.add_argument("plan", type=Path, help="UTF-8 JSON 文件")
    parser.add_argument("--graph-only", action="store_true", help="排程前只核对知识图和对象清单")
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
        graph, order = check_graph(plan)
        print("验图通过。一种拓扑序为 " + "、".join(order))
        if not args.graph_only:
            scheduled, states = replay(plan, graph)
            print(f"排程通过，共 {len(plan['steps'])} 步。实际解锁序为 " + "、".join(scheduled))
            print("对象末态", json.dumps(states, ensure_ascii=False))
    except (OSError, ValueError) as error:
        print(f"未通过 | {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
