#!/usr/bin/env python3

# Copyright The Kubernetes Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Renders a Markdown vulnerability report from Trivy scans of VPA images.

Usage: trivy-report.py RESULTS_DIR

RESULTS_DIR is searched recursively for metadata.json files. Each one describes
a VPA minor version and sits next to the Trivy JSON reports for it:

  metadata.json               {"minor", "release", "branch", "build"}
  release/<component>.json    scan of the latest released image
  branch/<component>.json     scan of the latest image built from the release branch

"build" is the tag of that image. It is empty, and there are no branch scans,
if no build of the release branch is available.

The report lists the vulnerabilities in each release and whether the release
branch fixes them, i.e. whether a new patch release would fix them. The
components are released together, so a vulnerability in one of them is reported
as a vulnerability in VPA. The report is produced by
.github/workflows/vpa-trivy.yaml.
"""

import json
import pathlib
import sys

SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]


def load_scans(directory):
    """Returns {(id, package): vulnerability} for the Trivy JSON reports of all components in a directory."""
    paths = sorted(directory.glob("*.json"))
    if not paths:
        sys.exit(f"No scans found in {directory}")
    vulns = {}
    for path in paths:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
        for result in report.get("Results") or []:
            for vuln in result.get("Vulnerabilities") or []:
                vulns[(vuln["VulnerabilityID"], vuln["PkgName"])] = vuln
    return vulns


def severity(vuln):
    value = vuln.get("Severity", "UNKNOWN")
    return value if value in SEVERITIES else "UNKNOWN"


def cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ") or "-"


def code(text):
    return f"`{text}`" if text else ""


def link(vuln):
    url = vuln.get("PrimaryURL")
    return f"[{vuln['VulnerabilityID']}]({url})" if url else vuln["VulnerabilityID"]


def table(headers, vulns, columns):
    """Renders vulnerabilities as a Markdown table.

    columns maps a vulnerability to the cells following the Vulnerability and Severity columns.
    """
    if not vulns:
        return ["None.", ""]
    headers = ["Vulnerability", "Severity", *headers]
    lines = [" | ".join(headers), " | ".join("---" for _ in headers)]
    for vuln in sorted(vulns, key=lambda v: (SEVERITIES.index(severity(v)), v["VulnerabilityID"], v["PkgName"])):
        cells = [link(vuln), severity(vuln), *columns(vuln)]
        lines.append(" | ".join(cell(c) for c in cells))
    return [f"| {line} |" for line in lines] + [""]


def count(vulns):
    """Summarizes vulnerabilities as e.g. "3 (1 HIGH, 2 LOW)"."""
    if not vulns:
        return "0"
    found = [severity(vuln) for vuln in vulns]
    breakdown = ", ".join(f"{found.count(s)} {s}" for s in SEVERITIES if s in found)
    return f"{len(found)} ({breakdown})"


def report_version(directory):
    """Returns (summary table row, report section lines) for one VPA minor version."""
    with open(directory / "metadata.json", encoding="utf-8") as f:
        meta = json.load(f)
    name, tag, build = meta["branch"], meta["release"], meta["build"]
    release = load_scans(directory / "release")

    def installed(vuln):
        return [vuln["PkgName"], code(vuln.get("InstalledVersion")), code(vuln.get("FixedVersion")),
                vuln.get("Title", "")]

    installed_headers = ["Package", "Installed", "Fixed version", "Title"]
    if not build:
        lines = [
            f"## VPA {meta['minor']}",
            "",
            f"Latest release: `{tag}`. There is no recent build of `{name}` to compare it with.",
            "",
            f"### Vulnerabilities in {tag}",
            "",
            *table(installed_headers, release.values(), installed),
        ]
        return [meta["minor"], tag, count(release.values()), "-", "-", "-"], lines

    branch = load_scans(directory / "branch")
    fixed = [vuln for key, vuln in release.items() if key not in branch]
    remaining = [vuln for key, vuln in branch.items() if key in release]
    added = [vuln for key, vuln in branch.items() if key not in release]

    def fixed_and_installed(vuln):
        return ["❌" if (vuln["VulnerabilityID"], vuln["PkgName"]) in branch else "✅", *installed(vuln)]

    lines = [
        f"## VPA {meta['minor']}",
        "",
        f"Latest release: `{tag}`. Latest build of `{name}`: `{build}`.",
        "",
        f"### Vulnerabilities in {tag}",
        "",
        f"A ✅ means that the latest build of `{name}` no longer has the vulnerability,"
        " so the next patch release would fix it.",
        "",
        *table(["Fixed in next patch", *installed_headers], release.values(), fixed_and_installed),
        f"### Remaining on {name}",
        "",
        f"Vulnerabilities in {tag} that are still present on `{name}`.",
        "",
        *table(installed_headers, remaining, installed),
    ]
    if added:
        lines += [
            f"### New on {name}",
            "",
            f"Vulnerabilities on `{name}` that are not in {tag}.",
            "",
            *table(installed_headers, added, installed),
        ]
    summary = [meta["minor"], tag, count(release.values()), count(fixed), count(remaining), count(added)]
    return summary, lines


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    directories = [path.parent for path in pathlib.Path(sys.argv[1]).rglob("metadata.json")]
    if not directories:
        sys.exit(f"No scan results found in {sys.argv[1]}")

    reports = sorted((report_version(d) for d in directories),
                     key=lambda r: [int(part) for part in r[0][0].split(".")], reverse=True)
    headers = ["VPA", "Latest release", "Vulnerabilities in release", "Fixed on release branch",
               "Remaining on release branch", "New on release branch"]
    print("# VPA vulnerability report")
    print()
    print("| " + " | ".join(headers) + " |")
    print("| " + " | ".join("---" for _ in headers) + " |")
    for summary, _ in reports:
        print("| " + " | ".join(summary) + " |")
    print()
    for _, lines in reports:
        print("\n".join(lines))


if __name__ == "__main__":
    main()
