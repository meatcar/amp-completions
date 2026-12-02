import argparse
import json
import subprocess
from pathlib import Path

from . import update_policy


ALLOWED_FILES = frozenset({"amp-manifest.json", "amp.yaml", "flake.lock"})
UNATTENDED_CLASSIFICATIONS = frozenset({"compatibility-change", "safe"})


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


def lock_parts(lock: dict[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    nodes = lock.get("nodes")
    root = nodes.get(lock.get("root")) if isinstance(nodes, dict) else None
    inputs = root.get("inputs") if isinstance(root, dict) else None
    if not isinstance(inputs, dict):
        raise ValueError("flake lock has no root inputs")
    llm_agents_name = inputs.get("llm-agents")
    if not isinstance(llm_agents_name, str):
        raise ValueError("flake lock root has no llm-agents input")
    protected = {
        name: input_tree(nodes, reference) if isinstance(reference, str) else reference
        for name, reference in inputs.items()
        if name != "llm-agents"
    }
    llm_agents = nodes.get(llm_agents_name)
    if not isinstance(llm_agents, dict) or not isinstance(llm_agents.get("locked"), dict):
        raise ValueError("llm-agents lock node is malformed")
    return protected, llm_agents["locked"]


def validate_lock_update(base: object, candidate: object) -> str:
    if not isinstance(base, dict) or not isinstance(candidate, dict):
        raise ValueError("flake locks must be JSON objects")
    if {key: value for key, value in base.items() if key != "nodes"} != {
        key: value for key, value in candidate.items() if key != "nodes"
    }:
        raise ValueError("flake lock metadata changed")

    base_protected, base_locked = lock_parts(base)
    candidate_protected, candidate_locked = lock_parts(candidate)
    if base_protected.keys() != candidate_protected.keys():
        raise ValueError("flake lock root inputs changed")
    changed_inputs = sorted(
        name for name in base_protected if base_protected[name] != candidate_protected[name]
    )
    if changed_inputs:
        raise ValueError(f"lock changed outside llm-agents inputs: {', '.join(changed_inputs)}")
    if base_locked == candidate_locked:
        raise ValueError("lock changed outside llm-agents inputs: none")

    revision = candidate_locked.get("rev")
    if not isinstance(revision, str):
        raise ValueError("llm-agents lock node has no revision")
    return revision


def validate_changed_files(changed_files: set[str]) -> None:
    undeclared = changed_files - ALLOWED_FILES
    if undeclared:
        raise ValueError(f"candidate changes undeclared files: {', '.join(sorted(undeclared))}")
    if not changed_files:
        raise ValueError("candidate has no changes")


def merges_unattended(result: update_policy.PolicyResult) -> bool:
    if result.classification in UNATTENDED_CLASSIFICATIONS:
        return True
    if result.classification == "review-required":
        return False
    raise ValueError(f"unknown candidate classification: {result.classification}")


def build_pr_body(
    old_version: str,
    new_version: str,
    upstream_revision: str,
    policy_report: str,
) -> str:
    upstream_url = f"https://github.com/numtide/llm-agents.nix/commit/{upstream_revision}"
    return (
        "## Amp completion update\n\n"
        f"{old_version} → {new_version}\n\n"
        f"Upstream: [{upstream_revision[:12]}]({upstream_url})\n\n"
        f"{policy_report}"
    )


def git_output(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def count_generated_diff_lines() -> int:
    lines = 0
    for line in git_output(
        "diff", "--numstat", "--", "amp.yaml", "amp-manifest.json"
    ).splitlines():
        added, removed, _path = line.split("\t", 2)
        if not added.isdigit() or not removed.isdigit():
            raise ValueError("generated diff contains binary data")
        lines += int(added) + int(removed)
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate and describe an Amp update candidate")
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--base-manifest", type=Path, required=True)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--policy-json", type=Path, required=True)
    parser.add_argument("--policy-markdown", type=Path, required=True)
    parser.add_argument("--pr-body", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()

    base_lock = json.loads(arguments.base_lock.read_text())
    candidate_lock = json.loads(Path("flake.lock").read_text())
    upstream_revision = validate_lock_update(base_lock, candidate_lock)

    changed_files = set(git_output("diff", "--name-only").splitlines())
    validate_changed_files(changed_files)
    base_manifest = json.loads(arguments.base_manifest.read_text())
    candidate_manifest = json.loads(Path("amp-manifest.json").read_text())
    new_version = candidate_manifest.get("amp_version")
    if new_version != arguments.expected_version:
        raise ValueError(
            f"detected Amp {arguments.expected_version}, but generated {new_version}"
        )

    result = update_policy.classify_update(
        base_manifest,
        candidate_manifest,
        changed_files=changed_files,
        generated_diff_lines=count_generated_diff_lines(),
    )
    unattended = merges_unattended(result)
    policy_markdown = update_policy.render_markdown(result)
    arguments.policy_json.write_text(json.dumps(result.as_dict(), sort_keys=True) + "\n")
    arguments.policy_markdown.write_text(policy_markdown)
    old_version = base_manifest["amp_version"]
    arguments.pr_body.write_text(
        build_pr_body(old_version, new_version, upstream_revision, policy_markdown)
    )
    arguments.output.write_text(
        f"classification={result.classification}\n"
        f"unattended={str(unattended).lower()}\n"
        f"upstream_revision={upstream_revision}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
