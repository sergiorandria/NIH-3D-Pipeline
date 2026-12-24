# NIH-3D-Pipeline

Minimal API to find 3D models on [NIH 3D](https://3d.nih.gov) (12,000+ bioscientific /
medical models) by text query and get direct download URLs for all files of each match —
built for collecting AI-training data.

Stdlib-only Python. No dependencies, no API key.

## Run

```bash
python3 app.py            # PORT env var overrides default 8000
```

## Endpoints

| Endpoint | Description |
|---|---|
| `GET /health` | Liveness |
| `GET /search?q=protein&limit=10&offset=0` | Matching entries (id, title, category, license…) |
| `GET /files?q=protein&limit=5&format=glb` | Entries + every file of the latest version, with direct `download_url`s |
| `GET /entry/3DPX-023487` (or `/entry/23487`) | One entry + all its files |

- `q` — free text, e.g. `protein`, `hemagglutinin`, `heart anatomical`. Bare words match
  title / description / keywords (same behavior as the NIH 3D Discover page).
- `format` — optional, e.g. `glb`, `stl`, `ply`, `obj`, `blend`, `x3d`.
- `license` is returned per entry — check it before using files for training.

## Example

```bash
curl "http://localhost:8000/search?q=hemagglutinin&limit=3"
curl "http://localhost:8000/files?q=protein&limit=2&format=glb"
curl "http://localhost:8000/entry/3DPX-020740" | jq '.files[].download_url'
curl -OJ "$(curl -s http://localhost:8000/entry/3DPX-020740 | jq -r '.files[] | select(.format=="glb") | .download_url' | head -1)"
```

Response shape (`/files`):

```json
{
  "query": "protein", "total": 3426, "returned": 2, "format": "glb",
  "entries": [{
    "id": 23487, "threedpx_id": "3DPX-023487", "title": "protein",
    "category": "Biomacromolecules", "license": "CC-BY-NC-ND",
    "version": 2.02, "url": "https://3d.nih.gov/entries/3DPX-023487",
    "files": [{
      "name": "1ntx-nih3d.glb", "format": "glb", "type": "OutputMesh",
      "size_bytes": 29037132,
      "download_url": "https://3d.nih.gov/api/submissions/37268/runs/<run>/output-files/<id>"
    }]
  }]
}
```

## School equipment assets

`assets/` contains a school-needs sweep run through this API: 27 planned items
(chemistry lab, biology/medicine, health/drugs, earth science), 23 downloaded
(smallest mesh file per matched entry, sizes verified), 4 with no NIH 3D match
(bunsen burner, mortar, thermometer, volcano). Full mapping with licenses in
`assets/README.md` / `assets/manifest.json`. Note some matches are loose
(e.g. "eruption" → hydroxychloroquine molecule) — titles in the manifest show this.

## How it works

The old NIH 3D API (`api.data.gov/nih/3dprint`) is dead (301 → 404). The current site is
Next.js; this service calls its live internal endpoints:

- Search: the `discoverSearch` server action on `POST https://3d.nih.gov/discover`
  with a Lucene-style query (`type:entry AND submissionstatus:"Published" AND <q>?start=&size=`).
- Entry files: `GET https://3d.nih.gov/api/entries/<id>` → latest published submission →
  `workflowRuns[].outputFiles[]`; download URL =
  `/api/submissions/<submissionId>/runs/<prefectRunId>/output-files/<fileId>`.

Entry responses are cached in memory for 1 hour. These are undocumented upstream
endpoints and may change without notice.
