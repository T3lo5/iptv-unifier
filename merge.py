"""Unifica índices M3U; não acessa nem retransmite os streams."""
import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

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

def write_m3u(path, entries):
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("#EXTM3U\n")
        for e in sorted(entries, key=lambda e:(e.name.casefold(), e.url)):
            attrs = dict(e.attrs)
            if e.categories:
                attrs["group-title"] = ";".join(sorted(e.categories, key=str.casefold))
            attr_text = " ".join(f'{k}="{clean(v)}"' for k,v in sorted(attrs.items()))
            f.write(f"#EXTINF:-1 {attr_text},{clean(e.name)}\n")
            # Opções de cabeçalho, cookies e credenciais não são publicadas.
            f.write(e.url+"\n")

def build(config, approvals, out, review=None, fetch=download):
    allowed = approved_urls(approvals)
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
    approved_entries = [e for e in entries if stream_key(e.url) in allowed]
    groups = merge(entries)
    selected = [choose(g, allowed) for g in merge(approved_entries)]
    found = {stream_key(e.url) for e in approved_entries}
    missing = allowed-found
    report = {"sources":results,"discovery_error":discovery_error,"input_entries":len(entries),
              "candidate_groups":len(groups),"duplicate_entries":len(entries)-len(groups),
              "approved_channels":len(selected),"missing_approvals":len(missing),
              "stream_playback_checked":False,"authorization":"manual evidence per exact URL"}
    out.mkdir(parents=True, exist_ok=True)
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n", encoding="utf-8")
    if review:
        review.mkdir(parents=True, exist_ok=True)
        candidates = [{"name":e.name,"source":e.source,"url":e.url,"sha256":stream_key(e.url),
                       "tvg_id":e.attrs.get("tvg-id",""),"categories":sorted(e.categories)}
                      for e in entries]
        (review/"candidates.json").write_text(json.dumps(candidates,ensure_ascii=False,indent=2),encoding="utf-8")
    # Não sobrescrever uma publicação existente com resultado parcial ou vazio.
    if not selected or missing:
        return report, False
    write_m3u(out/"tv.m3u", selected)
    categories = {}
    for e in selected:
        for cat in e.categories or {"Other"}:
            key = slug(cat)
            if key:
                categories.setdefault(key, []).append(e)
    for category, channels in categories.items():
        write_m3u(out/(category+"-tv.m3u"), channels)
    (out/"index.html").write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>IPTV Unifier</title><h1>IPTV Unifier</h1><a href="tv.m3u">Lista geral</a> | <a href="report.json">Relatório</a></html>',encoding="utf-8")
    return report, True

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sources", type=Path, default=Path("sources.json"))
    p.add_argument("--approvals", type=Path, default=Path("approvals.json"))
    p.add_argument("--out", type=Path, default=Path("public"))
    p.add_argument("--review", type=Path)
    p.add_argument("--require-publishable", action="store_true")
    args = p.parse_args()
    report, ready = build(json.loads(args.sources.read_text()), json.loads(args.approvals.read_text()), args.out, args.review)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    print("Publicável:", ready)
    return int(args.require_publishable and not ready)

if __name__ == "__main__":
    sys.exit(main())
