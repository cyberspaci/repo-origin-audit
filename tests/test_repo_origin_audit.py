import json
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from repo_origin_audit import AuditError, fetch_public_repositories, main, summarize


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class RepoOriginAuditTests(unittest.TestCase):
    def test_reads_only_public_pages_and_stops_at_short_page(self):
        pages = {
            1: [
                {"name": "alpha", "fork": False},
                {"name": "beta", "fork": True},
            ],
            2: [{"name": "gamma", "fork": False}],
        }
        seen = []

        def opener(request, timeout):
            query = parse_qs(urlparse(request.full_url).query)
            page = int(query["page"][0])
            seen.append((request, timeout, query))
            return FakeResponse(pages[page])

        repos = fetch_public_repositories("sample-user", per_page=2, timeout=4, opener=opener)
        self.assertEqual([repo["name"] for repo in repos], ["alpha", "beta", "gamma"])
        self.assertEqual(len(seen), 2)
        for request, timeout, query in seen:
            self.assertIn("/users/sample-user/repos?", request.full_url)
            self.assertEqual(query["type"], ["public"])
            self.assertEqual(timeout, 4)
            self.assertEqual(request.get_method(), "GET")

    def test_optional_token_is_only_an_authorization_header(self):
        def opener(request, timeout):
            self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
            self.assertEqual(parse_qs(urlparse(request.full_url).query)["type"], ["public"])
            return FakeResponse([])

        self.assertEqual(fetch_public_repositories("sample-user", token="test-token", opener=opener), [])

    def test_summary_distinguishes_forks_and_originals(self):
        repos = [
            {"fork": False, "archived": False, "description": "Tool A", "language": "Python"},
            {"fork": True, "archived": False, "description": "Upstream", "language": "Python"},
            {"fork": False, "archived": True, "description": " ", "language": "JavaScript"},
        ]
        report = summarize("sample-user", repos, target=5)
        self.assertEqual(report["public_repositories"], 3)
        self.assertEqual(report["original_repositories"], 2)
        self.assertEqual(report["forks"], 1)
        self.assertEqual(report["archived_repositories"], 1)
        self.assertEqual(report["originals_missing_description"], 1)
        self.assertEqual(report["remaining_original_repositories"], 3)
        self.assertFalse(report["target_met"])
        self.assertEqual(report["languages"], {"Python": 2, "JavaScript": 1})

    def test_target_is_not_negative_and_saturates_when_met(self):
        self.assertEqual(summarize("sample-user", [{"fork": False}], target=1)["remaining_original_repositories"], 0)
        with self.assertRaises(AuditError):
            summarize("sample-user", [], target=-1)

    def test_rejects_bad_owner_and_page_size_before_network(self):
        with self.assertRaises(AuditError):
            fetch_public_repositories("../private")
        with self.assertRaises(AuditError):
            fetch_public_repositories("sample-user", per_page=101)

    def test_rate_limit_error_is_actionable(self):
        def opener(request, timeout):
            raise HTTPError(request.full_url, 403, "Forbidden", {"X-RateLimit-Remaining": "0"}, None)

        with self.assertRaisesRegex(AuditError, "rate limit"):
            fetch_public_repositories("sample-user", opener=opener)

    def test_cli_json_output_and_exit_status(self):
        output = []
        import contextlib
        import io

        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = main(["sample-user", "--target", "3", "--json"], opener=lambda req, timeout: FakeResponse([{"fork": False}]))
        self.assertEqual(code, 0)
        output.append(json.loads(stream.getvalue()))
        self.assertEqual(output[0]["original_repositories"], 1)
        self.assertEqual(output[0]["remaining_original_repositories"], 2)


if __name__ == "__main__":
    unittest.main()
