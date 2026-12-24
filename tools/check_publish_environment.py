"""Stop a release unless GitHub's ``pypi`` environment waits for the owner and allows ``main`` only.

GitHub creates a missing environment without any protection. The arguments are the owner of the
repository and the saved answers of ``/environments/pypi`` and ``/environments/pypi/deployment-branch-policies``.
"""

import json
import sys
from pathlib import Path


def problems(owner: str, environment: dict, branches: dict) -> list[str]:
    found = []
    # One listed reviewer is enough for GitHub, so nobody else may be listed.
    reviewers = [(entry.get("type"), (entry.get("reviewer") or {}).get("login"))
                 for rule in environment.get("protection_rules") or [] if rule.get("type") == "required_reviewers"
                 for entry in rule.get("reviewers") or []]
    if reviewers != [("User", owner)]:
        found.append("the owner is not the only required reviewer")
    allowed = [(rule.get("name"), rule.get("type", "branch")) for rule in branches.get("branch_policies") or []]
    if not (environment.get("deployment_branch_policy") or {}).get("custom_branch_policies") or allowed != [("main", "branch")]:
        found.append("not limited to the branch main")
    return found


if __name__ == "__main__":
    found = problems(sys.argv[1], *(json.loads(Path(path).read_text("utf-8")) for path in sys.argv[2:4]))
    if found:
        raise SystemExit(f"environment pypi: {', '.join(found)}. See docs/contributing/release.md")
