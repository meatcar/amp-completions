def input_tree(nodes: dict[str, object], name: str, trail: tuple[str, ...] = ()) -> object:
    if name in trail:
        raise ValueError(f"flake lock input cycle at {name}")
    node = nodes.get(name)
    if not isinstance(node, dict):
        raise ValueError(f"flake lock references missing node {name}")
    inputs = node.get("inputs", {})
    if not isinstance(inputs, dict):
        raise ValueError(f"flake lock node {name} has malformed inputs")
    return {
        "node": {key: value for key, value in node.items() if key != "inputs"},
        "inputs": {
            input_name: input_tree(nodes, reference, (*trail, name))
            if isinstance(reference, str)
            else {"follows": reference}
            for input_name, reference in inputs.items()
        },
    }


def root_input_trees(lock: dict[str, object]) -> dict[str, object]:
    nodes = lock.get("nodes")
    root = nodes.get(lock.get("root")) if isinstance(nodes, dict) else None
    inputs = root.get("inputs") if isinstance(root, dict) else None
    if not isinstance(inputs, dict):
        raise ValueError("flake lock has no root inputs")
    return {
        name: input_tree(nodes, reference) if isinstance(reference, str) else {"follows": reference}
        for name, reference in inputs.items()
    }


def compare_root_inputs(
    base: object, candidate: object
) -> tuple[dict[str, object], dict[str, object], set[str]]:
    if not isinstance(base, dict) or not isinstance(candidate, dict):
        raise ValueError("flake locks must be JSON objects")
    if {key: value for key, value in base.items() if key != "nodes"} != {
        key: value for key, value in candidate.items() if key != "nodes"
    }:
        raise ValueError("flake lock metadata changed")
    base_inputs = root_input_trees(base)
    candidate_inputs = root_input_trees(candidate)
    if base_inputs.keys() != candidate_inputs.keys():
        raise ValueError("flake lock root inputs changed")
    changed = {name for name in base_inputs if base_inputs[name] != candidate_inputs[name]}
    return base_inputs, candidate_inputs, changed
