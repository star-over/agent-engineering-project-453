import asyncio
import json
import os
import re
import time
from typing import Any
from urllib.parse import quote

import httpx

from incident_agent.events import to_json
from incident_agent.process import run_process

REPOSITORY = re.compile(r"^[\w.-]+/[\w.-]+$")
FAILED = ("failure", "cancelled", "timed_out", "action_required", "startup_failure")


class GithubError(Exception):
    pass


def marker(key: str) -> str:
    return f"<!-- incident-agent:{key} -->"


def issue_body(report: dict[str, Any]) -> str:
    facts = "\n".join(f"- {fact['claim']}\n  {', '.join(fact['refs'])}" for fact in report["facts"])
    hypotheses = "\n\n".join(
        f"{item['claim']}\nПроверка: {item['check']}\n{', '.join(item['refs'])}" for item in report["hypotheses"]
    )
    questions = "\n".join(report["questions"])
    return f"{marker(report['incidentKey'])}\n\n{facts}\n\n{hypotheses}\n\n{questions}\n\n{report['action']}"


class Github:
    """Publishes issues and PRs, reconciling with GitHub after a lost response."""

    def __init__(self, options: dict[str, Any]) -> None:
        repository = options.get("repository")
        if (
            not isinstance(repository, str)
            or not REPOSITORY.match(repository)
            or repository.lower() == "hexlet-components/incident-lab"
        ):
            raise GithubError("GITHUB_TARGET_DENIED")
        self.options = options
        self.repository = repository
        self.base = options.get("apiBase") or "https://api.github.com"
        # A test double address never receives the real token.
        self.auth: str | None = options.get("token") or (
            None if options.get("apiBase") else os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        )

    async def request(self, method: str, path: str, body: object | None = None, missing: bool = False) -> Any:
        if not self.auth and not self.options.get("apiBase"):
            result = await run_process("gh", ["auth", "token"], cwd=os.getcwd())
            if result.code:
                raise GithubError("GITHUB_TOKEN_REQUIRED")
            self.auth = result.stdout.strip()
        headers = {"accept": "application/vnd.github+json", "content-type": "application/json"}
        if self.auth:
            headers["authorization"] = f"Bearer {self.auth}"
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.request(
                method,
                f"{self.base}/repos/{self.repository}{path}",
                headers=headers,
                content=to_json(body) if body is not None else None,
            )
        if missing and response.status_code == 404:
            return None
        if not response.is_success:
            raise GithubError(f"GITHUB_HTTP_{response.status_code}")
        return response.json()

    async def find_issue(self, key: str) -> dict[str, Any] | None:
        for page in range(1, 11):
            issues = await self.request("GET", f"/issues?state=all&per_page=100&page={page}")
            for item in issues:
                if not item.get("pull_request") and marker(key) in str(item.get("body")):
                    return dict(item)
            if len(issues) < 100:
                return None
        raise GithubError("ISSUE_SEARCH_LIMIT")

    async def issue(self, report: dict[str, Any]) -> dict[str, Any]:
        issue = await self.find_issue(report["incidentKey"])
        if not issue:
            try:
                issue = await self.request("POST", "/issues", {"title": report["title"], "body": issue_body(report)})
            except GithubError, httpx.HTTPError:
                issue = await self.find_issue(report["incidentKey"])
                if not issue:
                    raise
        return {"issueUrl": issue["html_url"], "issueNumber": issue["number"]}

    async def open_pulls(self, branch: str) -> list[dict[str, Any]]:
        owner = self.repository.split("/")[0]
        head = quote(f"{owner}:{branch}", safe="")
        return list(
            await self.request("GET", f"/pulls?state=open&head={head}&base={self.options.get('base') or 'main'}")
        )

    async def pull_request(
        self, report: dict[str, Any], publication: dict[str, Any], details: dict[str, Any]
    ) -> dict[str, Any]:
        branch = f"fix/incident-{report['incidentKey']}"
        summary = re.sub(r"[\r\n]+", " ", report["title"].lower())[:80]
        title = f"fix(incident): {re.sub(r'[.\s]+$', '', summary)}"
        base_commit = await self.request("GET", f"/git/commits/{details['baseSha']}")
        tree = await self.request(
            "POST",
            "/git/trees",
            {
                "base_tree": base_commit["tree"]["sha"],
                "tree": [
                    {"path": path, "mode": "100644", "type": "blob", "content": content}
                    for path, content in details["changedFiles"].items()
                ],
            },
        )
        if tree["sha"] != details["treeSha"]:
            raise GithubError("PUBLISHED_TREE_MISMATCH")
        ref = await self.request("GET", f"/git/ref/heads/{branch}", missing=True)
        commit = await self.request("GET", f"/git/commits/{ref['object']['sha']}") if ref else None
        if not commit or commit["tree"]["sha"] != tree["sha"]:
            parent = ref["object"]["sha"] if ref else details["baseSha"]
            commit = await self.request(
                "POST", "/git/commits", {"message": title, "tree": tree["sha"], "parents": [parent]}
            )
            if ref:
                await self.request("PATCH", f"/git/refs/heads/{branch}", {"sha": commit["sha"], "force": False})
            else:
                try:
                    await self.request("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
                except GithubError, httpx.HTTPError:
                    ref = await self.request("GET", f"/git/ref/heads/{branch}", missing=True)
                    if not ref or ref["object"]["sha"] != commit["sha"]:
                        raise
        changed = ", ".join(details["changedFiles"])
        body = (
            f"Closes #{publication['issueNumber']}\n\n{report['action']}\n\nПроверено дерево {tree['sha']}.\n\n"
            f"```json\n{json.dumps(details['checks'], ensure_ascii=False, indent=2)}\n```"
            f"\n\n## Риски\n\nИзменены файлы {changed}. Проверьте влияние на связанные пользовательские сценарии "
            "перед применением.\n\n## Границы проверки\n\nВыше сохранены результаты выполненных проверок. "
            "Проверка локального кандидата не подтверждает работу в продакшене и сохранность данных при откате."
            "\n\n## Как отменить изменение\n\nДо применения закройте PR. После применения в локальном окружении "
            f"запустите прежний SHA {details['baseSha']} с соответствующим RELEASE и повторите нагрузку. "
            "Эта версия содержит исходный дефект. Возврат кода не отменяет изменения данных; перед откатом "
            "оцените их отдельно. Решение о запуске прежней версии принимает человек."
        )
        pulls = await self.open_pulls(branch)
        pull = pulls[0] if pulls else None
        if not pull:
            try:
                pull = await self.request(
                    "POST",
                    "/pulls",
                    {"title": title, "body": body, "head": branch, "base": self.options.get("base") or "main"},
                )
            except GithubError, httpx.HTTPError:
                recovered = await self.open_pulls(branch)
                if not recovered:
                    raise
                pull = recovered[0]
        if pull["body"] != body:
            await self.request("PATCH", f"/pulls/{pull['number']}", {"title": title, "body": body})
        return {
            **publication,
            "prUrl": pull["html_url"],
            "prNumber": pull["number"],
            "commitSha": commit["sha"],
            "treeSha": tree["sha"],
            "branch": branch,
        }

    async def ci(self, commit_sha: str) -> dict[str, Any]:
        deadline = time.monotonic() + (self.options.get("ciTimeoutMs") or 300000) / 1000
        ci_url: str | None = None
        while time.monotonic() <= deadline:
            result = await self.request("GET", f"/commits/{commit_sha}/check-runs")
            runs = result.get("check_runs") or []
            core = next((run for run in runs if run.get("name") == "check"), None)
            title_check = next((run for run in runs if run.get("name") == "lint"), None)
            if core:
                ci_url = core.get("details_url") or core.get("html_url") or ci_url
            if any(run.get("conclusion") in FAILED for run in runs):
                return with_url({"ciStatus": "failure"}, ci_url)
            all_completed = bool(runs) and all(run.get("status") == "completed" for run in runs)
            lint_ok = title_check is None or title_check.get("conclusion") == "success"
            if (core or {}).get("conclusion") == "success" and lint_ok and all_completed:
                return with_url({"ciStatus": "success"}, ci_url)
            await asyncio.sleep(min(3.0, max(0.0, deadline - time.monotonic())))
        return with_url({"ciStatus": "pending"}, ci_url)


def with_url(status: dict[str, Any], url: str | None) -> dict[str, Any]:
    return {**status, "ciUrl": url} if url else status
