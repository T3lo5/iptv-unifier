"""Unifica índices M3U; não acessa nem retransmite os streams."""
import argparse
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from epg import build_epg

MAX_BYTES = 32 * 1024 * 1024
BASE = "https://www.free-codecs.com/app/iptv-finder/data/ready/"
HOSTS = {"iptv-org.github.io", "raw.githubusercontent.com", "www.free-codecs.com"}
ATTR = re.compile(r'([\w-]+)="([^"]*)"')
SAFE_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,49}")

def source_url_ok(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in HOSTS and not p.username and not p.password and p.port in (None, 443)

class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not source_url_ok(newurl):
            raise ValueError("redirect fora da lista de fontes")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def download(url):
    if not source_url_ok(url):
        raise ValueError("fonte não permitida")
    with build_opener(Redirect()).open(Request(url, headers={"User-Agent":"IPTV-Unifier/1.0"}), timeout=25) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("fonte excede limite")
    return data.decode("utf-8-sig")

def slug(value):
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii","ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")

def valid_stream(url):
    try:
        p = urlsplit(url)
        return p.scheme in {"https","http"} and bool(p.hostname) and not p.username and not p.password and not any(c.isspace() for c in url)
    except ValueError:
        return False

def stream_key(url):
    # Não remover query, paths ou tokens: podem distinguir feeds.
    return hashlib.sha256(url.encode()).hexdigest()

@dataclass
class Entry:
    name: str
    attrs: dict
    url: str
    source: str
    categories: set = field(default_factory=set)
    extras: tuple = ()

    @property
    def identity(self):
        tvg_id = self.attrs.get("tvg-id", "").strip().casefold()
        if tvg_id:
            return ("id", tvg_id)
        country = self.attrs.get("tvg-country", "").strip().casefold()
        # Sem país ou ID, não arriscar juntar homônimos internacionais.
        if country:
            return ("name-country", slug(self.name), country)
        return ("url", stream_key(self.url))

def split_extinf(line):
    quoted = False
    for i, c in enumerate(line):
        if c == '"':
            quoted = not quoted
        elif c == "," and not quoted:
            return line[:i], line[i+1:].strip()
    raise ValueError("EXTINF sem separador")

def parse_m3u(content, source):
    lines = content.lstrip("\ufeff").splitlines()
    if not lines or not re.match(r'^#EXTM3U(?:\s|$)', lines[0].strip()):
        raise ValueError("resposta não é uma playlist M3U")
    if any(line.startswith("#EXT-X-") for line in lines):
        raise ValueError("manifesto HLS, não índice de canais")
    entries, errors = [], 0
    pending, extras = None, []
    for raw in lines[1:]:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            if pending is not None:
                errors += 1
            try:
                meta, name = split_extinf(line)
                pending = (name, dict(ATTR.findall(meta)))
            except ValueError:
                errors += 1
                pending = None
            extras = []
        elif line.startswith("#"):
            if pending and line.startswith("#EXTVLCOPT:"):
                extras.append(line)
        elif pending:
            name, attrs = pending
            if name and valid_stream(line):
                groups = set(filter(None, (x.strip() for x in attrs.get("group-title","").split(";"))))
                if source.get("category"):
                    groups.add(source["category"])
                entries.append(Entry(name, attrs, line, source["id"], groups, tuple(extras)))
            else:
                errors += 1
            pending, extras = None, []
        else:
            errors += 1
    errors += int(pending is not None)
    if not entries:
        raise ValueError("playlist sem entradas válidas")
    return entries, errors

class Discovery(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base, self.categories, self.direct = base, set(), set()
    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        url = urljoin(self.base, href)
        p = urlsplit(url)
        if not source_url_ok(url) or p.hostname != "www.free-codecs.com":
            return
        if p.path.rstrip("/") == "/app/iptv-finder/playlist":
            for cat in parse_qs(p.query).get("cat", []):
                if SAFE_SLUG.fullmatch(cat):
                    self.categories.add(cat)
        if url.startswith(BASE) and re.fullmatch(r"[a-z0-9-]+\.m3u8?", p.path.rsplit("/",1)[-1]) and not p.query:
            self.direct.add(url)

def discovered(config, fetch=download):
    finder = Discovery(config["discovery"])
    error = None
    try:
        finder.feed(fetch(config["discovery"]))
    except Exception as exc:
        error = type(exc).__name__
    urls = finder.direct | {BASE + c + ".m3u" for c in finder.categories | set(config["known_categories"]) if SAFE_SLUG.fullmatch(c)}
    existing = {s["url"] for s in config["sources"]}
    return [
        {"id":"free-codecs-" + urlsplit(u).path.rsplit("/",1)[-1].split(".")[0],
         "url":u,"category":urlsplit(u).path.rsplit("/",1)[-1].split(".")[0].title(),
         "discovered":True}
        for u in sorted(urls-existing)
    ], error

def merge(entries):
    # Componentes conexos: URL idêntica OU identidade confiável.
    parent = list(range(len(entries)))
    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    seen = {}
    for i, entry in enumerate(entries):
        for key in (("url", entry.url), entry.identity):
            if key in seen:
                parent[root(i)] = root(seen[key])
            else:
                seen[key] = i
    groups = {}
    for i, e in enumerate(entries):
        groups.setdefault(root(i), []).append(e)
    return list(groups.values())

def trusted_sources(config):
    trusted = set()
    for item in config.get("trusted_sources", []):
        sid = item.get("id", "")
        if not SAFE_SLUG.fullmatch(sid) or not item.get("evidence","").strip():
            raise ValueError("fonte confiável exige ID e evidência")
        trusted.add(sid)
    return trusted

def safe_public_url(url):
    # Tokens e assinaturas de distribuição podem ser parte normal de um link IPTV.
    # Preserve a URL exatamente como divulgada, exceto indícios explícitos de segredos de conta.
    sensitive = {"username","password","passwd","pwd","client_secret","api_key","apikey",
                 "access_token","refresh_token","authorization","session","sessionid","x-amz-security-token"}
    p = urlsplit(url)
    if p.username or p.password:
        return False
    q = parse_qs(p.query,keep_blank_values=True)
    return not any(k.lower() in sensitive for k in q)

def approved_urls(config):
    result = set()
    for item in config["approved"]:
        key = item.get("sha256","")
        evidence = item.get("evidence","").strip()
        if not re.fullmatch(r"[a-f0-9]{64}", key) or not evidence:
            raise ValueError("aprovação exige SHA-256 e evidência de autorização")
        result.add(key)
    return result

def choose(group, allowed):
    # Apenas alternativas explicitamente autorizadas podem contribuir para a saída.
    valid = [e for e in group if stream_key(e.url) in allowed]
    if not valid:
        return None
    selected = min(valid, key=lambda e: (not bool(e.attrs.get("tvg-id")), not bool(e.attrs.get("tvg-logo")), e.url.startswith("http:"), e.source, e.url))
    attrs = dict(selected.attrs)
    categories = set(selected.categories)
    for e in valid:
        categories.update(e.categories)
        for k, v in e.attrs.items():
            if not attrs.get(k) and v:
                attrs[k] = v
    return Entry(selected.name, attrs, selected.url, selected.source, categories, selected.extras)

def clean(value):
    return str(value).replace("\r"," ").replace("\n"," ").replace('"', "'")

def write_m3u(path, entries, epg_url=None):
    with path.open("w", encoding="utf-8", newline="\n") as f:
        header = f'#EXTM3U x-tvg-url="{clean(epg_url)}" url-tvg="{clean(epg_url)}"' if epg_url else "#EXTM3U"
        f.write(header+"\n")
        for e in sorted(entries, key=lambda e:(e.name.casefold(), e.url)):
            attrs = {k:v for k,v in e.attrs.items() if k in {"tvg-id","tvg-name","tvg-logo","tvg-country","tvg-language","group-title","tvg-shift"} and (not v.startswith(("http://","https://")) or safe_public_url(v))}
            if e.categories:
                attrs["group-title"] = ";".join(sorted(e.categories, key=str.casefold))
            attr_text = " ".join(f'{k}="{clean(v)}"' for k,v in sorted(attrs.items()))
            f.write(f"#EXTINF:-1 {attr_text},{clean(e.name)}\n")
            # Opções de cabeçalho, cookies e credenciais não são publicadas.
            f.write(e.url+"\n")

def build(config, approvals, out, review=None, fetch=download, epg_config=None, public_base=None, epg_fetch=None):
    explicit = approved_urls(approvals)
    trusted = trusted_sources(approvals)
    blocked = set(approvals.get("blocked", []))
    extra, discovery_error = discovered(config, fetch)
    entries, results = [], []
    for source in config["sources"] + extra:
        try:
            data, invalid = parse_m3u(fetch(source["url"]), source)
            entries.extend(data)
            results.append({"id":source["id"],"status":"valid_m3u","entries":len(data),"invalid":invalid})
        except Exception as exc:
            results.append({"id":source["id"],"status":"failed","error":type(exc).__name__})
    # Aprovação exata antes de deduplicar impede que uma ponte não aprovada
    # una dois canais autorizados diferentes.
    approved_entries = [e for e in entries
        if stream_key(e.url) not in blocked and safe_public_url(e.url)
        and (stream_key(e.url) in explicit or e.source in trusted
             or ("free-codecs" in trusted and e.source.startswith("free-codecs-")))]
    allowed = {stream_key(e.url) for e in approved_entries}
    groups = merge(entries)
    selected = [choose(g, allowed) for g in merge(approved_entries)]
    missing = (explicit-blocked)-allowed
    trusted_failed = [r["id"] for r in results if r["status"] == "failed"
        and any(s["id"]==r["id"] for s in config["sources"])
        and (r["id"] in trusted or ("free-codecs" in trusted and r["id"].startswith("free-codecs-")))]
    deployment_blocked = bool(missing or trusted_failed)
    report = {"sources":results,"discovery_error":discovery_error,"input_entries":len(entries),
              "candidate_groups":len(groups),"duplicate_entries":len(entries)-len(groups),
              "approved_channels":len(selected),"missing_approvals":len(missing),
              "stream_playback_checked":False,"authorization":"source-level trust (not individual certification); optional exact URL approvals",
              "trusted_source_failures":trusted_failed,"blocked_or_untrusted_entries":len(entries)-len(approved_entries)}
    out.mkdir(parents=True, exist_ok=True)
    if review:
        review.mkdir(parents=True, exist_ok=True)
        candidates = [{"name":e.name,"source":e.source,"url":e.url,"sha256":stream_key(e.url),
                       "tvg_id":e.attrs.get("tvg-id",""),"categories":sorted(e.categories)}
                      for e in entries]
        (review/"candidates.json").write_text(json.dumps(candidates,ensure_ascii=False,indent=2),encoding="utf-8")
    # Sem dados aprovados, gerar só status. Se faltarem aprovações, não implantar.
    epg_url = None
    epg_ready = False
    if epg_config is not None:
        kwargs = {"fetch":epg_fetch} if epg_fetch is not None else {}
        report["epg"], epg_ready = build_epg(selected if not deployment_blocked else [], epg_config, out, **kwargs)
        if epg_ready and public_base:
            p = urlsplit(public_base)
            if p.scheme != "https" or not p.hostname or p.username or p.password or p.query or p.fragment:
                raise ValueError("base de publicação inválida")
            epg_url = public_base.rstrip("/") + "/epg.xml.gz"
    report["playlist_ready"] = bool(selected and not deployment_blocked)
    report["epg_ready"] = epg_ready
    report["status_publishable"] = not deployment_blocked
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n", encoding="utf-8")
    if not selected or deployment_blocked:
        (out/"index.html").write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>IPTV Unifier</title><h1>IPTV Unifier</h1><p>Playlist ainda indisponível: aguardando revisão de autorização.</p><a href="report.json">Relatório de fontes</a></html>',encoding="utf-8")
        return report, False
    write_m3u(out/"tv.m3u", selected, epg_url)
    categories = {}
    for e in selected:
        for cat in e.categories or {"Other"}:
            key = slug(cat)
            if key:
                categories.setdefault(key, []).append(e)
    for category, channels in categories.items():
        write_m3u(out/(category+"-tv.m3u"), channels, epg_url)
    epg_links = ' | <a href="epg.xml">EPG XML</a> | <a href="epg.xml.gz">EPG compactado</a> | <a href="epg-attribution.txt">Créditos EPG</a>' if epg_ready else ' | EPG ainda sem programação autorizada'
    (out/"index.html").write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>IPTV Unifier</title><h1>IPTV Unifier</h1><a href="tv.m3u">Lista geral</a> | <a href="report.json">Relatório</a>'+epg_links+'</html>',encoding="utf-8")
    return report, True

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sources", type=Path, default=Path("sources.json"))
    p.add_argument("--approvals", type=Path, default=Path("approvals.json"))
    p.add_argument("--out", type=Path, default=Path("public"))
    p.add_argument("--review", type=Path)
    p.add_argument("--epg-config", type=Path, default=Path("epg_sources.json"))
    p.add_argument("--public-base")
    p.add_argument("--require-publishable", action="store_true")
    args = p.parse_args()
    report, ready = build(json.loads(args.sources.read_text()), json.loads(args.approvals.read_text()), args.out, args.review, epg_config=json.loads(args.epg_config.read_text()), public_base=args.public_base)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    print("Publicável:", ready)
    return int(args.require_publishable and not ready)

if __name__ == "__main__":
    sys.exit(main())
