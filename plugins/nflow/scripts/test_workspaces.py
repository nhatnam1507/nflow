"""Unit tests for utils/workspaces.py."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import validate_prd
import validate_task
from utils import frontmatter, workspaces

W1 = "- W1: repo=api branch=feat/KEY-1-db base=main"
W2 = "- W2: repo=api branch=feat/KEY-1-api base=W1"
REPOS = {"api", "web"}


def prd(*section):
    return ["# PRD", "", "## Workspaces", *section, "", "## Next", "- W9: junk"]


class ReadTests(unittest.TestCase):
    def test_no_section_and_valid_section(self):
        self.assertEqual(({}, []), workspaces.read(["# PRD", "## Goal", "text"]))
        got, errs = workspaces.read(prd(W1, "", W2), REPOS)
        self.assertEqual([], errs)
        self.assertEqual(
            {
                "W1": {"name": "W1", "repo": "api", "branch": "feat/KEY-1-db", "base": "main"},
                "W2": {"name": "W2", "repo": "api", "branch": "feat/KEY-1-api", "base": "W1"},
            },
            got,
        )

    def test_heading_inside_fence_does_not_end_section(self):
        got, _ = workspaces.read(["## Workspaces", "```", "## x", "```", W1])
        self.assertEqual(["W1"], list(got))

    def test_error_cases(self):
        cases = [
            ("malformed", [W1, "- W2 repo=api"], None,
             "malformed workspace line '- W2 repo=api' (use '- W<n>: repo=<name> branch=<branch> base=<branch|W<m>>')"),
            ("duplicate", [W1, W1], None, "duplicate workspace W1"),
            ("unknown repo", ["- W1: repo=x branch=b base=main"], REPOS, "workspace W1: unknown repo 'x'"),
            ("duplicate branch", [W1, "- W2: repo=api branch=feat/KEY-1-db base=main"], None,
             "workspace W2: branch 'feat/KEY-1-db' already used by W1 in repo 'api'"),
            ("undeclared base", ["- W2: repo=api branch=b base=W9"], None, "workspace W2: base W9 is not declared"),
            ("base in other repo", ["- W1: repo=web branch=a base=main", "- W2: repo=api branch=b base=W1"], None,
             "workspace W2: base W1 is in repo 'web', not 'api'"),
            ("cycle", ["- W1: repo=api branch=a base=W2", "- W2: repo=api branch=b base=W1"], None,
             "workspace base cycle through W1"),
            ("self base", ["- W1: repo=api branch=a base=W1"], None, "workspace base cycle through W1"),
        ]
        for label, section, repos, want in cases:
            with self.subTest(label):
                _, errs = workspaces.read(prd(*section), repos)
                self.assertEqual([want], errs)

    def test_unknown_repo_not_checked_without_repos(self):
        _, errs = workspaces.read(prd("- W1: repo=x branch=b base=main"))
        self.assertEqual([], errs)

    def test_literal_branch_base_is_not_checked(self):
        for base in ("develop", "W1x", "w1", "release/W1"):
            with self.subTest(base=base):
                got, errs = workspaces.read(prd(f"- W1: repo=api branch=b base={base}"))
                self.assertEqual([], errs)
                self.assertEqual(base, got["W1"]["base"])


class ChainTests(unittest.TestCase):
    def test_base_chain(self):
        got, _ = workspaces.read(prd(W1, W2, "- W3: repo=api branch=c base=W2"))
        self.assertEqual(["W1"], workspaces.base_chain(got, "W2"))
        self.assertEqual(["W2", "W1"], workspaces.base_chain(got, "W3"))
        self.assertEqual([], workspaces.base_chain(got, "W1"))
        self.assertEqual([], workspaces.base_chain(got, "W9"))
        cyclic, _ = workspaces.read(prd("- W1: repo=api branch=a base=W2", "- W2: repo=api branch=b base=W1"))
        self.assertEqual(["W2"], workspaces.base_chain(cyclic, "W1"))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.ws, _ = workspaces.read(prd(W1))

    def test_implicit(self):
        self.assertEqual(
            {"name": "web", "repo": "web", "branch": "feat/KEY-1-ui", "base": "main"},
            workspaces.implicit("feat/KEY-1-ui", "web"),
        )

    def test_resolve_cases(self):
        cases = [
            ("declared", "api", "W1", (self.ws["W1"], None)),
            ("implicit", "web", None, (workspaces.implicit("feat/K-1-x", "web"), None)),
            ("undeclared", "api", "W3", (None, "workspace W3 is not declared in the prd")),
            ("repo mismatch", "web", "W1", (None, "workspace W1 is in repo 'api', but the task's repo is 'web'")),
            ("must name one", "api", None,
             (None, "repo 'api' declares workspaces in the prd; the task must name one with '- Workspace: W<n>'")),
        ]
        for label, repo, declared, want in cases:
            with self.subTest(label):
                self.assertEqual(want, workspaces.resolve("feat/K-1-x", self.ws, repo, declared))

    def test_implicit_without_branch_errors(self):
        self.assertEqual(
            (None, "repo 'web' declares no workspaces, so the prd header needs '- Branch: <type>/<key>-<desc>'"),
            workspaces.resolve(None, self.ws, "web", None))
        self.assertEqual((self.ws["W1"], None), workspaces.resolve(None, self.ws, "api", "W1"))

    def test_branch_error(self):
        for branch in ("feat/K-1", "feat/K-1-x", "fix/K-1-null-price", "chore/K-1-a.b_c"):
            with self.subTest(branch):
                self.assertIsNone(workspaces.branch_error("K-1", branch))
        for branch in ("nflow/k-1", "feature/K-1-x", "feat/K-2-x", "feat/k-1-x", "K-1-x", "feat/K-10", "feat/K-1x"):
            with self.subTest(branch):
                self.assertIn(f"branch '{branch}' must be '<type>/K-1-<desc>'", workspaces.branch_error("K-1", branch))

    def test_read_branch_reads_header_only(self):
        self.assertEqual("feat/K-1-x", workspaces.read_branch(["# K-1 — t", "- Branch: feat/K-1-x", "## Goal"]))
        self.assertIsNone(workspaces.read_branch(["# K-1 — t", "## Goal", "- Branch: feat/K-1-x"]))

    def test_task_workspace_name(self):
        self.assertEqual("W2", workspaces.task_workspace_name("- Key: k\n- Workspace: W2\n- Repo: api\n"))
        self.assertIsNone(workspaces.task_workspace_name("- Key: k\n"))
        self.assertIsNone(workspaces.task_workspace_name("- Workspace: main\n"))


class PrdWorkspacesTests(unittest.TestCase):
    HEAD = ["# K-1 - t", "- Branch: feat/K-1-x", "- Repo: api /src/api", "- Repo: web /src/web"]

    def test_implicit(self):
        self.assertEqual(
            {"api": workspaces.implicit("feat/K-1-x", "api"), "web": workspaces.implicit("feat/K-1-x", "web")},
            workspaces.prd_workspaces([*self.HEAD, "## Goal"]))

    def test_declared(self):
        head = [line for line in self.HEAD if "web" not in line]
        self.assertEqual(workspaces.read(prd(W1, W2))[0], workspaces.prd_workspaces([*head, *prd(W1, W2)[1:]]))

    def test_declared_and_implicit(self):
        got = workspaces.prd_workspaces([*self.HEAD, *prd(W1)[1:]])
        self.assertEqual(["W1", "web"], list(got))
        self.assertEqual(workspaces.implicit("feat/K-1-x", "web"), got["web"])

    def test_no_branch(self):
        head = [line for line in self.HEAD if not line.startswith("- Branch:")]
        self.assertEqual(["W1"], list(workspaces.prd_workspaces([*head, *prd(W1)[1:]])))


class ParseReposTests(unittest.TestCase):
    def test_good_lines_in_order(self):
        got = workspaces.parse_repos(["# P", "- Repo: api /src/api", "- Repo: web.ui /src/web ", "- Key: k"])
        self.assertEqual(({"api": "/src/api", "web.ui": "/src/web"}, []), got)
        self.assertEqual(["api", "web.ui"], list(got[0]))

    def test_duplicate_name_keeps_first(self):
        got = workspaces.parse_repos(["- Repo: api /a", "- Repo: api /b"])
        self.assertEqual(({"api": "/a"}, ["duplicate repo name 'api'"]), got)

    def test_posix_drive_and_spaced_paths(self):
        for path in ("/src/api", "C:/src/api", r"C:\src\api", "/src/my api", "C:/Users/A B/api"):
            for tail in ("", "  "):
                with self.subTest(path=path, tail=tail):
                    got = workspaces.parse_repos([f"- Repo: api {path}{tail}"])
                    self.assertEqual(({"api": path}, []), got)

    def test_malformed_line(self):
        for line in ("- Repo: api relative/path", "- Repo: api C:relative", "- Repo:api /a", "- Repo: api"):
            with self.subTest(line=line):
                want = f"malformed '- Repo:' line '{line}' (use '- Repo: <name> <absolute path>')"
                self.assertEqual(({}, [want]), workspaces.parse_repos([line]))

    def test_non_repo_lines_ignored_and_empty(self):
        self.assertEqual(({}, []), workspaces.parse_repos(["# P", "Repo: api /a", "  - Repo: api /a", "## Goal"]))
        self.assertEqual(({}, []), workspaces.parse_repos([]))

    def test_prd_repos_unchanged(self):
        lines = ["# K-1 - t", "- Repo: api /src/api", "- Repo: api /other", "- Repo: bad", "", "## Goal",
                 "- Repo: late /src/late"]
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"NFLOW_HOME": home}):
            self.assertEqual({}, workspaces.prd_repos("K-1"))
            (Path(home) / "K-1").mkdir()
            (Path(home) / "K-1" / "prd.md").write_text("\n".join(lines), encoding="utf-8")
            self.assertEqual({"api": "/src/api"}, workspaces.prd_repos("K-1"))
            self.assertEqual(
                workspaces.parse_repos(lines[:frontmatter.header_end(lines)])[0], workspaces.prd_repos("K-1"))

    def test_read_repos_alias(self):
        self.assertIs(workspaces.REPO_LINE, validate_prd.REPO)
        self.assertFalse(hasattr(validate_task, "REPO"))

    def test_one_regex_text(self):
        needle = "Repo: ([A-Za-z0-9._-]+)"
        here = Path(__file__).parent
        for name in ("utils/workspaces.py", "validate_prd.py", "validate_task.py"):
            with self.subTest(name=name):
                want = 1 if name == "utils/workspaces.py" else 0
                self.assertEqual(want, (here / name).read_text(encoding="utf-8").count(needle))


class FrontmatterTests(unittest.TestCase):
    def test_plan_phase_default(self):
        self.assertEqual(1, frontmatter.plan_phase("# P\n- Key: k\n\n## Goal\n"))
        self.assertEqual(3, frontmatter.plan_phase("# P\n- Phase: 3\n\n## Goal\n"))

    def test_read_phase_valid(self):
        self.assertEqual((2, None), frontmatter.read_phase("# P\n- Phase: 2\n\n## Goal\n"))
        self.assertEqual((None, None), frontmatter.read_phase("# P\n- Key: k\n\n## Goal\n"))

    def test_read_phase_invalid(self):
        want = (None, "header '- Phase:' must be a positive integer, e.g. '- Phase: 2'")
        for value in ("0", "x", "", "-1", "2x"):
            with self.subTest(value=value):
                self.assertEqual(want, frontmatter.read_phase(f"# P\n- Phase: {value}\n\n## Goal\n"))
        for line in ("- Phase:2", "- Phase:"):
            with self.subTest(line=line):
                self.assertEqual(want, frontmatter.read_phase(f"# P\n{line}\n\n## Goal\n"))

    def test_header_only(self):
        text = "# P\n- Key: k\n\n## Goal\n- Phase: 5\n"
        self.assertEqual((None, None), frontmatter.read_phase(text))
        self.assertEqual(1, frontmatter.plan_phase(text))

    def test_removed_helpers(self):
        for name in ("plan_version", "read_version", "tasks_plan", "tasks_version", "fix_plan_line", "TASKS_PLAN"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(frontmatter, name))

    def test_no_old_word(self):
        needle = "sli" + "ce"
        for name in ("frontmatter.py", "workspaces.py"):
            with self.subTest(name=name):
                source = (Path(__file__).parent / "utils" / name).read_text(encoding="utf-8")
                self.assertNotIn(needle, source.lower())


if __name__ == "__main__":
    unittest.main()
