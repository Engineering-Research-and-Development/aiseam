"""Build the roadmap section of README.md from docs/roadmap.yml.

    python scripts/build_roadmap.py           # rewrite the generated block
    python scripts/build_roadmap.py --check   # exit 1 if the block is out of date (for CI)

README.md holds one block between the markers <!-- roadmap:start --> and <!-- roadmap:end -->;
everything outside the markers is left alone. The website (site/) reads docs/roadmap.yml directly.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "roadmap.yml"
README = ROOT / "README.md"
WEBSITE_PAGE = "docs/roadmap/"  # path of the roadmap page on the website
PAGE_SOURCE = "site/src/content/docs/docs/roadmap.mdx"  # link used while the README has no Website badge

START, END = "<!-- roadmap:start -->", "<!-- roadmap:end -->"
NOTE = "<!-- Generated from docs/roadmap.yml by scripts/build_roadmap.py: edit that file, then run the script. -->"


def load() -> dict:
    data = yaml.safe_load(SOURCE.read_text(encoding="utf-8"))
    # Statuses from the most to the least validated: V3, V2, V1, V0, then the other statuses.
    data["order"] = [lv["id"] for lv in reversed(data["levels"])] + [st["id"] for st in data["statuses"]]
    data["status"] = {x["id"]: x for x in data["levels"] + data["statuses"]}
    milestones = {m["id"] for m in data["milestones"]}
    for area in data["areas"]:
        for f in area["features"]:
            if f["level"] not in data["status"]:
                raise SystemExit(f"{f['id']}: unknown status {f['level']!r}")
            if f["next"] not in milestones:
                raise SystemExit(f"{f['id']}: unknown milestone {f['next']!r}")
    return data


def is_level(data: dict, key: str) -> bool:
    return any(lv["id"] == key for lv in data["levels"])


def label(data: dict, key: str) -> str:
    name = data["status"][key]["name"]
    return f"{key} · {name}" if is_level(data, key) else name


def count_phrase(data: dict, features: list[dict]) -> str:
    c = Counter(f["level"] for f in features)
    return ", ".join(f"{c[k]} at {label(data, k)}" if is_level(data, k) else f"{c[k]} {label(data, k).lower()}"
                     for k in data["order"] if c[k])


def cell(text) -> str:
    return str(text).strip().replace("|", "\\|").replace("\n", " ")


def build_markdown(data: dict) -> str:
    feats = [f for area in data["areas"] for f in area["features"]]
    validated = any(f["level"] in ("V2", "V3") for f in feats)
    out = [NOTE, "", data["intro"].strip(), "",
           f"**Where it stands:** {len(feats)} features: {count_phrase(data, feats)}."
           + ("" if validated else " None is validated against real products or on a real plant yet."),
           "", "| Status | Meaning |", "|---|---|"]
    for key in data["order"]:
        st = data["status"][key]
        name = f"**{key}** {st['name']}" if is_level(data, key) else f"**{st['name']}**"
        out.append(f"| {name} | {cell(st['description'])} |")

    out += ["", "### Milestones", "", "| Milestone | Version | Goal |", "|---|---|---|"]
    for m in data["milestones"]:
        title = f"**{m['id']}** {m['title']}" + (" *(current)*" if m.get("current") else "")
        out.append(f"| {title} | {m['version']} | {cell(m['goal'])} |")

    out += ["", "<details>", "<summary><b>What each milestone contains</b></summary>", ""]
    for m in data["milestones"]:
        out += [f"#### {m['id']} · {m['version']} · {m['title']}" + (" (current)" if m.get("current") else ""),
                "", m["goal"].strip(), ""]
        out += [f"- {item}" for item in m["items"]]
        out += ["", f"**Exit criteria:** {m['exit'].strip()}", ""]
    out += ["</details>", "", "### Features and their validation", "",
            "Each feature, its status today, the milestone in which it moves up, and what its validation must "
            "show. The website shows the same list with filters ([Roadmap and validation]({ROADMAP_LINK})).", ""]
    for area in data["areas"]:
        out += ["<details>",
                f"<summary><b>{area['id']} · {area['name']}</b>: {len(area['features'])} features "
                f"({count_phrase(data, area['features'])})</summary>", "",
                "| ID | Feature | Status | Next | Validation must show |", "|---|---|---|---|---|"]
        for f in area["features"]:
            out.append(f"| {f['id']} | {cell(f['name'])} | {label(data, f['level'])} | {f['next']} | {cell(f['check'])} |")
        out += ["", "</details>", ""]
    return "\n".join(out).rstrip() + "\n"


def splice(path: Path, block: str) -> tuple[str, str]:
    raw = path.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    text = raw.replace("\r\n", "\n")
    pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
    if len(pattern.findall(text)) != 1:
        raise SystemExit(f"{path.relative_to(ROOT)}: expected exactly one {START} ... {END} block")
    # The website link uses the URL in the README's "Website" badge, so it follows the real address.
    site = (re.search(r"\[!\[Website\]\([^)]*\)\]\((https?://[^)]+?)/?\)", text)  # Markdown badge
            or re.search(r'<a href="(https?://[^"]+?)/?"><img alt="Website"', text))  # HTML badge
    block = block.replace("{ROADMAP_LINK}", f"{site.group(1)}/{WEBSITE_PAGE}" if site else PAGE_SOURCE)
    new = pattern.sub(lambda _: f"{START}\n{block}{END}", text)
    if crlf:
        new = new.replace("\n", "\r\n")
    return raw, new


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="only check that the generated block is up to date")
    args = ap.parse_args()
    old, new = splice(README, build_markdown(load()))
    if args.check:
        if old != new:
            print("README.md roadmap is out of date: run python scripts/build_roadmap.py", file=sys.stderr)
            return 1
        print("README.md roadmap is up to date.")
    elif old != new:
        README.write_bytes(new.encode("utf-8"))
        print("Updated README.md.")
    else:
        print("README.md roadmap already up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
