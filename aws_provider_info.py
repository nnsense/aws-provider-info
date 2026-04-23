#!/usr/bin/env python3

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache


DEFAULT_TIMEOUT = 20
DEFAULT_RETRIES = 3
DEFAULT_SLEEP_SECONDS = 0.5
GITHUB_TAGS_API_URL = "https://api.github.com/repos/hashicorp/terraform-provider-aws/tags"
GITHUB_RAW_BASE_URL = "https://raw.githubusercontent.com/hashicorp/terraform-provider-aws"
DOC_PATH_TEMPLATES = (
    "website/docs/r/{resource}.html.markdown",
    "docs/resources/{resource}.md",
)
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def main() -> int:
    args = parse_args()
    session = build_opener(args.token)
    cached_fetch_resource_doc = build_cached_fetch_resource_doc(session)

    versions = fetch_provider_versions(session)
    if not versions:
        print("No provider versions were retrieved from GitHub.", file=sys.stderr)
        return 1

    latest_version = versions[0]
    latest_source = cached_fetch_resource_doc(latest_version, args.resource)
    if latest_source is None:
        print(
            f"Resource documentation for '{args.resource}' was not found "
            f"in the latest available version ({latest_version}).",
            file=sys.stderr,
        )
        return 1

    resource_start_index = find_oldest_documented_resource_index(
        cached_fetch_resource_doc,
        versions,
        args.resource,
    )
    if resource_start_index is None:
        print(
            f"Resource documentation for '{args.resource}' was not found in any provider version.",
            file=sys.stderr,
        )
        return 1

    resource_start_version = versions[resource_start_index]

    if args.attribute is None:
        if resource_start_index == len(versions) - 1:
            print(
                f"Resource '{args.resource}' already exists in the oldest scanned version "
                f"{resource_start_version}"
            )
        else:
            print(f"Resource '{args.resource}' introduced in version {resource_start_version}")
        return 0

    if not attribute_exists_in_source(latest_source, args.attribute):
        print(
            f"Attribute '{args.attribute}' was not found in the documentation "
            f"for '{args.resource}' in the latest available version ({latest_version}).",
            file=sys.stderr,
        )
        return 1

    resource_start_source = cached_fetch_resource_doc(resource_start_version, args.resource)
    if resource_start_source is None:
        print(
            f"Resource documentation for '{args.resource}' could not be loaded "
            f"for its first documented version ({resource_start_version}).",
            file=sys.stderr,
        )
        return 1

    if attribute_exists_in_source(resource_start_source, args.attribute):
        print(
            f"Attribute '{args.attribute}' for resource '{args.resource}' "
            f"introduced in version {resource_start_version}"
        )
        return 0

    introduction_version = find_introduction_version(
        cached_fetch_resource_doc,
        versions[: resource_start_index + 1],
        args.resource,
        args.attribute,
    )
    if introduction_version is None:
        print(
            f"Attribute '{args.attribute}' was never found in the scanned versions "
            f"for resource '{args.resource}'.",
            file=sys.stderr,
        )
        return 1

    print(
        f"Attribute '{args.attribute}' for resource '{args.resource}' "
        f"introduced in version {introduction_version}"
    )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Find the first AWS provider version where a resource or resource "
            "attribute appears in provider documentation."
        )
    )
    parser.add_argument(
        "-r",
        "--resource",
        required=True,
        help="Terraform resource name, for example 'db_instance'.",
    )
    parser.add_argument(
        "-a",
        "--attribute",
        help="Attribute name to search for, for example 'manage_master_user_password'.",
    )
    parser.add_argument(
        "-t",
        "--token",
        help="Optional GitHub token used for authenticated API requests.",
    )
    return parser.parse_args()


def build_resource_candidates(resource: str) -> list[str]:
    candidates: list[str] = []
    if resource.startswith("aws_"):
        candidates.append(resource.removeprefix("aws_"))
    candidates.append(resource)
    return candidates


def build_opener(token: str | None) -> urllib.request.OpenerDirector:
    opener = urllib.request.build_opener()
    headers = [
        ("User-Agent", "aws-provider-info/0.1"),
        ("Accept", "text/plain,application/json"),
    ]
    if token:
        headers.append(("Authorization", f"Bearer {token}"))
    opener.addheaders = headers
    return opener


def build_github_raw_doc_urls(version: str, resource: str) -> list[str]:
    urls: list[str] = []
    for candidate in build_resource_candidates(resource):
        for path_template in DOC_PATH_TEMPLATES:
            urls.append(f"{GITHUB_RAW_BASE_URL}/v{version}/{path_template.format(resource=candidate)}")
    return urls


def fetch_text(opener: urllib.request.OpenerDirector, url: str) -> str:
    last_error = None
    for attempt in range(1, DEFAULT_RETRIES + 1):
        try:
            with opener.open(url, timeout=DEFAULT_TIMEOUT) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise
            last_error = error
        except urllib.error.URLError as error:
            last_error = error

        if attempt < DEFAULT_RETRIES:
            time.sleep(DEFAULT_SLEEP_SECONDS)

    raise RuntimeError(f"Failed to fetch {url}: {last_error}") from last_error


def attribute_exists_in_source(source: str, attribute: str) -> bool:
    return attribute in source


def fetch_provider_versions(opener: urllib.request.OpenerDirector) -> list[str]:
    versions: list[str] = []
    page = 1

    while True:
        query = urllib.parse.urlencode({"per_page": 100, "page": page})
        url = f"{GITHUB_TAGS_API_URL}?{query}"
        payload = fetch_json(opener, url)
        if not payload:
            break

        current_page_versions = []
        for item in payload:
            version = normalize_version(item.get("name", ""))
            if version:
                current_page_versions.append(version)

        if not current_page_versions:
            break

        versions.extend(current_page_versions)
        page += 1

    unique_versions = sorted(set(versions), key=semver_key, reverse=True)
    return unique_versions


def fetch_json(opener: urllib.request.OpenerDirector, url: str) -> list[dict]:
    raw_text = fetch_text(opener, url)
    data = json.loads(raw_text)
    if not isinstance(data, list):
        raise RuntimeError(f"Unexpected response from {url}")
    return data


def normalize_version(value: str) -> str | None:
    match = SEMVER_RE.match(value.strip())
    if not match:
        return None
    return ".".join(match.groups())


def semver_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = version.split(".")
    return int(major), int(minor), int(patch)


def find_introduction_version(
    fetch_resource_doc_cached,
    versions: list[str],
    resource: str,
    attribute: str,
) -> str | None:
    index = find_oldest_present_index(fetch_resource_doc_cached, versions, resource, attribute)
    if index is None:
        return None

    return versions[index]


def find_oldest_present_index(
    fetch_resource_doc_cached,
    versions: list[str],
    resource: str,
    attribute: str,
) -> int | None:
    left = 0
    right = len(versions) - 1
    result = None

    while left <= right:
        middle = (left + right) // 2
        version = versions[middle]
        source = fetch_resource_doc_cached(version, resource)

        if source is None:
            has_attribute = False
        else:
            has_attribute = attribute_exists_in_source(source, attribute)

        if has_attribute:
            result = middle
            left = middle + 1
        else:
            right = middle - 1

    return result


def find_oldest_documented_resource_index(
    fetch_resource_doc_cached,
    versions: list[str],
    resource: str,
) -> int | None:
    left = 0
    right = len(versions) - 1
    result = None

    while left <= right:
        middle = (left + right) // 2
        version = versions[middle]
        has_resource_doc = fetch_resource_doc_cached(version, resource) is not None

        if has_resource_doc:
            result = middle
            left = middle + 1
        else:
            right = middle - 1

    return result


def fetch_resource_doc(
    opener: urllib.request.OpenerDirector,
    version: str,
    resource: str,
) -> str | None:
    for url in build_github_raw_doc_urls(version, resource):
        try:
            return fetch_text(opener, url)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                continue
            raise
    return None


def build_cached_fetch_resource_doc(opener: urllib.request.OpenerDirector):
    @lru_cache(maxsize=None)
    def fetch_cached(version: str, resource: str) -> str | None:
        return fetch_resource_doc(opener, version, resource)

    return fetch_cached


if __name__ == "__main__":
    raise SystemExit(main())
