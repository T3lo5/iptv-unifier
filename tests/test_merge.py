import json
import tempfile
import unittest
from pathlib import Path

from merge import BASE, Discovery, build, merge, parse_m3u, stream_key

SOURCE = {"id":"test","url":"https://iptv-org.github.io/iptv/index.m3u"}
A = "https://example.org/a.m3u8"
B = "https://example.org/b.m3u8"
C = "https://example.org/c.m3u8"
def playlist(*rows):
    return "#EXTM3U\n" + "".join(f"#EXTINF:-1 {attrs},{name}\n{url}\n" for attrs,name,url in rows)

class Tests(unittest.TestCase):
    def test_bom_commas_metadata(self):
        data, errors = parse_m3u("\ufeff"+playlist(('tvg-id="A.br" tvg-logo="https://example.org/logo.png" group-title="News;General"','A, TV',A)), SOURCE)
        self.assertEqual(errors,0)
        self.assertEqual(data[0].name,"A, TV")
        self.assertEqual(data[0].categories,{"News","General"})
        self.assertEqual(data[0].attrs["tvg-id"],"A.br")
    def test_reject_html_hls(self):
        for data in ("<html>403</html>", "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\nsegment.ts"):
            with self.assertRaises(ValueError):
                parse_m3u(data,SOURCE)
    def test_invalid_and_orphan(self):
        text=playlist(('',"A",A),('',"Bad","file:///etc/passwd"))+"#EXTINF:-1,Missing\n"
        entries, errors=parse_m3u(text,SOURCE)
        self.assertEqual((len(entries),errors),(1,2))
    def test_identity_and_transitive_url(self):
        data,_=parse_m3u(playlist(('tvg-id="A.br"','A',A),('tvg-id="A.br"','A HD',B),('','Different',B),('','A',C)),SOURCE)
        self.assertEqual(sorted(map(len,merge(data))),[1,3])
    def test_no_homonym_without_country(self):
        data,_=parse_m3u(playlist(('','News',A),('','News',B)),SOURCE)
        self.assertEqual(len(merge(data)),2)
    def test_discovery_restricts_host(self):
        d=Discovery("https://www.free-codecs.com/app/iptv-finder/playlist/")
        d.feed('<a href="?cat=education">Edu</a><a href="https://evil.example/?cat=unsafe">bad</a><a href="../data/ready/science.m3u">Science</a>')
        self.assertEqual(d.categories,{"education"})
        self.assertEqual(d.direct,{BASE+"science.m3u"})
    def test_build_gates_publication(self):
        config={"sources":[SOURCE],"discovery":"https://www.free-codecs.com/app/iptv-finder/playlist/","known_categories":[]}
        def fetch(u):
            return "" if u==config["discovery"] else playlist(('tvg-id="A.br" tvg-logo="https://example.org/a.png" group-title="News"','A',A),('tvg-id="A.br"','A other',B))
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"public"
            report,ready=build(config,{"approved":[]},out,fetch=fetch)
            self.assertFalse(ready)
            self.assertFalse((out/"tv.m3u").exists())
            self.assertEqual(report["candidate_groups"],1)
            report,ready=build(config,{"approved":[{"sha256":stream_key(A),"evidence":"fixture only"}]},out,fetch=fetch)
            self.assertTrue(ready)
            m3u=(out/"tv.m3u").read_text()
            self.assertIn(A,m3u)
            self.assertNotIn(B,m3u)
            self.assertTrue((out/"news-tv.m3u").exists())
            self.assertEqual(report["approved_channels"],1)
    def test_missing_reviewed_stream_blocks(self):
        config={"sources":[SOURCE],"discovery":"https://www.free-codecs.com/app/iptv-finder/playlist/","known_categories":[]}
        with tempfile.TemporaryDirectory() as tmp:
            report,ready=build(config,{"approved":[{"sha256":stream_key(B),"evidence":"fixture"}]},Path(tmp),fetch=lambda u: playlist(('','A',A)))
            self.assertFalse(ready)
            self.assertEqual(report["missing_approvals"],1)
    def test_source_trust_preserves_stream_tokens_and_blocks_explicit_secrets(self):
        cfg={"sources":[SOURCE],"discovery":"https://www.free-codecs.com/app/iptv-finder/playlist/","known_categories":[]}
        def fetch(url):
            return "" if url==cfg["discovery"] else playlist(('','A',A),('','B',B),('','Token',C+"?token=public-stream&signature=abc&expires=123"),('','Secret',C+"?password=private"))
        approvals={"approved":[],"trusted_sources":[{"id":"test","evidence":"fixture"}],"blocked":[stream_key(B)]}
        with tempfile.TemporaryDirectory() as tmp:
            report,ready=build(cfg,approvals,Path(tmp),fetch=fetch)
            self.assertTrue(ready)
            self.assertEqual(report["approved_channels"],2)
            self.assertEqual(report["blocked_or_untrusted_entries"],2)
            self.assertIn("?token=public-stream&signature=abc&expires=123",(Path(tmp)/"tv.m3u").read_text())
            self.assertNotIn("password=private",(Path(tmp)/"tv.m3u").read_text())
    def test_failed_trusted_initial_source_blocks(self):
        cfg={"sources":[SOURCE],"discovery":"https://www.free-codecs.com/app/iptv-finder/playlist/","known_categories":[]}
        approvals={"approved":[],"trusted_sources":[{"id":"test","evidence":"fixture"}]}
        with tempfile.TemporaryDirectory() as tmp:
            report,ready=build(cfg,approvals,Path(tmp),fetch=lambda u:"error")
            self.assertFalse(ready)
            self.assertFalse(report["status_publishable"])
            self.assertEqual(report["trusted_source_failures"],["test"])
    def test_approval_cannot_be_blank(self):
        from merge import approved_urls
        with self.assertRaises(ValueError):
            approved_urls({"approved":[{"sha256":stream_key(A),"evidence":""}]})

if __name__=="__main__":
    unittest.main()
