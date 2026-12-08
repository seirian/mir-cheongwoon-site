#!/usr/bin/env python3
"""Local tests for the shared-root portfolio router, no network and no secrets."""
import unittest

from portfolio_deploy_ci import (
    BEGIN,
    END,
    SIMPLE_AGF_ICON,
    SIMPLE_IMAGE,
    SIMPLE_PAGE,
    SIMPLE_REFERENCES,
    apply_portfolio_block,
    make_block,
    release_files,
    shared,
    validate_simple,
)

BRIDGE = (
    b"# MIR-SUBDOMAIN-BRIDGE-V1\n"
    b"RewriteEngine On\n"
    b"RewriteCond %{HTTP_HOST} ^mir\\.yeop\\.net(?::[0-9]+)?$ [NC]\n"
    b"RewriteCond %{REQUEST_URI} !^/_mir_site(?:/|$)\n"
    b"RewriteRule ^(.*)$ _mir_site/$1 [L]\n"
    b"# Keep these original rules.\n"
)
SHA = "f" * 40
RID = SHA[:12]


class PortfolioSafetyTests(unittest.TestCase):
    def test_append_preserves_bridge(self):
        result = apply_portfolio_block(BRIDGE, make_block(SHA, RID))
        self.assertTrue(result.startswith(BRIDGE))
        self.assertEqual(result.count(BEGIN), 1)
        self.assertEqual(result.count(END), 1)
        self.assertIn(b"_portfolio_releases/" + RID.encode(), result)

    def test_updating_only_replaces_portfolio_block(self):
        old = BRIDGE + make_block(SHA, RID) + b"# Unrelated trailing rules\n"
        new = apply_portfolio_block(old, make_block("a" * 40, "a" * 12))
        self.assertTrue(new.startswith(BRIDGE))
        self.assertTrue(new.endswith(b"# Unrelated trailing rules\n"))
        self.assertEqual(new.count(BEGIN), 1)
        self.assertNotIn(b"main " + SHA.encode(), new)

    def test_refuse_root_without_mir_bridge(self):
        with self.assertRaises(shared.Stop):
            apply_portfolio_block(b"RewriteEngine On\n", make_block(SHA, RID))

    def test_refuse_duplicate_blocks(self):
        with self.assertRaises(shared.Stop):
            apply_portfolio_block(BRIDGE + 2 * make_block(SHA, RID), make_block(SHA, RID))

    def test_portfolio_rules_never_capture_mir_hostname(self):
        block = make_block(SHA, RID)
        self.assertEqual(block.count(b"RewriteCond %{HTTP_HOST}"), 2)
        self.assertIn(b"yeop\\.net", block)
        self.assertNotIn(b"mir\\.yeop\\.net", block)
        self.assertNotIn(b"RewriteRule ^(.*)$", block)

    def test_notions_career_filter_is_enforced_for_v3(self):
        from portfolio_deploy_ci import ALLOWED
        self.assertEqual(len(ALLOWED), 8)
        self.assertIn("index.html", ALLOWED)
        self.assertIn("assets/site.js", ALLOWED)
        self.assertIn("assets/avatar-yeop.webp", ALLOWED)
        self.assertIn("assets/og-portfolio.jpg", ALLOWED)
        self.assertNotIn("index.php", ALLOWED)

    def test_reapplying_identical_main_release_is_idempotent(self):
        initial = BRIDGE + make_block(SHA, RID)
        self.assertEqual(apply_portfolio_block(initial, make_block(SHA, RID)), initial)

    def test_social_preview_is_version_scoped_and_never_points_to_mir(self):
        social = (b"https://yeop.net/_portfolio_releases/"
                  b"__PORTFOLIO_RELEASE__/assets/og-portfolio.jpg")
        original = (
            b'<head><meta property="og:image" content="' + social + b'">'
            b'<meta property="og:image:secure_url" content="' + social + b'">'
            b'<meta name="twitter:image" content="' + social + b'">'
            b'<link href="/assets/site.css"><link href="/assets/favicon.svg">'
            b'<script src="/assets/site.js"></script></head>'
            b'<body data-site="yeop-portfolio-v4">'
            b'<img src="/assets/avatar-yeop.webp"></body>'
        )
        rid, updated = release_files(SHA, {
            "index.html": original,
            "assets/og-portfolio.jpg": bytes.fromhex("ffd8ff") + b"a" * 22000,
        })
        expected_url = (
            b"https://yeop.net/_portfolio_releases/" + rid.encode()
            + b"/assets/og-portfolio.jpg"
        )
        self.assertEqual(updated["index.html"].count(expected_url), 3)
        self.assertNotIn(b"__PORTFOLIO_RELEASE__", updated["index.html"])
        self.assertNotIn(b"mir.yeop.net", updated["index.html"])
        self.assertEqual(updated["index.html"].count(b'"/_portfolio_releases/'), 4)

    def test_social_preview_requires_matching_og_and_twitter_urls(self):
        social = (b"https://yeop.net/_portfolio_releases/"
                  b"__PORTFOLIO_RELEASE__/assets/og-portfolio.jpg")
        html = (
            b'<head><meta property="og:image" content="' + social + b'">'
            b'<meta name="twitter:image" content="' + social + b'"></head>'
        )
        with self.assertRaises(shared.Stop):
            release_files(SHA, {
                "index.html": html,
                "assets/og-portfolio.jpg": bytes.fromhex("ffd8ff") + b"x" * 22000,
            })

    def test_social_preview_missing_binary_aborts_release(self):
        social = (b"https://yeop.net/_portfolio_releases/"
                  b"__PORTFOLIO_RELEASE__/assets/og-portfolio.jpg")
        original = b'<head><meta property="og:image" content="' + social + b'"></head>'
        with self.assertRaises(shared.Stop):
            release_files(SHA, {"index.html": original})

    def test_portfolio_root_router_does_not_capture_review_or_personal_subpaths(self):
        # The root portfolio release must not intercept an isolated review
        # preview, a separate app, or MIR's host-scoped bridge.
        block = make_block(SHA, RID)
        self.assertNotIn(b"_portfolio_previews", block)
        self.assertNotIn(b"RewriteRule ^(.*)$", block)
        self.assertNotIn(b"RewriteRule ^(?:side|mir|gallery)", block)
        self.assertEqual(block.count(b"RewriteRule ^"), 2)

    def test_simplified_route_is_exact_and_only_enabled_with_the_new_page(self):
        old = make_block(SHA, RID)
        block = make_block(SHA, RID, has_simple=True)
        self.assertNotIn(b"^simple", old)
        self.assertEqual(block.count(b"RewriteCond %{HTTP_HOST}"), 3)
        self.assertNotIn(b"mir\\.yeop\\.net", block)
        expected = b"RewriteRule ^simple/?$ _portfolio_releases/" + RID.encode()
        self.assertIn(expected + b"/simple/index.html [L]", block)
        self.assertTrue(apply_portfolio_block(BRIDGE + old, block).startswith(BRIDGE))

    def test_simplified_html_rewrites_only_its_local_assets_and_social_release(self):
        original = b'<head><link href="/assets/site.css"><link href="/assets/favicon.svg"><script src="/assets/site.js"></script></head>'
        simple = (
            b'<head><link href="../assets/simple.css">'
            b'<meta property="og:image" content="https://yeop.net/_portfolio_releases/'
            b'__PORTFOLIO_RELEASE__/' + SIMPLE_IMAGE.encode() + b'"></head>'
            b'<a href="/">return</a><img src="../assets/avatar-yeop.webp">'
        )
        _, files = release_files(SHA, {"index.html": original, SIMPLE_PAGE: simple})
        release = b'/_portfolio_releases/' + RID.encode() + b'/assets/'
        self.assertIn(b'href="' + release + b'simple.css"', files[SIMPLE_PAGE])
        self.assertIn(b'src="' + release + b'avatar-yeop.webp"', files[SIMPLE_PAGE])
        self.assertIn(b'https://yeop.net' + release + b'simple-profile.jpg', files[SIMPLE_PAGE])
        self.assertIn(b'<a href="/">return</a>', files[SIMPLE_PAGE])
        self.assertNotIn(b"__PORTFOLIO_RELEASE__", files[SIMPLE_PAGE])

    def test_simplified_agf_icon_must_be_referenced_and_present_together(self):
        simple = (
            b'<link rel="canonical" href="https://yeop.net/simple/">'
            b'<body data-site="yeop-portfolio-simple"><h1 id="name">Yeop</h1><a href="/">home</a>'
            + 12 * b'<li class="project-row"></li>'
            + b''.join(b'<img src="../' + path.encode() + b'">' for path in sorted(SIMPLE_REFERENCES))
            + 3 * b'<meta content="https://yeop.net/_portfolio_releases/__PORTFOLIO_RELEASE__/assets/simple-profile.jpg">'
        )
        icon = b"\x89PNG\r\n\x1a\n"
        updated = simple + b'<img src="../assets/agf-guide.png">'
        files = {path: b"" for path in SIMPLE_REFERENCES}
        files[SIMPLE_IMAGE] = bytes.fromhex("ffd8ff")
        validate_simple({**files, SIMPLE_PAGE: simple})
        validate_simple({**files, SIMPLE_PAGE: updated, SIMPLE_AGF_ICON: icon})
        for invalid in (
            {SIMPLE_PAGE: simple, SIMPLE_AGF_ICON: icon},
            {SIMPLE_PAGE: updated},
            {SIMPLE_PAGE: updated, SIMPLE_AGF_ICON: b"not a PNG"},
        ):
            with self.subTest(files=invalid.keys()), self.assertRaises(shared.Stop):
                validate_simple({**files, **invalid})

    def test_portfolio_replacement_preserves_unrelated_host_rules_byte_for_byte(self):
        before = (BRIDGE + b"# OTHERS BEFORE\\n"
                  + make_block(SHA, RID)
                  + b"# REVIEW AND SUBDOMAIN RULES AFTER\\n")
        changed = apply_portfolio_block(
            before, make_block("1" * 40, "1" * 12)
        )
        self.assertTrue(changed.startswith(BRIDGE + b"# OTHERS BEFORE\\n"))
        self.assertTrue(changed.endswith(b"# REVIEW AND SUBDOMAIN RULES AFTER\\n"))
        self.assertEqual(changed.count(BEGIN), 1)
        self.assertEqual(changed.count(END), 1)

    def test_root_rules_do_not_capture_agf_or_other_project_hosts(self):
        # The portfolio root router may change only yeop.net pages, and must
        # never intercept the separate AGF guide or MIR fan archive host.
        block = make_block(SHA, RID)
        self.assertNotIn(b"agf-2026-field-guide", block)
        self.assertNotIn(b"mir.yeop.net", block)
        self.assertEqual(block.count(b"RewriteCond %{HTTP_HOST}"), 2)
        self.assertEqual(block.count(b"RewriteRule ^"), 2)

    def test_versioned_avatar_is_scoped_to_v4_release(self):
        original = (b'<head><link href="/assets/site.css"><link href="/assets/favicon.svg">'
                    b'<script src="/assets/site.js"></script></head>'
                    b'<body data-site="yeop-portfolio-v4"><img src="/assets/avatar-yeop.webp"></body>')
        rid, output = release_files(SHA, {"index.html": original})
        self.assertEqual(rid, RID)
        self.assertEqual(output["index.html"].count(b'"/_portfolio_releases/'), 4)
        self.assertNotIn(b'src="/assets/avatar-yeop.webp"', output["index.html"])

    def test_versioned_assets_are_release_scoped(self):
        original = b'<head><link href="/assets/site.css"><link href="/assets/favicon.svg"><script src="/assets/site.js"></script></head>'
        rid, output = release_files(SHA, {"index.html": original})
        self.assertEqual(rid, RID)
        self.assertEqual(output["index.html"].count(b'"/_portfolio_releases/'), 3)
        self.assertIn(b'name="portfolio-release" content="' + SHA.encode(), output["index.html"])


if __name__ == "__main__":
    unittest.main()
