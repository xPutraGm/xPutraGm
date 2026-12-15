#!/usr/bin/env python3
"""Generate GitHub stats/language cards for a profile README.

Unlike the public hosted card services this one runs with a token that belongs
to the profile owner, so private repositories and private contributions are
counted. Output is plain SVG, committed by the workflow that calls it.

    GITHUB_TOKEN=xxx python scripts/profile_cards.py
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.request
from pathlib import Path

API = "https://api.github.com"
USER_AGENT = "xputragm-profile-cards"

BG = "#0D1117"
BORDER = "#30363D"
TITLE = "#58A6FF"
TEXT = "#C3D1D9"
MUTED = "#8B949E"
GRID = "#21262D"


# --------------------------------------------------------------------------- #
# GitHub


def _request(url: str, token: str, data: dict | None = None) -> dict:
    req = urllib.request.Request(url, method="POST" if data is not None else "GET")
    req.add_header("Authorization", "bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", USER_AGENT)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, body, timeout=120) as resp:
        return json.loads(resp.read())


def gql(token: str, query: str, variables: dict | None = None) -> dict:
    payload = _request(API + "/graphql", token, {"query": query, "variables": variables or {}})
    if payload.get("errors"):
        raise SystemExit("graphql error: " + json.dumps(payload["errors"])[:800])
    return payload["data"]


def fetch_profile(token: str) -> dict:
    data = gql(
        token,
        """
        query {
          viewer {
            login
            followers { totalCount }
            pullRequests(first: 1) { totalCount }
            issues(first: 1) { totalCount }
            contributionsCollection {
              contributionYears
              contributionCalendar {
                weeks { contributionDays { date contributionCount } }
              }
            }
          }
        }
        """,
    )["viewer"]

    calendar = [
        (dt.date.fromisoformat(day["date"]), day["contributionCount"])
        for week in data["contributionsCollection"]["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
    ]

    years = sorted(data["contributionsCollection"]["contributionYears"])
    fields = []
    for year in years:
        fields.append(
            f' y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z", '
            f'to: "{year}-12-31T23:59:59Z") {{ contributionCalendar {{ totalContributions }} '
            f"totalCommitContributions restrictedContributionsCount }}"
        )
    yearly = gql(token, "query { viewer {" + "".join(fields) + "} }")["viewer"]

    commits = contributions = private = 0
    for year in years:
        cell = yearly[f"y{year}"]
        commits += cell["totalCommitContributions"]
        contributions += cell["contributionCalendar"]["totalContributions"]
        private += cell["restrictedContributionsCount"]

    repos: list[dict] = []
    cursor = None
    while True:
        page = gql(
            token,
            """
            query($cursor: String) {
              viewer {
                repositories(first: 100, after: $cursor, ownerAffiliations: [OWNER], isFork: false) {
                  pageInfo { hasNextPage endCursor }
                  nodes {
                    name
                    isPrivate
                    stargazerCount
                    defaultBranchRef { target { ... on Commit { history { totalCount } } } }
                    languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                      edges { size node { name color } }
                    }
                  }
                }
              }
            }
            """,
            {"cursor": cursor},
        )["viewer"]["repositories"]
        repos.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]

    repo_commits = sum(
        repo["defaultBranchRef"]["target"]["history"]["totalCount"]
        for repo in repos
        if repo.get("defaultBranchRef") and repo["defaultBranchRef"].get("target")
    )

    languages: dict[str, dict] = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            entry = languages.setdefault(name, {"bytes": 0, "color": edge["node"]["color"]})
            entry["bytes"] += edge["size"]
            if not entry["color"]:
                entry["color"] = edge["node"]["color"]

    return {
        "login": data["login"],
        "followers": data["followers"]["totalCount"],
        "pull_requests": data["pullRequests"]["totalCount"],
        "issues": data["issues"]["totalCount"],
        "commits": commits,
        "repo_commits": repo_commits,
        "contributions": contributions,
        "private_contributions": private,
        "repos": len(repos),
        "private_repos": sum(1 for r in repos if r["isPrivate"]),
        "stars": sum(r["stargazerCount"] for r in repos),
        "languages": languages,
        "recent": calendar[-30:],
    }


# --------------------------------------------------------------------------- #
# SVG


def esc(value: str) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def card_shell(title: str, subtitle: str, body: str, height: int = 195) -> str:
    return f"""<svg width="495" height="{height}" viewBox="0 0 495 {height}" fill="none"
     xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="title desc">
  <title id="title">{esc(title)}</title>
  <desc id="desc">{esc(subtitle)}</desc>
  <style>
    text {{ font-family: 'Segoe UI', Ubuntu, 'Helvetica Neue', sans-serif; }}
    .label {{ fill: {MUTED}; font-size: 12px; }}
    .value {{ fill: {TEXT}; font-size: 13px; font-weight: 600; }}
    .name {{ fill: {TEXT}; font-size: 12px; }}
    .pct {{ fill: {MUTED}; font-size: 12px; }}
  </style>
  <rect x="0.5" y="0.5" width="494" height="{height - 1}" rx="6" fill="{BG}" stroke="{BORDER}" />
  <text x="25" y="34" fill="{TITLE}" font-size="18" font-weight="600">{esc(title)}</text>
  <text x="25" y="52" fill="{MUTED}" font-size="11">{esc(subtitle)}</text>
  {body}
</svg>
"""


def stats_svg(profile: dict) -> str:
    metrics = [
        ("Commits in my repos", profile["repo_commits"]),
        ("Contributions", profile["contributions"]),
        ("Private contributions", profile["private_contributions"]),
        ("Public contributions", profile["contributions"] - profile["private_contributions"]),
        ("Pull requests", profile["pull_requests"]),
        ("Issues opened", profile["issues"]),
        ("Stars earned", profile["stars"]),
        ("Repositories", profile["repos"]),
    ]
    rows = []
    for index, (label, value) in enumerate(metrics):
        col = index % 2
        row = index // 2
        x = 25 + col * 232
        y = 84 + row * 27
        rows.append(f'<circle cx="{x + 4}" cy="{y - 4}" r="3" fill="{TITLE}" fill-opacity="0.55" />')
        rows.append(f'<text class="label" x="{x + 14}" y="{y}">{esc(label)}</text>')
        rows.append(f'<text class="value" x="{x + 212}" y="{y}" text-anchor="end">{value:,}</text>')
    subtitle = f"{profile['repos']} repos ({profile['private_repos']} private) | private activity included"
    return card_shell("GitHub Stats", subtitle, "\n  ".join(rows), height=195)


def languages_svg(profile: dict) -> str:
    languages = sorted(profile["languages"].items(), key=lambda kv: kv[1]["bytes"], reverse=True)[:6]
    total = sum(entry["bytes"] for _, entry in languages) or 1
    top_total = sum(entry["bytes"] for entry in profile["languages"].values()) or 1

    rows = []
    for index, (name, entry) in enumerate(languages):
        pct = entry["bytes"] / top_total * 100
        y = 80 + index * 19
        width = max(3, round(entry["bytes"] / top_total * 330))
        color = entry["color"] or MUTED
        rows.append(
            f'<text class="name" x="25" y="{y}">{esc(name)}</text>'
            f'<text class="pct" x="470" y="{y}" text-anchor="end">{pct:.1f}%</text>'
            f'<rect x="25" y="{y + 5}" width="330" height="6" rx="3" fill="{GRID}" />'
            f'<rect x="25" y="{y + 5}" width="{width}" height="6" rx="3" fill="{color}" />'
        )
    subtitle = f"{profile['repos']} repos ({profile['private_repos']} private) | bytes per language"
    return card_shell("Most Used Languages", subtitle, "\n  ".join(rows), height=195)


def activity_svg(profile: dict) -> str:
    days = profile["recent"]
    counts = [count for _, count in days]
    total = sum(counts)
    active = sum(1 for count in counts if count)
    peak = max(counts) or 1

    left, right = 25, 470
    baseline, top = 150, 76
    step = (right - left) / max(1, len(counts) - 1)
    points = [
        (left + index * step, baseline - (count / peak) * (baseline - top))
        for index, count in enumerate(counts)
    ]
    line = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    area = "M " + f"{left},{baseline} L " + " L ".join(
        f"{x:.1f},{y:.1f}" for x, y in points
    ) + f" L {right},{baseline} Z"

    body = f"""<defs>
    <linearGradient id="fill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{TITLE}" stop-opacity="0.35" />
      <stop offset="100%" stop-color="{TITLE}" stop-opacity="0" />
    </linearGradient>
  </defs>
  <path d="{area}" fill="url(#fill)" />
  <path d="{line}" fill="none" stroke="{TITLE}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" />
  <text class="pct" x="{left}" y="176">{days[0][0].strftime('%d %b') if days else ''}</text>
  <text class="pct" x="{right}" y="176" text-anchor="end">{days[-1][0].strftime('%d %b') if days else ''}</text>
  <text class="value" x="{left}" y="190">{total:,} contributions</text>
  <text class="pct" x="{right}" y="190" text-anchor="end">{active} active days</text>"""

    subtitle = "last 30 days | private activity included"
    return card_shell("Recent Activity", subtitle, body, height=195)


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise SystemExit("GITHUB_TOKEN is not set")
    username = os.environ.get("USERNAME") or os.environ.get("GITHUB_REPOSITORY_OWNER") or ""
    out = Path(os.environ.get("OUT_DIR", "cards"))

    profile = fetch_profile(token)
    if username and profile["login"].lower() != username.lower():
        raise SystemExit(f"token belongs to {profile['login']}, not {username}")

    out.mkdir(parents=True, exist_ok=True)
    (out / "github-stats.svg").write_text(stats_svg(profile), encoding="utf-8")
    (out / "top-languages.svg").write_text(languages_svg(profile), encoding="utf-8")
    (out / "recent-activity.svg").write_text(activity_svg(profile), encoding="utf-8")

    print(
        f"{profile['login']}: {profile['repo_commits']} commits in owned repos, "
        f"{profile['contributions']} contributions ({profile['private_contributions']} private), "
        f"{profile['repos']} repos ({profile['private_repos']} private), {profile['stars']} stars"
    )
    print("languages:", ", ".join(name for name, _ in sorted(profile["languages"].items(), key=lambda kv: kv[1]["bytes"], reverse=True)[:6]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
