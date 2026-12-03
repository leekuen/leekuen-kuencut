"""Claude 的需求評語：對照腳本表，用白話寫「有沒有講到要講的重點、哪裡可能讓人滑走」，要指得出秒數或句子。

透過本機已登入訂閱的 Claude Code（kuencut.claude_cli.ask，工具全關，不會動到任何檔案）。
同樣的內容（腳本＋每句字幕文字＋段落順序）只問一次，結果快取在 verify/cache/：按「修正」只動字幕時間，不必重問。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from kuencut import claude_cli
from kuencut.formats.edit_list import EditList
from kuencut.formats.script_sheet import ScriptSheet
from kuencut.verify.report import Issue, Review
from kuencut.verify.transcribe import Word

Asker = Callable[..., str]

_TRACK = {"narration": "口播", "broll": "B-roll", "photo": "照片"}


def build_prompt(el: EditList, sheet: ScriptSheet | None, words: list[Word], rule_issues: list[Issue]) -> str:
    lines = [
        "你是 Instagram Reels 的剪輯顧問。下面是一支剪好的直式短影片，請對照腳本，用白話（給不懂剪輯的創作者看）評語。",
        "",
        "要回答兩件事：",
        "1. 這支片有沒有講到腳本要講的重點（漏了哪一點、哪一點講得不清楚）。",
        "2. 哪裡可能讓人滑走（開頭 3 秒抓不抓得住人、中間哪裡拖、結尾有沒有請觀眾做一件事）。",
        "",
        "規則：",
        "- 每一點都要指出具體的秒數（例：第 4.5 秒）或引用那一句字幕。",
        "- 只建議，不要改寫整支片的順序或內容。",
        "- 不要預測觀看數。",
        "- 不要重複「已經由規則檢查列出的問題」。",
        "- 只回一段 JSON，不要加任何其他文字，格式：",
        '{"summary": "整體評語，3～5 句白話", "points": [{"seconds": 秒數, "problem": "什麼問題", "suggestion": "建議怎麼改"}]}',
        "- points 最多 5 點；沒有問題就給空清單。",
        "",
    ]
    if sheet is not None:
        lines.append(f"【腳本】片名：{sheet.title}")
        for r in sheet.rows:
            say = r.line or "（沒有台詞）"
            lines.append(f"- 第 {r.row} 列｜{r.section}｜{_TRACK.get(r.shot_type, r.shot_type)}｜{say}")
        lines.append("")
    lines.append("【剪好的片】（每一段的時間、畫面、字幕）")
    for c in sorted(el.clips, key=lambda c: c.timeline_in):
        a, b = el.frames_to_seconds(c.timeline_in), el.frames_to_seconds(c.timeline_out)
        row = f"腳本第 {c.script_row} 列" if c.script_row else "腳本沒有對應"
        subs = "／".join(f"{el.frames_to_seconds(s.start):.1f}s「{s.text}」" for s in c.subtitles) or "（沒有字幕）"
        lines.append(f"- {a:.1f}～{b:.1f} 秒｜{_TRACK.get(c.track, c.track)}｜{row}｜{subs}")
    total = max((c.timeline_out for c in el.clips), default=0)
    lines.append(f"全長 {el.frames_to_seconds(total):.1f} 秒。")
    lines.append("")
    heard = "".join(w.text for w in words).strip()
    if heard:
        lines += ["【實際聽到的話】", heard, ""]
    if rule_issues:
        lines.append("【已經由規則檢查列出的問題（不用重複）】")
        lines += [f"- {i.seconds:g} 秒：{i.problem}" for i in rule_issues]
    return "\n".join(lines)


def _cache_key(el: EditList, sheet: ScriptSheet | None, words: list[Word]) -> str:
    content = {
        "sheet": [(r.row, r.section, r.line, r.shot_type) for r in sheet.rows] if sheet else None,
        "title": sheet.title if sheet else "",
        "clips": [(c.track, c.source, c.source_in, c.source_out, c.timeline_in, c.script_row, [s.text for s in c.subtitles])
                  for c in el.clips],
        "heard": "".join(w.text for w in words),
    }
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def parse_reply(text: str) -> tuple[str, list[dict]]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return text.strip(), []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return text.strip(), []
    summary = str(data.get("summary", "")).strip()
    points = []
    for p in data.get("points") or []:
        if not isinstance(p, dict) or not str(p.get("problem", "")).strip():
            continue
        try:
            sec = float(p.get("seconds", 0) or 0)
        except (TypeError, ValueError):
            sec = 0.0
        points.append({"seconds": round(max(sec, 0.0), 2), "problem": str(p["problem"]).strip(),
                       "suggestion": str(p.get("suggestion", "")).strip()})
    return summary, points


def review(el: EditList, sheet: ScriptSheet | None, words: list[Word], rule_issues: list[Issue], *,
           cache_dir: Path, project: Path, asker: Asker | None = None) -> tuple[Review, list[Issue]]:
    key = _cache_key(el, sheet, words)
    cache = cache_dir / f"review-{key}.json"
    reply = None
    if cache.exists():
        try:
            reply = json.loads(cache.read_text(encoding="utf-8"))["reply"]
        except (ValueError, KeyError, TypeError):
            reply = None
    if reply is None:
        prompt = build_prompt(el, sheet, words, rule_issues)
        try:
            reply = (asker or claude_cli.ask)(prompt, cwd=project, timeout=300)
        except claude_cli.ClaudeError as exc:
            return Review(error=f"這次沒拿到 Claude 的評語：{exc.status.message}。{exc.status.fix}".strip()), []
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"reply": reply}, ensure_ascii=False), encoding="utf-8")
    summary, points = parse_reply(reply)
    issues = [
        Issue(id=f"claude:{k}", kind="claude", seconds=p["seconds"], problem=p["problem"],
              suggestion=p["suggestion"] or "看一下這裡，決定要不要調整", source="claude")
        for k, p in enumerate(points)
    ]
    return Review(summary=summary or "（Claude 沒有給整體評語）"), issues
