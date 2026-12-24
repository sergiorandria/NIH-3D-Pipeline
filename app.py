#!/usr/bin/env python3
"""Minimal NIH 3D search/download API. Stdlib only, no dependencies.

Run: python3 app.py            (port from $PORT, default 8000)

Endpoints:
  GET /health
  GET /search?q=protein&limit=10&offset=0
  GET /files?q=protein&limit=5&format=glb     entries + downloadable file URLs
  GET /entry/3DPX-023487   (or /entry/23487)  one entry + all its files

Upstream (undocumented NIH 3D v2 endpoints, verified live 2026-12):
  - search: Next server action "discoverSearch" on https://3d.nih.gov/discover
  - entry:  GET https://3d.nih.gov/api/entries/<entryId>
  - files:  https://3d.nih.gov/api/submissions/<id>/runs/<runId>/output-files/<fileId>
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = "https://3d.nih.gov"
ACTION = "40d68f1011a249df6b50265f4d6e0ec85df20c2d6b"  # discoverSearch
TIMEOUT = 30
_cache = {}  # url -> (expires_at, bytes)


def fetch(url, data=None, headers=None):
    hit = _cache.get(url)
    if hit and hit[0] > time.time() and data is None:
        return hit[1]
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": "nih3d-pipeline/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        body = r.read()
    if data is None:
        _cache[url] = (time.time() + 3600, body)
    return body


def search(q, limit=10, offset=0):
    """NIH discover search. q is inserted raw like the NIH frontend does;
    strip double quotes to avoid breaking the Lucene-style query."""
    q = (q or "").replace('"', "").strip()
    cond = 'type:entry AND submissionstatus:"Published"'
    if q:
        cond += f" AND {q}"
    query = f"{cond}?start={offset}&size={limit}"
    raw = fetch(f"{BASE}/discover", data=json.dumps([query]).encode(), headers={
        "Content-Type": "text/plain;charset=UTF-8",
        "Accept": "text/x-component",
        "Next-Action": ACTION,
    }).decode("utf-8", "ignore")
    # RSC flight stream: result object may start mid-line (after template
    # chunks, no newline). Locate '{"status"' and decode one JSON value.
    idx = raw.find('{"status"')
    if idx >= 0:
        obj, _ = json.JSONDecoder().raw_decode(raw[idx:])
        hits = obj["hits"]
        return hits["found"], [summarize_hit(h) for h in hits["hit"]]
    raise RuntimeError("unexpected upstream search response")


def summarize_hit(hit):
    f = hit.get("fields", {})
    get = lambda k: (f.get(k) or [None])[0]
    eid = get("id")
    return {
        "id": int(eid) if eid and str(eid).isdigit() else eid,
        "threedpx_id": get("threedpxid"),
        "title": get("title"),
        "category": get("category"),
        "license": get("license"),
        "keywords": get("keywords"),
        "has_mesh": get("hasmesh") == "true",
        "published_date": get("publisheddate"),
        "url": f"{BASE}/entries/{get('threedpxid')}" if get("threedpxid") else None,
    }


def entry_files(entry_id):
    """Latest published submission's output files with direct download URLs."""
    data = json.loads(fetch(f"{BASE}/api/entries/{entry_id}"))
    subs = [s for s in data.get("submissions") or []
            if s.get("submissionStatus") == "Published"] or data.get("submissions") or []
    if not subs:
        return data, None, []
    sub = max(subs, key=lambda s: s.get("publishedDate") or "")
    files, seen = [], set()
    for run in sub.get("workflowRuns") or []:
        for f in run.get("outputFiles") or []:
            if f["fileId"] in seen:
                continue
            seen.add(f["fileId"])
            name = f.get("name") or ""
            files.append({
                "name": name,
                "format": name.rsplit(".", 1)[-1].lower() if "." in name else None,
                "type": f.get("fileType"),
                "size_bytes": f.get("fileSize"),
                "download_url": f"{BASE}/api/submissions/{sub['submissionId']}"
                                f"/runs/{run['prefectRunId']}/output-files/{f['fileId']}",
            })
    return data, sub, files


def entry_summary(entry_id, fmt=None):
    data, sub, files = entry_files(entry_id)
    if fmt:
        files = [f for f in files if f["format"] == fmt.lower()]
    md = (sub or {}).get("metadata") or {}
    return {
        "id": data.get("entryId"),
        "threedpx_id": data.get("threedpxId"),
        "title": md.get("title"),
        "category": data.get("category"),
        "license": md.get("license"),
        "keywords": data.get("keywords"),
        "version": (sub or {}).get("version"),
        "url": f"{BASE}/entries/{data.get('threedpxId')}",
        "files": files,
    }


def resolve_id(raw):
    raw = str(raw)
    m = re.fullmatch(r"(?:3DPX-)?(\d+)", raw, re.I)
    if not m:
        raise ValueError(f"bad entry id: {raw!r} (want 23487 or 3DPX-023487)")
    return int(m.group(1))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/health"):
                self.send_json({"service": "nih3d-pipeline", "status": "ok",
                                "endpoints": ["/search?q=", "/files?q=", "/entry/<id>"]})
            elif u.path == "/search":
                limit = min(int(qs.get("limit", 10)), 100)
                offset = int(qs.get("offset", 0))
                total, entries = search(qs.get("q", ""), limit, offset)
                self.send_json({"query": qs.get("q", ""), "total": total,
                                "limit": limit, "offset": offset, "entries": entries})
            elif u.path == "/files":
                limit = min(int(qs.get("limit", 5)), 25)
                total, hits = search(qs.get("q", ""), limit, int(qs.get("offset", 0)))
                out = []
                for h in hits:
                    try:
                        out.append(entry_summary(h["id"], qs.get("format")))
                    except Exception:
                        continue
                self.send_json({"query": qs.get("q", ""), "total": total,
                                "returned": len(out), "format": qs.get("format"),
                                "entries": out})
            elif u.path.startswith("/entry/"):
                self.send_json(entry_summary(resolve_id(u.path[7:].strip("/")),
                                              qs.get("format")))
            else:
                self.send_json({"error": "not found"}, 404)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:
            self.send_json({"error": f"upstream error: {e}"}, 502)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"NIH 3D API on http://0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
