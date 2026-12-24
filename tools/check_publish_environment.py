"""Stop a release unless GitHub's ``pypi`` environment waits for a person and allows ``main`` only.

GitHub creates a missing environment without any protection. The arguments are the saved answers
of ``/environments/pypi`` and ``/environments/pypi/deployment-branch-policies``.
"""

import json
import sys
from pathlib import Path


def problems(environment: dict, branches: dict) -> list[str]:
    found = []
    if not any(rule.get("type") == "required_reviewers" and rule.get("reviewers")
               for rule in environment.get("protection_rules") or []):
        found.append("no required reviewer")
    allowed = [(rule.get("name"), rule.get("type", "branch")) for rule in branches.get("branch_policies") or []]
    if not (environment.get("deployment_branch_policy") or {}).get("custom_branch_policies") or allowed != [("main", "branch")]:
        found.append("not limited to the branch main")
    return found


if __name__ == "__main__":
    found = problems(*(json.loads(Path(path).read_text("utf-8")) for path in sys.argv[1:3]))
    if found:
        raise SystemExit(f"environment pypi: {', '.join(found)}. See docs/contributing/release.md")
