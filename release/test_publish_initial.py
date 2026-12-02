"""Check publication gates without changing a real GitHub release."""

import copy
import unittest
from unittest.mock import Mock

from release import publish_initial as publish


class InitialPublicationTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.release = {
            "id": publish.RELEASE_ID, "tag_name": publish.TAG, "draft": True, "prerelease": False,
            "assets": [{"name": name, "size": size, "digest": "sha256:" + digest, "state": "uploaded"}
                       for name, (size, digest) in publish.ASSETS.items()],
        }
        self.repo = {"full_name": publish.REPOSITORY, "private": False}
        self.head = self.sha
        self.api = Mock(side_effect=self.request)
        self.git = Mock(side_effect=self.command)
        self.tag = publish.TESTED_COMMIT
        self.changes = "tests/test_native.py\nscripts/Publish-GitHub.ps1"

    def request(self, method, path, payload=None):
        if method == "PATCH":
            self.release["draft"] = payload["draft"]
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": self.head}}
        if "/releases/" in path:
            return copy.deepcopy(self.release)
        return self.repo

    def command(self, *args):
        if args == ("rev-parse", publish.TAG + "^{commit}"):
            return self.tag
        if args == ("rev-parse", "HEAD"):
            return self.sha
        if args[0] == "diff":
            return self.changes
        return ""

    def assert_blocked(self, reason):
        with self.assertRaisesRegex(RuntimeError, reason):
            publish.finalize(self.api, self.git, self.sha)
        self.assertFalse(any(call.args[0] == "PATCH" for call in self.api.call_args_list))

    def test_verified_existing_draft_is_published_without_upload_or_tag_change(self):
        publish.finalize(self.api, self.git, self.sha)
        writes = [call for call in self.api.call_args_list if call.args[0] != "GET"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].args, ("PATCH", "/repos/" + publish.REPOSITORY
                         + "/releases/" + str(publish.RELEASE_ID),
                         {"draft": False, "make_latest": "true"}))
        self.assertFalse(self.release["draft"])

    def test_already_public_release_is_a_noop_on_later_versions(self):
        self.release["draft"] = False
        self.changes = "church/service.py"
        publish.finalize(self.api, self.git, self.sha)
        self.git.assert_not_called()
        self.assertFalse(any(call.args[0] == "PATCH" for call in self.api.call_args_list))

    def test_changed_bytes_missing_extra_and_duplicate_assets_block_publication(self):
        original = copy.deepcopy(self.release)
        for failure in ("digest", "size", "state", "missing", "extra", "duplicate"):
            with self.subTest(failure=failure):
                self.release = copy.deepcopy(original)
                assets = self.release["assets"]
                if failure == "missing":
                    assets.pop()
                elif failure == "extra":
                    assets.append(dict(assets[0], name="unexpected.zip"))
                elif failure == "duplicate":
                    assets[-1] = copy.deepcopy(assets[0])
                else:
                    assets[0][failure] = "changed"
                self.assert_blocked("asset")

    def test_retry_does_not_hide_a_missing_latest_release(self):
        self.release["draft"] = False

        def missing_latest(method, path, payload=None):
            if path.endswith("/releases/latest"):
                raise RuntimeError("HTTP 404: latest release")
            return self.request(method, path, payload)

        self.api.side_effect = missing_latest
        self.assert_blocked("HTTP 404")

    def test_changed_release_identity_blocks_publication(self):
        self.release["id"] += 1
        self.assert_blocked("identity")

    def test_private_repository_blocks_publication(self):
        self.repo["private"] = True
        self.assert_blocked("public repository")

    def test_changed_runtime_sources_block_publication(self):
        self.changes += "\nchurch/service.py"
        self.assert_blocked("Application sources changed")

    def test_moved_tag_blocks_publication(self):
        self.tag = "b" * 40
        self.assert_blocked("tag changed")

    def test_stale_workflow_blocks_publication(self):
        self.head = "b" * 40
        self.assert_blocked("newer commit")


if __name__ == "__main__":
    unittest.main()
