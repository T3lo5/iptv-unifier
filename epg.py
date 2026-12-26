"""Build XMLTV from explicitly approved sources and licensed TVmaze schedules."""
import gzip
import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener

LIMIT = 64 * 1024 * 1024
TVMAZE = "https://api.tvmaze.com/schedule"
TVMAZE_CREDIT = "TVmaze — https://www.tvmaze.com/api — CC BY-SA 4.0: https://creativecommons.org/licenses/by-sa/4.0/"
UTC = timezone.utc

def safe_url(url, hosts):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in hosts and not p.username and not p.password and p.port in (None, 443)

def fetch_bytes(url, hosts):
    if not safe_url(url, hosts):
        raise ValueError("EPG host not approved")
    class Guard(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not safe_url(newurl, hosts):
                raise ValueError("EPG redirect not approved")
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    with build_opener(Guard()).open(Request(url, headers={"User-Agent":"IPTV-Unifier/0.2 (github.com/T3lo5/iptv-unifier)"}), timeout=20) as response:
        raw = response.read(LIMIT+1)
    if len(raw)>LIMIT:
        raise ValueError("EPG exceeds size limit")
    return raw

def parse_xml(raw):
    if len(raw)>LIMIT:
        raise ValueError("EPG exceeds size limit")
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
            raw=f.read(LIMIT+1)
    if len(raw)>LIMIT:
        raise ValueError("expanded EPG exceeds size limit")
    # UTF-8 only: prevent encoded entity declarations bypassing the check.
    text=raw.decode("utf-8-sig")
    if "\x00" in text or re.search(r"<!ENTITY|<!DOCTYPE[^>]*\[",text,re.I):
        raise ValueError("EPG entities/internal DTD not allowed")
    # XMLTV commonly contains an external DOCTYPE; do not load it.
    text=re.sub(r'<!DOCTYPE\s+tv\s+(?:SYSTEM\s+["\'][^"\']+["\']|PUBLIC\s+["\'][^"\']+["\']\s+["\'][^"\']+["\'])\s*>','',text,flags=re.I)
    if re.search(r"<!DOCTYPE",text,re.I):
        raise ValueError("unsupported DOCTYPE")
    root=ET.fromstring(text)
    if root.tag!="tv":
        raise ValueError("not XMLTV")
    return root

def xml_time(s):
    # XMLTV permits dates with no offset (UTC by specification), only full times accepted.
    s=(s or "").strip()
    if not re.fullmatch(r"\d{14}(?: [+-]\d{4})?",s):
        raise ValueError("invalid XMLTV time")
    return datetime.strptime(s if " " in s else s+" +0000","%Y%m%d%H%M%S %z").astimezone(UTC)

def stamp(d):
    return d.astimezone(UTC).strftime("%Y%m%d%H%M%S +0000")

def collect_xml(root, targets, now, days, aliases):
    result=[]
    declared={n.get("id") for n in root.findall("channel")}
    for p in root.findall("programme"):
        raw_id=p.get("channel")
        cid=aliases.get(raw_id,raw_id)
        if raw_id not in declared or cid not in targets:
            continue
        try:
            start=xml_time(p.get("start"))
            stop=xml_time(p.get("stop"))
        except (ValueError,TypeError):
            continue
        title=p.findtext("title")
        if not title or not title.strip() or stop<=start or stop<=now or start>=now+timedelta(days=days):
            continue
        item=ET.Element("programme",{"channel":cid,"start":stamp(start),"stop":stamp(stop)})
        # Keep only guide fields that have been reviewed for redistribution, no images or links from untrusted XML.
        for child in p:
            if child.tag in {"title","sub-title","desc","category","episode-num"} and child.text:
                attrs={k:v for k,v in child.attrib.items() if k in {"lang","system"}}
                ET.SubElement(item,child.tag,attrs).text=child.text
        result.append(item)
    return result

def collect_tvmaze(rows, targets, bindings, now, days):
    result=[]
    for row in rows:
        show=row.get("show") or (row.get("_embedded") or {}).get("show") or {}
        network=show.get("network") or {}
        # A web channel or ambiguous network must never match a linear channel.
        network_id=network.get("id")
        if network_id not in bindings:
            continue
        cid=bindings[network_id]
        if cid not in targets:
            continue
        try:
            start=datetime.fromisoformat(row["airstamp"].replace("Z","+00:00"))
            if start.tzinfo is None:
                continue
            runtime=row.get("runtime")
            if not isinstance(runtime,int) or isinstance(runtime,bool) or not 0<runtime<=1440:
                continue
            stop=start+timedelta(minutes=runtime)
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
        if stop<=now or start>=now+timedelta(days=days) or not show.get("name"):
            continue
        p=ET.Element("programme",{"channel":cid,"start":stamp(start),"stop":stamp(stop)})
        ET.SubElement(p,"title").text=show["name"]
        if row.get("name"):
            ET.SubElement(p,"sub-title").text=row["name"]
        s,e=row.get("season"),row.get("number")
        if isinstance(s,int) and isinstance(e,int) and s>0 and e>0:
            ET.SubElement(p,"episode-num",{"system":"xmltv_ns"}).text=f"{s-1}.{e-1}."
        ET.SubElement(p,"url").text=row.get("url") or "https://www.tvmaze.com/"
        result.append(p)
    return result

def network_key(value):
    # Strip only technical suffixes; keep regional and brand distinctions.
    value=re.sub(r"\s*\((?:[0-9]{3,4}p|[0-9]{3,4}i|HD|SD|FHD|UHD)\)", "", value, flags=re.I)
    value=re.sub(r"\s*\[(?:Not 24/7|Geo-blocked)\]", "", value, flags=re.I)
    return "".join(c for c in unicodedata.normalize("NFKD",value).casefold() if c.isalnum())

def automatic_bindings(entries, rows):
    keys={}
    for e in entries:
        cid=e.attrs.get("tvg-id","")
        m=re.fullmatch(r"(.+)\.([a-zA-Z]{2})(?:@[^ ]+)?",cid)
        if not m:
            continue
        country=m.group(2).upper()
        for name in {e.name,e.attrs.get("tvg-name","")}:
            key=network_key(name)
            if key:
                keys.setdefault((country,key),set()).add(cid)
    # Require exact country+normalized name; never guess with fuzzy similarity.
    bindings={}
    ambiguous=set()
    for row in rows:
        show=row.get("show") or (row.get("_embedded") or {}).get("show") or {}
        n=show.get("network") or {}
        country=(n.get("country") or {}).get("code")
        nid=n.get("id")
        if not isinstance(nid,int) or not n.get("name") or not isinstance(country,str):
            continue
        found=keys.get((country.upper(),network_key(n["name"])),set())
        if len(found)!=1:
            continue
        cid=next(iter(found))
        if nid in bindings and bindings[nid]!=cid:
            ambiguous.add(nid)
        bindings[nid]=cid
    return {k:v for k,v in bindings.items() if k not in ambiguous}

def build_epg(entries, config, out, fetch=fetch_bytes, now=None):
    now=now or datetime.now(UTC)
    days=config.get("days",3)
    if not isinstance(days,int) or not 1<=days<=7:
        raise ValueError("EPG days must be 1..7")
    targets={e.attrs["tvg-id"]:e.name for e in entries if e.attrs.get("tvg-id")}
    programme={}
    statuses=[]
    credits=[]
    def add(items):
        for item in items:
            key=(item.get("channel"),item.get("start"))
            programme.setdefault(key,item) # sources ordered by priority
    for source in config.get("xmltv_sources",[]):
        sid=source.get("id","unnamed")
        try:
            if not source.get("evidence","").strip() or not source.get("license","").strip():
                raise ValueError("source not reviewed")
            # Explicit host allowlist from reviewed configuration, not redirects discovered in feed.
            hosts=set(source["hosts"])
            if not targets:
                statuses.append({"id":sid,"status":"no_published_channels"})
                continue
            root=parse_xml(fetch(source["url"],hosts))
            items=collect_xml(root,targets,now,days,source.get("aliases",{}))
            add(items)
            statuses.append({"id":sid,"status":"valid","programmes":len(items)})
            if items:
                credits.append(f'{sid}: {source["license"]} — {source["evidence"]}')
        except Exception as exc:
            statuses.append({"id":sid,"status":"failed","error":type(exc).__name__})
    tvmaze=config.get("tvmaze",{})
    mappings=tvmaze.get("mappings",[])
    by_country={}
    # Only manual, verified mapping from broadcast network ID to exact playlist ID.
    for mapping in mappings:
        if mapping.get("tvg_id") not in targets:
            continue
        country=mapping.get("country","")
        nid=mapping.get("network_id")
        if not re.fullmatch(r"[A-Z]{2}",country) or not isinstance(nid,int) or nid<=0 or not mapping.get("evidence","").strip():
            raise ValueError("TVmaze mapping needs country, network ID and evidence")
        existing=by_country.setdefault(country,{})
        if nid in existing and existing[nid]!=mapping["tvg_id"]:
            raise ValueError("ambiguous TVmaze network mapping")
        existing[nid]=mapping["tvg_id"]
    auto_count=0
    if tvmaze.get("enabled",False) and tvmaze.get("auto_match",False) and targets:
        try:
            rows=json.loads(fetch(TVMAZE+"/full",{"api.tvmaze.com"}))
            if not isinstance(rows,list):
                raise ValueError("invalid TVmaze response")
            bindings=automatic_bindings(entries,rows)
            auto_count=len(bindings)
            # Curated mappings take precedence over an automatic match.
            for manual in by_country.values():
                bindings.update(manual)
            items=collect_tvmaze(rows,targets,bindings,now,days)
            add(items)
            statuses.append({"id":"tvmaze-full","status":"valid","programmes":len(items),"automatic_network_matches":auto_count})
            if items and TVMAZE_CREDIT not in credits:
                credits.append(TVMAZE_CREDIT)
        except Exception as exc:
            statuses.append({"id":"tvmaze-full","status":"failed","error":type(exc).__name__})
    if tvmaze.get("enabled",False):
        for country, bindings in sorted(by_country.items()):
            for offset in range(-1,days+1):
                date=(now+timedelta(days=offset)).date().isoformat()
                try:
                    url=TVMAZE+"?"+urlencode({"country":country,"date":date})
                    rows=json.loads(fetch(url,{"api.tvmaze.com"}))
                    if not isinstance(rows,list):
                        raise ValueError("invalid TVmaze response")
                    items=collect_tvmaze(rows,targets,bindings,now,days)
                    add(items)
                    statuses.append({"id":"tvmaze-"+country+"-"+date,"status":"valid","programmes":len(items)})
                    if items and TVMAZE_CREDIT not in credits:
                        credits.append(TVMAZE_CREDIT)
                except Exception as exc:
                    statuses.append({"id":"tvmaze-"+country+"-"+date,"status":"failed","error":type(exc).__name__})
    covered={p.get("channel") for p in programme.values()}
    report={"eligible_channels":len(targets),"covered_channels":len(covered),"programmes":len(programme),
            "sources":statuses,"tvmaze_mappings":sum(map(len,by_country.values())),
            "automatic_network_matches":auto_count,"coverage":"partial; no invented programmes","credits":credits}
    if not programme:
        return report,False
    root=ET.Element("tv",{"generator-info-name":"IPTV Unifier","source-info-name":"; ".join(credits)})
    for cid in sorted(covered):
        c=ET.SubElement(root,"channel",{"id":cid})
        ET.SubElement(c,"display-name").text=targets[cid]
    for key in sorted(programme):
        root.append(programme[key])
    ET.indent(root)
    raw=ET.tostring(root,encoding="utf-8",xml_declaration=True)
    (out/"epg.xml").write_bytes(raw)
    (out/"epg.xml.gz").write_bytes(gzip.compress(raw,mtime=0))
    (out/"epg-attribution.txt").write_text("\n".join(credits)+"\n",encoding="utf-8")
    return report,True
