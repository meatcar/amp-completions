import argparse
import json
import subprocess
from pathlib import Path

from . import flake_lock


def validate_lock_update(
    base: object,
    candidate: object,
    input_names: tuple[str, ...],
) -> tuple[str, ...]:
    base_inputs, _candidate_inputs, changed = flake_lock.compare_root_inputs(base, candidate)
    for name in input_names:
        if name not in base_inputs:
            raise ValueError(f"flake lock root has no {name} input")
    protected = changed - set(input_names)
    if protected:
        raise ValueError(f"lock changed protected inputs: {', '.join(sorted(protected))}")
    changed_inputs = tuple(name for name in input_names if name in changed)
    if not changed_inputs:
        raise ValueError("candidate has no lock changes")
    return changed_inputs


def validate_changed_files(changed_files: set[str]) -> None:
    if changed_files != {"flake.lock"}:
        names = ", ".join(sorted(changed_files)) or "none"
        raise ValueError(f"candidate must change only flake.lock, changed: {names}")


def build_pr_body(changed_inputs: tuple[str, ...]) -> str:
    inputs = "\n".join(f"- `{name}`" for name in changed_inputs)
    return (
        "## Nix flake input update\n\n"
        "Updated root inputs:\n\n"
        f"{inputs}\n\n"
        "The `llm-agents` input and its dependency closure remain unchanged.\n"
    )


def git_output(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate a non-Amp flake input update")
    parser.add_argument("--base-lock", type=Path, required=True)
    parser.add_argument("--input", action="append", dest="inputs", required=True)
    parser.add_argument("--pr-body", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()

    base_lock = json.loads(arguments.base_lock.read_text())
    candidate_lock = json.loads(Path("flake.lock").read_text())
    changed_inputs = validate_lock_update(base_lock, candidate_lock, tuple(arguments.inputs))
    validate_changed_files(set(git_output("diff", "--name-only").splitlines()))
    arguments.pr_body.write_text(build_pr_body(changed_inputs))
    with arguments.output.open("a") as output:
        output.write("update_available=true\n")
        output.write(f"changed_inputs={','.join(changed_inputs)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
