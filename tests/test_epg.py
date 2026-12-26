import gzip
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from merge import Entry, build, stream_key
from epg import build_epg, parse_xml, automatic_bindings, xml_bindings

NOW=datetime(2026,12,26,15,tzinfo=timezone.utc)
ENTRY=Entry("Channel A",{"tvg-id":"A.br"},"https://example.org/a.m3u8","test",{"News"})
XML=b"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE tv SYSTEM "xmltv.dtd">
<tv><channel id="source-A"><display-name>A</display-name></channel>
<channel id="X"><display-name>X</display-name></channel>
<programme channel="source-A" start="20261226120000 -0300" stop="20261226130000 -0300"><title>News</title></programme>
<programme channel="source-A" start="20261226150000 +0000" stop="20261226160000 +0000"><title>Duplicate</title></programme>
<programme channel="X" start="20261226150000 +0000" stop="20261226160000 +0000"><title>Unapproved</title></programme>
<programme channel="source-A" start="20261225110000 +0000" stop="20261225120000 +0000"><title>Past</title></programme>
</tv>"""
def xml_config():
    return {"days":3,"xmltv_sources":[{"id":"fixture","url":"https://example.org/guide.xml.gz","hosts":["example.org"],"evidence":"fixture only","license":"fixture","aliases":{"source-A":"A.br"}}]}

class EPGTests(unittest.TestCase):
    def test_xmltv_gzip_filter_utc_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            r,ready=build_epg([ENTRY],xml_config(),path,fetch=lambda *args:gzip.compress(XML),now=NOW)
            self.assertTrue(ready)
            self.assertEqual((r["covered_channels"],r["programmes"]),(1,1))
            data=(path/"epg.xml").read_bytes()
            self.assertEqual(data,gzip.decompress((path/"epg.xml.gz").read_bytes()))
            tree=ET.fromstring(data)
            p=tree.find("programme")
            self.assertEqual(p.get("start"),"20261226150000 +0000")
            self.assertEqual(p.get("channel"),"A.br")
            self.assertEqual(p.findtext("title"),"News")
            self.assertNotIn(b"Unapproved",data)
    def test_no_channels_no_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            def fetch(*args):
                self.fail("no approved channel")
            r,ready=build_epg([],xml_config(),Path(tmp),fetch=fetch,now=NOW)
            self.assertFalse(ready)
            self.assertFalse((Path(tmp)/"epg.xml").exists())
            self.assertEqual(r["covered_channels"],0)
    def test_no_evidence_no_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg=xml_config()
            cfg["xmltv_sources"][0]["evidence"]=""
            def fetch(*args):
                self.fail("no authorization")
            r,ready=build_epg([ENTRY],cfg,Path(tmp),fetch=fetch,now=NOW)
            self.assertFalse(ready)
            self.assertEqual(r["sources"][0]["status"],"failed")
    def test_bad_xml(self):
        for raw in [b"<html/>",b'<!DOCTYPE tv [<!ENTITY e "hi">]><tv>&e;</tv>']:
            with self.assertRaises(ValueError):
                parse_xml(raw)
    def test_tvmaze_matches_id_not_name(self):
        cfg={"days":1,"tvmaze":{"enabled":True,"mappings":[{"country":"BR","network_id":7,"tvg_id":"A.br","evidence":"fixture"}]}}
        def row(nid,runtime=30):
            return {"airstamp":"2026-12-26T15:00:00Z","runtime":runtime,"name":"Episode","show":{"name":"Series","network":{"id":nid}}}
        with tempfile.TemporaryDirectory() as tmp:
            r,ready=build_epg([ENTRY],cfg,Path(tmp),fetch=lambda *args:json.dumps([row(7),row(8),row(7,None)]).encode(),now=NOW)
            self.assertTrue(ready)
            self.assertEqual(r["programmes"],1)
            self.assertIn("CC BY-SA",(Path(tmp)/"epg-attribution.txt").read_text())
    def test_auto_exact_country_and_ambiguous(self):
        entry=Entry("Channel A (1080p)",{"tvg-id":"A.br@HD"},"https://example.org/a","test")
        def row(nid,country,name):
            return {"_embedded":{"show":{"network":{"id":nid,"name":name,"country":{"code":country}}}}}
        rows=[row(7,"BR","Channel A"),row(8,"US","Channel A"),row(9,"BR","Channel A News")]
        self.assertEqual(automatic_bindings([entry],rows),{7:"A.br@HD"})
        other=Entry("Channel A",{"tvg-id":"Another.br"},"https://example.org/b","test")
        self.assertEqual(automatic_bindings([entry,other],rows),{})
    def test_xml_country_names_variants_and_ambiguity(self):
        def entry(cid,name):
            return Entry(name,{"tvg-id":cid},"https://example.org/a","test")
        entries=[entry("A.br@SD","Channel A (720p)"),entry("A.br@HD","Channel A HD"),
                 entry("A.us","Channel A"),entry("A.br@East","Channel A East"),
                 entry("Plus.br","Plus"),entry("Plus1.br","Plus+1"),
                 entry("B.br","Other"),entry("C.br","Other")]
        root=ET.fromstring('<tv><channel id="A.br"><display-name>Channel A</display-name></channel>'
            '<channel id="2" country="br"><display-name>Plus+1 HD</display-name></channel>'
            '<channel id="3" country="br"><display-name>Other</display-name></channel>'
            '<channel id="4"><display-name>Plus</display-name></channel></tv>')
        self.assertEqual(xml_bindings(root,entries,{"match_variants":True,"match_names":True}),
                         {"A.br":{"A.br@SD","A.br@HD"},"2":{"Plus1.br"}})
    def test_facts_only_and_overlap(self):
        cfg=xml_config()
        cfg["xmltv_sources"][0]["facts_only"]=True
        raw=XML.replace(b"<title>News</title>",b"<title>News</title><desc>Do not copy</desc>")
        raw=raw.replace(b"</tv>",b'<programme channel="source-A" start="20261226153000 +0000" stop="20261226163000 +0000"><title>Overlap</title></programme></tv>')
        with tempfile.TemporaryDirectory() as tmp:
            r,ready=build_epg([ENTRY],cfg,Path(tmp),fetch=lambda *args:raw,now=NOW)
            self.assertTrue(ready)
            self.assertEqual(r["programmes"],1)
            data=(Path(tmp)/"epg.xml").read_bytes()
            self.assertNotIn(b"Do not copy",data)
            self.assertNotIn(b"Overlap",data)
            self.assertEqual(r["by_country"],{"br":1})
    def test_m3u_epg_header_and_status(self):
        config={"sources":[{"id":"test","url":"https://iptv-org.github.io/iptv/index.m3u"}],
                "discovery":"https://www.free-codecs.com/app/iptv-finder/playlist/","known_categories":[]}
        def fetch(url):
            return "" if url==config["discovery"] else '#EXTM3U\n#EXTINF:-1 tvg-id="A.br",Channel A\n'+ENTRY.url+'\n'
        # Relative to actual clock, so the build test is durable.
        from datetime import timedelta
        start=datetime.now(timezone.utc)-timedelta(minutes=1)
        stop=start+timedelta(hours=2)
        xml=f'<tv><channel id="A.br"><display-name>A</display-name></channel><programme channel="A.br" start="{start:%Y%m%d%H%M%S} +0000" stop="{stop:%Y%m%d%H%M%S} +0000"><title>Fixture</title></programme></tv>'.encode()
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            report,ready=build(config,{"approved":[]},out,fetch=fetch,epg_config=xml_config(),epg_fetch=lambda *args:xml)
            self.assertFalse(ready)
            self.assertTrue(report["status_publishable"])
            self.assertFalse((out/"tv.m3u").exists())
            self.assertTrue((out/"index.html").exists())
            report,ready=build(config,{"approved":[{"sha256":stream_key(ENTRY.url),"evidence":"fixture"}]},out,fetch=fetch,epg_config=xml_config(),epg_fetch=lambda *args:xml,public_base="https://example.org/iptv")
            self.assertTrue(ready)
            self.assertTrue(report["epg_ready"])
            self.assertIn('x-tvg-url="https://example.org/iptv/epg.xml.gz"',(out/"tv.m3u").read_text())
if __name__=="__main__":
    unittest.main()
