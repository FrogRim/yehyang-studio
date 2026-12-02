"""Finish the verified v0.1.0 draft after the Windows checks pass.

This recovery does not upload files or change the existing tag. Later versions
use scripts/Publish-GitHub.ps1 and their own installation test receipts.
"""

import json
import os
import re
import subprocess
import urllib.request

REPOSITORY = "FrogRim/yehyang-studio"
RELEASE_ID = 466493463
TAG = "v0.1.0"
TESTED_COMMIT = "8bdacaf0f819508f3c15bef6beb3ee2563f38f88"
ASSETS = {
    "install-manifest.json": (2052, "052b8fa74b49560227348003a471ced5e41b5fc30a3ea0ff6219be5901ff6a7c"),
    "SHA256SUMS": (279, "6be241b3540ea2d43f309f0b8bc99d0000dc6a703fa0acf4e7ee2fc5c253b95e"),
    "YehyangStudio-Core-0.1.0.zip": (77950197, "e7b454c01922aaa404c7acfca7a8e2f47b60436ae7c9a351254198c05051405b"),
    "YehyangStudio-Setup-0.1.0.exe": (32768, "24347b38c0b61292b33d20da2d72adb93961c8758acf65a468a94e21e46f987c"),
}
RECOVERY_FILES = {
    ".github/workflows/check.yml",
    "scripts/Publish-GitHub.ps1",
    "scripts/Test-Publication.ps1",
    "release/publish_initial.py",
    "release/test_publish_initial.py",
    "tests/test_layers.py",
    "tests/test_manual_edits.py",
    "tests/test_native.py",
    "tests/test_service.py",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_release(release):
    require(release.get("id") == RELEASE_ID and release.get("tag_name") == TAG,
            "The release identity changed.")
    require(release.get("prerelease") is False, "The release is now a prerelease.")
    assets = release.get("assets", [])
    require(len(assets) == len(ASSETS), "The release asset list changed.")
    require({asset["name"] for asset in assets} == set(ASSETS), "Unexpected release assets.")
    for asset in assets:
        size, digest = ASSETS[asset["name"]]
        require(asset.get("state") == "uploaded" and asset.get("size") == size
                and asset.get("digest") == "sha256:" + digest,
                "The verified asset changed: " + asset["name"])


def finalize(api, git, current_sha):
    require(re.fullmatch(r"[0-9a-f]{40}", current_sha) is not None, "Invalid workflow commit.")
    base = "/repos/" + REPOSITORY
    repo = api("GET", base)
    require(repo.get("full_name") == REPOSITORY and repo.get("private") is False,
            "The target must remain the approved public repository.")
    endpoint = base + "/releases/" + str(RELEASE_ID)
    release = api("GET", endpoint)
    verify_release(release)
    if release.get("draft") is False:
        # A retry must still verify the installer's route. Later versions may
        # legitimately replace v0.1.0 as the latest release.
        latest = api("GET", base + "/releases/latest")
        require(latest.get("draft") is False and latest.get("prerelease") is False
                and any(asset.get("name") == "install-manifest.json"
                        and asset.get("state") == "uploaded" for asset in latest.get("assets", [])),
                "The installer latest-release route is not ready.")
        print("PASS  v0.1.0 is already public; no change made.")
        return
    require(release.get("draft") is True, "Unknown release state.")
    require(git("rev-parse", TAG + "^{commit}") == TESTED_COMMIT,
            "The tested release tag changed.")
    require(git("rev-parse", "HEAD") == current_sha, "The checkout does not match this run.")
    git("merge-base", "--is-ancestor", TESTED_COMMIT, current_sha)
    changed = git("diff", "--name-only", "--no-renames", TESTED_COMMIT, current_sha).splitlines()
    require(set(changed).issubset(RECOVERY_FILES),
            "Application sources changed after the installed release was tested.")
    head = api("GET", base + "/git/ref/heads/main")
    require(head["object"]["sha"] == current_sha, "A newer commit needs to pass checks first.")
    verify_release(api("PATCH", endpoint, {"draft": False, "make_latest": "true"}))
    published = api("GET", endpoint)
    verify_release(published)
    require(published.get("draft") is False, "The release is still a draft.")
    latest = api("GET", base + "/releases/latest")
    require(latest.get("id") == RELEASE_ID, "The installer latest-release route is not ready.")
    print("PASS  Published https://github.com/" + REPOSITORY + "/releases/tag/" + TAG)


def main():
    require(os.environ.get("GITHUB_REPOSITORY") == REPOSITORY
            and os.environ.get("GITHUB_EVENT_NAME") == "push"
            and os.environ.get("GITHUB_REF") == "refs/heads/main",
            "Run only after the approved main-branch Windows checks.")
    token = os.environ["GITHUB_TOKEN"]

    def api(method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request("https://api.github.com" + path, data=data, method=method,
                                         headers={"Authorization": "Bearer " + token,
                                                  "Accept": "application/vnd.github+json",
                                                  "Content-Type": "application/json",
                                                  "X-GitHub-Api-Version": "2026-03-10"})
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True, encoding="utf-8").strip()

    finalize(api, git, os.environ["GITHUB_SHA"])


if __name__ == "__main__":
    main()
