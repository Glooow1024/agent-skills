"""Standalone daily runner: collect, review through Codex CLI, publish in Obsidian."""
import argparse
import datetime as dt
import json
import importlib.util
import msvcrt
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from collect import norm

ROOT = Path(__file__).resolve().parent


def load(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default


def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def save(path, value):
    atomic(path, json.dumps(value, ensure_ascii=False, indent=2))


def week_info(day):
    year, week, _ = day.isocalendar()
    start = day - dt.timedelta(days=day.weekday())
    return f"{year}-W{week:02d}", start, start + dt.timedelta(days=6)


def codex_binary():
    binaries = list((Path(os.environ["LOCALAPPDATA"]) / "OpenAI/Codex/bin").glob("*/codex.exe"))
    if not binaries:
        raise RuntimeError("未找到已安装的 Codex CLI。")
    return str(max(binaries, key=lambda path: path.stat().st_mtime))


def publish(profile, day, draft, candidates, reviewed):
    folder = Path(profile["report_dir"])
    index = folder / profile.get("index_name", "新发论文.md")
    week, monday, sunday = week_info(day)
    report = folder / f"{week}.md"
    date = str(day)
    label = f"{week}（{monday} 至 {sunday}）"
    papers = draft["papers"]
    if len(papers) > 3:
        raise ValueError("模型返回论文数超过每日上限")
    for paper in papers:
        if not all(paper.get(key, "").strip() for key in ("title", "short_name", "theme", "paper_id", "paper_url", "body")):
            raise ValueError("文献摘要必填字段缺失")
        if not paper["paper_url"].startswith("https://"):
            raise ValueError("原文链接缺失")
        if any("\n" in paper[key] for key in ("short_name", "theme")):
            raise ValueError("标题含换行")
    known = set(reviewed)
    text = report.read_text(encoding="utf-8-sig") if report.exists() else (
        f'---\nschema_version: 1\nid: "{uuid.uuid4()}"\ntype: digest\n'
        f'title: "研究前沿追踪 · {label}"\ncreated: "{date}"\nupdated: "{date}"\n'
        'status: final\ntags: [新发论文, 研究前沿]\ntopics: []\nverification: partial\n---\n'
        f'# 研究前沿追踪 · {label}\n\n## 本周论文列表\n'
    )
    day_marker = f"## {date}\n"
    toc_marker = f"- [{date}](#{date})"
    nav = index.read_text(encoding="utf-8-sig")
    week_link = f"- [{label}]({report.name})"
    day_link = f"  - [{date}]({report.name}#{date})"
    names = "、".join(p["short_name"] for p in papers) or "无新增"
    if day_marker not in text:
        sections = [f"## {date}", draft["intro"]]
        for idx, paper in enumerate(papers, 1):
            sections += [f'### {idx}. {paper["short_name"]} — {paper["theme"]}', paper["body"],
                         f'[原文]({paper["paper_url"]})']
        sections += ["### 本日覆盖", draft["coverage"]]
        text = text.rstrip() + "\n\n" + "\n\n".join(sections) + "\n"
    if toc_marker not in text:
        toc = "\n" + toc_marker + "\n"
        for paper in papers:
            toc += f'  - **{paper["short_name"]}** — {paper["theme"]}\n'
        if not papers:
            toc += "  - 无新增\n"
        first_day = re.search(r"(?m)^## \d{4}-\d{2}-\d{2}$", text)
        if not first_day:
            raise ValueError("周报缺少日期节")
        text = text[:first_day.start()].rstrip() + "\n" + toc + "\n" + text[first_day.start():]
    text = re.sub(r'(?m)^updated: "[^"]+"$', f'updated: "{date}"', text, count=1)
    if week_link not in nav:
        if "## 每周前沿追踪" not in nav:
            nav += "\n## 每周前沿追踪\n"
        nav = nav.rstrip() + "\n\n" + week_link + "\n"
    if day_link not in nav:
        lines = nav.splitlines()
        pos = lines.index(week_link) + 1
        while pos < len(lines) and lines[pos].startswith("  - "):
            pos += 1
        lines.insert(pos, day_link + " — " + names)
        nav = "\n".join(lines) + "\n"
    atomic(report, text)
    atomic(index, nav)
    if day_marker not in report.read_text(encoding="utf-8") or day_link not in index.read_text(encoding="utf-8"):
        raise RuntimeError("发布核验失败")
    candidate_ids = {p["key"]: p["id"] for p in candidates.get("candidates", [])}
    for key in draft["reviewed_keys"]:
        if key in candidate_ids:
            known.update([key, candidate_ids[key]])
    for paper in papers:
        known.update([norm(paper["title"]), paper["paper_id"]])
    return report, len(papers), sorted(known)


def notification_message(runtime, receipt, report_label="知识库 · 新发论文"):
    date=receipt["date"]
    path=runtime / f"notification-{date}.txt"
    if path.is_file():
        return path.read_text(encoding="utf-8-sig")
    draft=load(runtime / f"review-{date}.json",{}) or {}
    papers=draft.get("papers",[])
    if len(papers)!=receipt["count"]:
        raise RuntimeError("当日通知摘要缺失，请核对已发布周报")
    lines=[f"【研究前沿追踪 · {date}】",f"今日精选 {receipt['count']} 篇"]
    if draft.get("intro"):
        lines.append(draft["intro"])
    for idx,paper in enumerate(papers,1):
        brief=paper.get("brief")
        if not brief:
            raise RuntimeError("飞书短摘要缺失")
        lines.extend(["",f"{idx}. {paper['short_name']} — {paper['theme']}",brief,paper["paper_url"]])
    if not papers:
        lines.append(draft.get("coverage","今日没有符合推荐条件的新论文。"))
    lines.extend(["",f"完整摘要：{report_label}/{receipt['week']}.md"])
    value="\n".join(lines)
    atomic(path,value)
    return value


def notify_published(profile,runtime,receipt):
    config=profile.get("notification_config")
    if not config:
        return
    date=receipt["date"]
    delivery=runtime / f"notification-{date}.json"
    saved=load(delivery,{}) or {}
    if saved.get("ok") and saved.get("message_id"):
        return
    if receipt.get("status")!="published" or not Path(receipt["report"]).is_file():
        raise RuntimeError("周报尚未核实发布")
    text=notification_message(runtime,receipt,profile.get("report_label","知识库 · 新发论文"))
    source=ROOT.parent / "message-bridge" / "notify.py"
    spec=importlib.util.spec_from_file_location("frontier_notify",source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    key=str(uuid.uuid5(uuid.NAMESPACE_URL,f"orbit-frontier:{profile['runtime']}:{date}"))
    result=module.send(text,config,idempotency_key=key)
    save(delivery,dict(date=date,time=dt.datetime.now().astimezone().isoformat(),idempotency_key=key,**result))
    if not (result.get("ok") and result.get("message_id")):
        raise RuntimeError("飞书通知未确认，已保留发布结果与发送回执")


def run(config, runtime, profile):
    day = dt.date.today()
    date = str(day)
    receipt_path = runtime / "latest_report.json"
    receipt = load(receipt_path, {}) or {}
    week, _, _ = week_info(day)
    report = Path(profile["report_dir"]) / f"{week}.md"
    index = report.parent / profile.get("index_name", "新发论文.md")
    if receipt.get("date") == date and receipt.get("status") == "published" and report.is_file() and index.is_file():
        text = report.read_text(encoding="utf-8-sig")
        nav = index.read_text(encoding="utf-8-sig")
        if f"## {date}\n" in text and f"- [{date}](#{date})" in text and f"]({report.name}#{date})" in nav:
            notify_published(profile,runtime,receipt)
            return "already_published"
    draft_path = runtime / f"review-{date}.json"
    if not draft_path.is_file():
        if report.is_file() and f"## {date}\n" in report.read_text(encoding="utf-8-sig"):
            raise RuntimeError("当天内容已存在但发布回执缺失，需核对后补回执。")
        save(runtime / "job_health.json", {"status":"collecting","date":date,"time":dt.datetime.now().isoformat()})
        result = subprocess.run([sys.executable, str(ROOT / "collect.py"), "--config", str(config)], timeout=600)
        candidates = load(runtime / "candidates.json", {})
        if candidates.get("date") != date:
            raise RuntimeError("采集没有生成当天候选。")
        save(runtime / "job_health.json", {"status":"reviewing","date":date,"time":dt.datetime.now().isoformat()})
        prompt = (ROOT / "review_prompt.md").read_text(encoding="utf-8-sig")
        prompt += "\n研究主题：\n" + json.dumps(profile["topics"], ensure_ascii=False)
        prompt += "\n选文偏好：\n" + profile.get("editorial_focus", "兼顾直接相关研究和有重要结论的高质量拓展工作。")
        prompt += "\n优先学术渠道和团队：\n" + json.dumps({key:profile.get(key,[]) for key in ("priority_venues","priority_teams")},ensure_ascii=False)
        known_titles=set(profile.get("known_titles",[]))
        for folder in profile.get("known_folders",[]):
            known_titles.update(p.stem for p in Path(folder).rglob("*.md") if p.stem != "ASUMMARY")
        prompt += "\n已有知识库标题：\n" + json.dumps(sorted(known_titles),ensure_ascii=False)
        prompt += "\n候选及来源：\n" + json.dumps(candidates, ensure_ascii=False)
        reviewed = load(runtime / "reviewed.json", []) or []
        prompt += "\n历史已审阅文献标识（排重；候选已预筛）：\n" + json.dumps(reviewed, ensure_ascii=False)
        if result.returncode:
            prompt += "\n采集器来源失败，请使用网页检索补查并明确覆盖情况。"
        tmp_draft = draft_path.with_suffix(".pending.json")
        tmp_draft.unlink(missing_ok=True)
        cmd = [codex_binary(), "exec", "--ephemeral", "--skip-git-repo-check", "-C", str(ROOT),
               "--sandbox", "read-only", "-c", 'approval_policy="never"', "-c", 'web_search="live"',
               "-c", 'model_reasoning_effort="low"', "--color", "never", "--output-schema",
               str(ROOT / "review_schema.json"), "-o", str(tmp_draft), "-"]
        with (runtime / f"model-{date}.log").open("ab") as log:
            result = subprocess.run(cmd, input=prompt.encode("utf-8"), stdout=log, stderr=log, timeout=1800)
        if result.returncode or not tmp_draft.is_file():
            raise RuntimeError("独立模型任务失败，请查看模型日志。")
        draft = load(tmp_draft)
        if not isinstance(draft, dict) or not isinstance(draft.get("papers"), list):
            raise RuntimeError("模型摘要结构无效")
        known=set(reviewed)
        filtered=[]
        for paper in draft["papers"]:
            key,ident=norm(paper["title"]),paper["paper_id"]
            if key not in known and ident not in known:
                filtered.append(paper)
                known.update((key,ident))
        draft["papers"]=filtered
        save(runtime / f"review-input-{date}.json", candidates)
        save(draft_path,draft)
        tmp_draft.unlink(missing_ok=True)
    draft = load(draft_path)
    candidates = load(runtime / f"review-input-{date}.json", load(runtime / "candidates.json", {}))
    reviewed = load(runtime / "reviewed.json", []) or []
    report, count, reviewed = publish(profile, day, draft, candidates, reviewed)
    published = {"date":date,"week":week,"section":date,"count":count,"report":str(report),
                 "completed_at":dt.datetime.now().astimezone().isoformat(),"status":"published","sources":candidates.get("sources",[])}
    save(runtime / "reviewed.json",reviewed)
    save(receipt_path,published)
    notify_published(profile,runtime,published)
    return "published"


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True,type=Path)
    args=parser.parse_args()
    profile=load(args.config)
    runtime=Path(profile["runtime"]);runtime.mkdir(parents=True,exist_ok=True)
    with (runtime / "daily.lock").open("a+b") as lock:
        lock.seek(0);lock.write(b"0");lock.flush();lock.seek(0)
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:return 0
        try:
            status=run(args.config,runtime,profile)
            save(runtime / "job_health.json",{"status":status,"date":str(dt.date.today()),"time":dt.datetime.now().isoformat()})
            return 0
        except Exception as exc:
            save(runtime / "job_health.json",{"status":"failed","date":str(dt.date.today()),"time":dt.datetime.now().isoformat(),"error":str(exc)})
            print(str(exc),file=sys.stderr);return 1
        finally:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)


if __name__=="__main__":
    raise SystemExit(main())
