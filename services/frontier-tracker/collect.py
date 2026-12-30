"""Collect recent paper metadata and emit a small, ranked queue for expert review."""
import argparse
import datetime as dt
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ATOM = "{http://www.w3.org/2005/Atom}"


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def get(url, params):
    request = urllib.request.Request(
        url + "?" + urllib.parse.urlencode(params),
        headers={"User-Agent": "ResearchFrontierTracker/1.0"},
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.read()


def arxiv(phrases, start, end):
    query = " OR ".join(f'ti:"{p}" OR abs:"{p}"' for p in phrases)
    query = f"({query}) AND submittedDate:[{start:%Y%m%d}0000 TO {end:%Y%m%d}2359]"
    body = get("https://export.arxiv.org/api/query", {
        "search_query": query, "sortBy": "submittedDate", "sortOrder": "descending",
        "max_results": 100,
    })
    root = ET.fromstring(body)
    for entry in root.findall(ATOM + "entry"):
        def value(tag):
            return " ".join((entry.findtext(ATOM + tag) or "").split())
        link = value("id").replace("http:", "https:")
        if "/abs/" not in link:
            continue
        yield {
            "id": re.sub(r"v\d+$", "", link.split("/abs/")[-1]),
            "title": value("title"), "abstract": value("summary"), "url": link,
            "date": value("published")[:10], "venue": "arXiv preprint",
            "authors": [a.findtext(ATOM + "name") for a in entry.findall(ATOM + "author")],
            "institutions": [], "source": "arXiv",
        }


def openalex(phrase, start, end):
    body = get("https://api.openalex.org/works", {
        "search": phrase, "filter": f"from_publication_date:{start},to_publication_date:{end}",
        "per_page": 50, "sort": "publication_date:desc",
        "select": "id,doi,title,abstract_inverted_index,publication_date,primary_location,authorships,type",
    })
    for work in json.loads(body)["results"]:
        index = work.get("abstract_inverted_index") or {}
        words = sorted((i, word) for word, indices in index.items() for i in indices)
        location = work.get("primary_location") or {}
        source = location.get("source") or {}
        authorships = work.get("authorships") or []
        yield {
            "id": work.get("doi") or work["id"], "title": work.get("title") or "",
            "abstract": " ".join(word for _, word in words),
            "url": location.get("landing_page_url") or work.get("doi") or work["id"],
            "date": work.get("publication_date"), "venue": source.get("display_name") or work.get("type"),
            "authors": [a["author"]["display_name"] for a in authorships],
            "institutions": sorted({i["display_name"] for a in authorships for i in a.get("institutions", [])}),
            "source": "OpenAlex",
        }


def norm(title):
    return re.sub(r"[^a-z0-9]", "", title.lower())


def score(paper, profile):
    title = paper["title"].lower()
    abstract = paper["abstract"].lower()
    matches = {}
    for topic in profile["topics"]:
        points = sum(3 if p in title else 1 if p in abstract else 0 for p in topic["terms"])
        if points:
            matches[topic["name"]] = points * topic["weight"]
    context = title + " " + abstract
    if not any(term in context for term in profile["required_context"]):
        return 0, {}
    return sum(matches.values()), matches


def quality_signals(paper, profile):
    """Metadata is a discovery signal; editorial review verifies quality."""
    venue = (paper.get("venue") or "").lower()
    affiliations = " ".join(paper.get("institutions", [])).lower()
    venues = [v for v in profile.get("priority_venues", []) if v.lower() in venue]
    teams = [t for t in profile.get("priority_teams", []) if t.lower() in affiliations]
    return {"venue_matches": venues, "team_matches": teams}


def select_candidates(ranked, profile):
    """Reserve places for each research area before filling the remaining queue."""
    selected = []
    keys = set()
    bands = profile.get("candidate_bands", [])
    for band in bands:
        eligible = [p for p in ranked if p["key"] not in keys
                    and any(topic in p["topics"] for topic in band["topics"])]
        eligible.sort(key=lambda p: (
            sum(p["topics"].get(topic, 0) for topic in band["topics"])
            + p["quality_bonus"], p["date"] or ""), reverse=True)
        for paper in eligible[:min(band["limit"], profile["candidate_limit"] - len(selected))]:
            selected.append(paper)
            keys.add(paper["key"])
    for paper in ranked:
        if len(selected) >= profile["candidate_limit"]:
            break
        if paper["key"] not in keys:
            selected.append(paper)
            keys.add(paper["key"])
    return selected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--days", type=int)
    args = parser.parse_args()
    profile = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    runtime = Path(profile["runtime"])
    runtime.mkdir(parents=True, exist_ok=True)
    today = dt.date.today()
    start = today - dt.timedelta(days=args.days or profile["lookback_days"])
    reviewed = runtime / "reviewed.json"
    seen = set(json.loads(reviewed.read_text(encoding="utf-8-sig"))) if reviewed.exists() else set()
    known = {norm(x) for x in profile.get("known_titles", [])}
    for folder in profile.get("known_folders", []):
        known.update(norm(p.stem) for p in Path(folder).rglob("*.md"))
    papers = {}
    sources = []
    searches = [("arXiv: " + str(index + 1), lambda group=group: arxiv(group, start, today)) for index, group in enumerate(profile["arxiv_queries"])]
    searches += [("OpenAlex: " + q, lambda q=q: openalex(q, start, today)) for q in profile["openalex_queries"]]
    for label, collect in searches:
        try:
            rows = list(collect())
            sources.append({"source": label, "count": len(rows), "status": "ok", "possibly_truncated": len(rows) >= (100 if label.startswith("arXiv") else 50)})
            for paper in rows:
                key = norm(paper["title"])
                if not key or key in known or key in seen or paper["id"] in seen:
                    continue
                points, topics = score(paper, profile)
                if points < profile["min_score"]:
                    continue
                paper.update(score=points, topics=topics, key=key)
                existing = papers.get(key)
                if existing:
                    paper["institutions"] = sorted(set(paper["institutions"] + existing["institutions"]))
                    if len(existing["abstract"]) > len(paper["abstract"]):
                        paper["abstract"] = existing["abstract"]
                    if existing["source"] == "arXiv":
                        paper["arxiv_url"] = existing["url"]
                signals = quality_signals(paper, profile)
                paper["quality_signals"] = signals
                paper["quality_bonus"] = 3 * bool(signals["venue_matches"]) + 2 * bool(signals["team_matches"])
                papers[key] = paper
        except Exception as exc:
            sources.append({"source": label, "status": "error", "error": str(exc)})
        time.sleep(3 if label.startswith("arXiv") else 1)
    ranked = sorted(papers.values(), key=lambda p: (p["score"] + p["quality_bonus"], p["date"] or ""), reverse=True)
    # Limit model input; reserve a compact list of titles for overflow inspection.
    queue = select_candidates(ranked, profile)
    selected_keys = {p["key"] for p in queue}
    overflow = [p for p in ranked if p["key"] not in selected_keys]
    for paper in queue:
        paper["abstract"] = paper["abstract"][:2200]
    result = {
        "date": str(today), "window_start": str(start), "sources": sources,
        "eligible": len(ranked), "candidates": queue,
        "overflow": [{k: p[k] for k in ("title", "url", "score", "date")} for p in overflow[:25]],
    }
    save(runtime / "candidates.json", result)
    status = "collected" if any(s["status"] == "ok" for s in sources) else "failed"
    save(runtime / "health.json", {"status": status, "time": dt.datetime.now().isoformat(), "sources": sources, "eligible": len(ranked)})
    save(runtime / f"collection-{dt.datetime.now():%Y-%m-%d_%H%M%S}.json", result)
    print(json.dumps({"status": status, "sources": sources, "eligible": len(ranked), "queue": str(runtime / "candidates.json")}, ensure_ascii=False))
    return 0 if status == "collected" else 1


if __name__ == "__main__":
    raise SystemExit(main())
