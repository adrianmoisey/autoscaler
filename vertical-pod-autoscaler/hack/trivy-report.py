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

  metadata.json               {"minor", "release", "branch", "commit"}
  release/<component>.json    scan of the latest released image
  branch/<component>.json     scan of the image built from the release branch

The report lists the vulnerabilities in each release and what the release
branch fixes, i.e. what a new patch release would fix. It is produced by
.github/workflows/vpa-trivy.yaml.
"""

import json
import pathlib
import sys

SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]


def load_scan(path):
    """Returns ({(id, package): vulnerability}, {package: version}) for a Trivy JSON report."""
    with open(path, encoding="utf-8") as f:
        report = json.load(f)
    vulns, packages = {}, {}
    for result in report.get("Results") or []:
        for package in result.get("Packages") or []:
            packages[package["Name"]] = package.get("Version", "")
        for vuln in result.get("Vulnerabilities") or []:
            vulns[(vuln["VulnerabilityID"], vuln["PkgName"])] = vuln
    return vulns, packages


def load_scans(directory):
    """Returns {component: load_scan() result} for the Trivy JSON reports in a directory."""
    return {path.stem: load_scan(path) for path in sorted(directory.glob("*.json"))}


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


def table(headers, findings, columns):
    """Renders findings as a Markdown table.

    findings is a list of (component, vulnerability) and columns maps each of
    them to the cells following the Vulnerability and Severity columns.
    Findings that only differ by component are merged into one row.
    """
    if not findings:
        return ["None.", ""]
    rows = {}
    for component, vuln in findings:
        key = (SEVERITIES.index(severity(vuln)), vuln["VulnerabilityID"], *columns(component, vuln))
        rows.setdefault(key, (vuln, []))[1].append(component)
    headers = ["Vulnerability", "Severity", *headers, "Components"]
    lines = [" | ".join(headers), " | ".join("---" for _ in headers)]
    for key in sorted(rows):
        vuln, components = rows[key]
        cells = [link(vuln), severity(vuln), *key[2:], ", ".join(sorted(components))]
        lines.append(" | ".join(cell(c) for c in cells))
    return [f"| {line} |" for line in lines] + [""]


def count(findings):
    """Summarizes findings as e.g. "3 (1 HIGH, 2 LOW)", counting each vulnerability once."""
    unique = {(vuln["VulnerabilityID"], vuln["PkgName"]): severity(vuln) for _, vuln in findings}
    if not unique:
        return "0"
    found = list(unique.values())
    breakdown = ", ".join(f"{found.count(s)} {s}" for s in SEVERITIES if s in found)
    return f"{len(unique)} ({breakdown})"


def report_version(directory):
    """Returns (summary table row, report section lines) for one VPA minor version."""
    with open(directory / "metadata.json", encoding="utf-8") as f:
        meta = json.load(f)
    release, branch = load_scans(directory / "release"), load_scans(directory / "branch")
    if not release or release.keys() != branch.keys():
        sys.exit(f"{directory}: release and branch scans must cover the same components")

    in_release, fixed, remaining, added = [], [], [], []
    for component, (release_vulns, _) in release.items():
        branch_vulns = branch[component][0]
        for key, vuln in release_vulns.items():
            in_release.append((component, vuln))
            if key not in branch_vulns:
                fixed.append((component, vuln))
        for key, vuln in branch_vulns.items():
            (remaining if key in release_vulns else added).append((component, vuln))

    def installed(_, vuln):
        return [vuln["PkgName"], code(vuln.get("InstalledVersion")), code(vuln.get("FixedVersion")),
                vuln.get("Title", "")]

    def upgraded(component, vuln):
        branch_version = branch[component][1].get(vuln["PkgName"])
        return [vuln["PkgName"], code(vuln.get("InstalledVersion")), code(branch_version) or "removed"]

    name, tag = meta["branch"], meta["release"]
    installed_headers = ["Package", "Installed", "Fixed in", "Title"]
    lines = [
        f"## VPA {meta['minor']}",
        "",
        f"Latest release: `{tag}`. Release branch: `{name}` at `{meta['commit'][:12]}`.",
        "",
        f"### Vulnerabilities in {tag}",
        "",
        *table(installed_headers, in_release, installed),
        f"### Fixed on {name}",
        "",
        f"Vulnerabilities in {tag} that a release cut from `{name}` would fix.",
        "",
        *table(["Package", tag, name], fixed, upgraded),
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
    summary = [meta["minor"], tag, count(in_release), count(fixed), count(remaining), count(added)]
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
