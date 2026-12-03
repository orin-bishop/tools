import unittest

import helpers  # noqa: F401  (sets sys.path)
from tfscan.classify import classify_source, pin_type_constraint, pin_type_module, redact
from tfscan.hcl import HclError, object_entries, parse


class ParserTests(unittest.TestCase):
    def test_braces_in_strings_comments_and_heredocs_do_not_confuse_blocks(self):
        src = '''
# module "x" { source = "a" }
// } stray
/* module "y" { */
module "a" {
  source = "./a"
  tags   = { Name = "close}brace", Env = "${var.env}" }
}
resource "r" "n" {
  doc = <<-EOT
    { "k": "}" }
  EOT
}
module "b" { source = "./b" }
'''
        root = parse(src)
        self.assertEqual([(b.type, b.labels[0]) for b in root.blocks], [("module", "a"), ("resource", "r"), ("module", "b")])
        self.assertEqual(root.blocks[0].attrs["source"].literal, "./a")
        self.assertEqual(root.blocks[2].attrs["source"].literal, "./b")  # single-line block

    def test_nested_interpolation_is_dynamic_and_escaped_template_is_literal(self):
        root = parse('m "a" {\n  s = "${join(",", [for x in var.a : "${x}"])}"\n  t = "$${not_interp}"\n}\n')
        b = root.blocks[0]
        self.assertIsNone(b.attrs["s"].literal)
        self.assertEqual(b.attrs["t"].literal, "${not_interp}")

    def test_multiline_expression_and_conditional(self):
        root = parse('module "a" {\n  source = "./a"\n  for_each = {\n    one = 1\n    two = 2\n  }\n  v = var.x ? "a" : "b"\n}\n')
        self.assertIn("for_each", root.blocks[0].attrs)
        self.assertEqual(root.blocks[0].attrs["source"].literal, "./a")

    def test_crlf_and_bom(self):
        src = '﻿module "a" {\r\n  source = "./a"\r\n  d = <<EOT\r\nx\r\nEOT\r\n}\r\n'
        self.assertEqual(parse(src).blocks[0].attrs["source"].literal, "./a")

    def test_required_providers_object_entries(self):
        root = parse('terraform {\n required_providers {\n  aws = { source = "hashicorp/aws", version = "~> 5.0" }\n  nr = {\n   source = "newrelic/newrelic"\n   version = "3.1.0"\n  }\n  r = "~> 3"\n }\n}\n')
        rp = root.blocks[0].blocks[0]
        self.assertEqual({k: v.literal for k, v in object_entries(rp.attrs["aws"]).items()}, {"source": "hashicorp/aws", "version": "~> 5.0"})
        self.assertEqual(object_entries(rp.attrs["nr"])["version"].literal, "3.1.0")
        self.assertEqual(rp.attrs["r"].literal, "~> 3")

    def test_malformed_files_raise_with_line_numbers(self):
        for bad in ['module "x" {\n source = "a"\n', 'a = "unterminated\n', "x { y = [1, 2\n}", 'a = "${oops"\n']:
            with self.assertRaises(HclError):
                parse(bad)
        with self.assertRaises(HclError) as cm:
            parse('ok = 1\nbad = "x\n')
        self.assertEqual(cm.exception.line, 2)


class ClassifyTests(unittest.TestCase):
    def c(self, s, d="", repo="acme/app"):
        return classify_source(s, s, d, repo)

    def test_git_forms_normalise_to_one_canonical_source(self):
        want = "github.com/acme/mods//aws/s3"
        for s in ["git::https://github.com/acme/mods.git//aws/s3?ref=v1.2.3", "github.com/acme/mods//aws/s3?ref=v1.2.3",
                  "git@github.com:acme/mods.git//aws/s3?ref=v1.2.3", "git::ssh://git@github.com/acme/mods.git//aws/s3?ref=v1.2.3",
                  "git::https://GitHub.com/acme/mods//aws/s3?ref=v1.2.3"]:
            info = self.c(s)
            self.assertEqual((info["source_type"], info["canonical"], info["ref"]), ("git", want, "v1.2.3"), s)

    def test_git_without_subdir_or_ref(self):
        info = self.c("git::https://github.com/acme/mods.git")
        self.assertEqual((info["canonical"], info["ref"]), ("github.com/acme/mods", ""))

    def test_registry_and_hosted_registry(self):
        self.assertEqual(self.c("terraform-aws-modules/vpc/aws")["canonical"], "terraform-aws-modules/vpc/aws")
        self.assertEqual(self.c("app.terraform.io/acme/vpc/aws")["canonical"], "app.terraform.io/acme/vpc/aws")
        self.assertEqual(self.c("terraform-aws-modules/vpc/aws//modules/x")["canonical"], "terraform-aws-modules/vpc/aws//modules/x")

    def test_github_shorthand_is_git_not_registry(self):
        self.assertEqual(self.c("github.com/acme/mods")["source_type"], "git")

    def test_local_paths_resolve_relative_to_the_file(self):
        self.assertEqual(self.c("../../modules/x", "stacks/a/dev")["canonical"], "local:acme/app/stacks/modules/x")
        self.assertEqual(self.c("./m", "")["canonical"], "local:acme/app/m")
        self.assertIn("outside repo", self.c("../../../x", "a")["canonical"])

    def test_other_and_dynamic(self):
        self.assertEqual(self.c("s3::https://s3.amazonaws.com/b/m.zip")["source_type"], "other")
        d = classify_source(None, '"${var.base}//x?ref=v9"', "", "acme/app")
        self.assertEqual((d["source_type"], d["ref"]), ("dynamic", "v9"))

    def test_credentials_never_survive(self):
        self.assertNotIn("SECRET", redact("git::https://oauth2:SECRET@github.com/a/b.git"))
        self.assertNotIn("SECRET", redact("https://SECRET@example.com/m.zip"))
        self.assertEqual(redact("ssh://git@github.com/a/b"), "ssh://git@github.com/a/b")
        self.assertNotIn("SECRET", self.c("https://user:SECRET@example.com/m.zip?ref=a")["canonical"])

    def test_pin_types(self):
        sha40 = "0123456789abcdef0123456789abcdef01234567"
        cases = [("git", "v1.2.3", "", "tag"), ("git", "1.2", "", "tag"), ("git", sha40, "", "sha"), ("git", "main", "", "branch-or-other"),
                 ("git", "", "", "unpinned"), ("git", "${var.r}", "", "dynamic"), ("local", "", "", "local"), ("dynamic", "", "", "dynamic"),
                 ("registry", "", "5.1.0", "exact"), ("registry", "", "= 5.1.0", "exact"), ("registry", "", "~> 5.0", "range"),
                 ("registry", "", "", "unpinned"), ("other", "", "", "n/a")]
        for st, ref, ver, want in cases:
            self.assertEqual(pin_type_module(st, ref, ver), want, (st, ref, ver))
        self.assertEqual([pin_type_constraint(x) for x in ["", "3.27.1", ">= 1, < 2"]], ["unpinned", "exact", "range"])


if __name__ == "__main__":
    unittest.main()
