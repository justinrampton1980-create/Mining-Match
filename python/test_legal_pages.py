"""Tests for the legal pages builder. Run: python -m unittest -v test_legal_pages"""
import unittest

import legal_pages as pp

SAMPLE = """# Mining Match privacy policy (draft)

Notes for the founder, not published.

# Privacy policy

Last updated: [date].

## 1. Who we are

We are <Mining & Co>.
Email: [privacy@example]
Post: 1 Pit Rd

- **Employers.** They see profiles.
- Service providers:
  - hosting in [Sydney]
  - email
- Courts, when the law requires it.

| Information | How long |
|---|---|
| Backups | 14 days |

Complain to oaic.gov.au, 1300 363 992.

# Appendix A: notes for your lawyer

Secret note.
"""


class Builder(unittest.TestCase):
    def test_published_pages_match_their_documents(self):
        # If this fails, a document was edited without rebuilding its page: run `python -m legal_pages`.
        for page in pp.PAGES:
            with self.subTest(page=page.output.name):
                self.assertEqual(page.output.read_text(encoding="utf-8"),
                                 pp.build(page.source.read_text(encoding="utf-8"), page))
        self.assertEqual(pp.main(["--check"]), 0)

    def test_terms_page_and_version(self):
        page = pp.TERMS.output.read_text(encoding="utf-8")
        self.assertIn("<title>Candidate terms | Mining Match</title>", page)
        self.assertIn('<h1 id="candidate-terms-of-use">Candidate terms of use</h1>', page)
        self.assertNotIn("Appendix", page)
        self.assertIsInstance(pp.candidate_terms_version(), int)
        self.assertGreaterEqual(pp.candidate_terms_version(), 1)
        self.assertEqual(pp.version_of("# Candidate terms of use\n\nVersion 7. Last updated: today.\n",
                                       "# Candidate terms of use"), 7)
        with self.assertRaises(ValueError):
            pp.version_of("# Candidate terms of use\n\nNo version here.\n", "# Candidate terms of use")

    def test_only_the_policy_itself_is_published(self):
        page = pp.build(SAMPLE)
        self.assertIn('<h1 id="privacy-policy">Privacy policy</h1>', page)
        self.assertNotIn("Notes for the founder", page)
        self.assertNotIn("Secret note", page)
        self.assertNotIn("Appendix", page)

    def test_text_is_escaped_and_formatted(self):
        body = pp.to_html(pp.published_part(SAMPLE))
        self.assertIn("We are &lt;Mining &amp; Co&gt;.<br>", body)
        self.assertIn('Email: <span class="placeholder">[privacy@example]</span><br>\nPost: 1 Pit Rd', body)
        self.assertIn('<h2 id="who-we-are">1. Who we are</h2>', body)
        self.assertIn("<li><strong>Employers.</strong> They see profiles.</li>", body)
        self.assertIn('<li>Service providers:<ul>\n<li>hosting in <span class="placeholder">[Sydney]</span></li>\n'
                      '<li>email</li>\n</ul></li>\n<li>Courts, when the law requires it.</li>', body)
        self.assertIn("<thead><tr><th>Information</th><th>How long</th></tr></thead>", body)
        self.assertIn("<tr><td>Backups</td><td>14 days</td></tr>", body)
        self.assertNotIn("---", body)
        self.assertIn('<a href="https://oaic.gov.au">oaic.gov.au</a>, 1300 363 992.', body)

    def test_draft_notice_only_while_placeholders_remain(self):
        self.assertIn("<strong>Draft.</strong>", pp.build(SAMPLE))
        finished = SAMPLE.replace("[date]", "1 December 2026").replace("[privacy@example]", "privacy@mm.example") \
                         .replace("[Sydney]", "Sydney")
        page = pp.build(finished)
        self.assertNotIn("<strong>Draft.</strong>", page)
        self.assertNotIn('class="placeholder"', page)

    def test_page_frame_has_no_inline_scripts_or_styles(self):
        page = pp.build(SAMPLE)
        self.assertNotIn("<script", page)
        self.assertNotIn("style=", page)
        self.assertIn('<link rel="stylesheet" href="/assets/app.css">', page)

    def test_missing_heading_is_an_error(self):
        with self.assertRaises(ValueError):
            pp.build("# Something else\n\nText.")


if __name__ == "__main__":
    unittest.main()
