"""Build reviewed local catalog snapshots from archived public source pages."""
from __future__ import annotations

from datetime import datetime
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from endfield_luck.catalog import Catalog


class Node:
    def __init__(self, tag="root", attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def text(self):
        return "".join(item if isinstance(item, str) else item.text() for item in self.children).replace("\ufeff", "")

    def find(self, tag):
        for item in self.children:
            if isinstance(item, Node):
                if item.tag == tag:
                    yield item
                yield from item.find(tag)


class Tree(HTMLParser):
    def __init__(self, html):
        super().__init__(); self.root = Node(); self.stack = [self.root]; self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs); self.stack[-1].children.append(node)
        if tag not in ("img", "br", "hr", "input", "meta", "link", "source", "wbr", "area", "col", "embed", "param"):
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]; break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def source(path, url):
    return {"url": url, "archive": path.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "captured_date": "2026-11-26"}


def build_endfield():
    old = read_json(ROOT / "data/catalog/catalog-cn-20261125-r1.json")
    known = {c["name"]: c["id"] for b in old["banners"] for c in b.get("characters", [])}
    standard = {"余烬", "黎风", "艾尔黛拉", "别礼", "骏卫"}
    updates = []
    articles = []
    for path in sorted((ROOT / "out").glob("endfield-article-*.json")):
        item = read_json(path)["data"]
        item["text"] = unescape(re.sub("<[^>]+>", "\n", item["data"]))
        item["archive"] = path
        articles.append(item)
        if "版本更新说明" in item["title"]:
            dates = re.findall(r"2026/(\d\d)/(\d\d) 06:00", item["text"])
            if dates:
                updates.append((re.search("「([^」]+)」", item["title"])[1], f"2026-{dates[0][0]}-{dates[0][1]}", item["cid"]))
    update_map = {name: (date, cid) for name, date, cid in updates}
    additions = []
    for item in articles:
        if "特许寻访说明" not in item["title"]:
            continue
        text = item["text"]
        name = re.search("「([^」]+)」", item["title"])[1]
        names = re.search(r"全部可能出现的6星干员包括：([^。\n]+)", text)[1].split("/")
        if any(b.get("type") == "chartered" and b.get("up_id") == known.get(names[0]) for b in old["banners"]):
            continue
        line = re.search(r"开放时间：([^\n]+)", text)[1]
        dates = re.findall(r"(2026)/(\d\d)/(\d\d) (\d\d:\d\d)", line)
        opening = None; opening_date = None; closing = None; version = "公测"
        references = [source(item["archive"], f"https://endfield.hypergryph.com/news/{item['cid']}")]
        if dates and not line.startswith(("「", "公测")):
            opening = "-".join(dates[0][:3]) + "T" + dates[0][3] + ":00+08:00"; opening_date = opening[:10]
            if len(dates) > 1:
                closing = "-".join(dates[1][:3]) + "T" + dates[1][3] + ":00+08:00"
        else:
            if dates:
                closing = "-".join(dates[0][:3]) + "T" + dates[0][3] + ":00+08:00"
            if line.startswith("公测"):
                opening_date = "2026-01-22"
            else:
                version = re.search("「([^」]+)」", line)[1]
                opening_date, update_cid = update_map[version]
                references.append(source(ROOT / f"out/endfield-article-{update_cid}.json", f"https://endfield.hypergryph.com/news/{update_cid}"))
        chars = []
        for char in names:
            cid = known.setdefault(char, "cn-" + hashlib.sha256(char.encode()).hexdigest()[:12])
            chars.append({"id": cid, "name": char, "kind": "standard" if char in standard else "limited"})
        additions.append({"id": "chartered-history-" + item["cid"], "name": name + " · " + names[0], "type": "chartered",
                          "status": "ready", "version": version, "up_id": chars[0]["id"], "characters": chars,
                          "opens_at": opening, "opens_on": opening_date, "closes_at": closing, "schedule_text": line,
                          "rule_snapshot_id": old["rules"][0]["snapshot_id"],
                          "source_urls": [ref["url"] for ref in references], "evidence": references,
                          "note": "国服历史池；名单与开放时间来自对应官网公告，概率沿用用户确认基线。官方相对时间原文：" + line})
    # The version bulletin directly lists Tangtang's reconstruction roster.
    update = next(item for item in articles if item["cid"] == "6094")
    match = re.search(r"祖泉的新流[\s\S]{0,1200}?全部可能出现的6星干员包括：([^。\n]+)", update["text"])
    if match:
        names = match[1].split("/")
        pending = next(b for b in old["banners"] if b.get("status") == "pending" and "汤汤" in b.get("name", ""))
        pending.update({"status": "ready", "type": "reconstruction", "version": "丹青渡", "up_id": known["汤汤"],
                        "family_id": "tangtang-reruns", "rule_snapshot_id": old["rules"][0]["snapshot_id"],
                        "opens_at": "2026-10-29T12:00:00+08:00", "closes_at": "2026-11-19T11:59:00+08:00",
                        "characters": [{"id": known[n], "name": n, "kind": "standard" if n in standard else "limited"} for n in names],
                        "source_urls": ["https://endfield.hypergryph.com/news/6094", "https://endfield.hypergryph.com/news/3893"],
                        "note": "名单由丹青渡版本公告核实；概率按用户确认基线，80跨重构继承，120和奖励按同名系列继承。"})
        pending.pop("pending_reason", None)
    old["snapshot_id"] = "endfield-cn-catalog-20261126-r2"
    old["created_at"] = "2026-11-26T12:00:00+08:00"
    old["banners"].extend(sorted(additions, key=lambda b: b["opens_on"] or "", reverse=True))
    old["notes"] = "国服官网历史公告回填；名单、时间逐期归档。概率使用用户确认快照，未将预告维护时间当作实际开放时刻。"
    Catalog.from_dict(old)
    save(ROOT / "data/catalog/catalog-cn-20261126-r2.json", old)
    print("Endfield added", len(additions), "historical chartered banners")


def build_arknights():
    path = ROOT / "out/ak-history-browser-20261126.html"
    tree = Tree(path.read_text(encoding="utf-8")).root
    entries = []; section = None
    def walk(node):
        for child in node.children:
            if isinstance(child, Node):
                yield child
                yield from walk(child)
    for item in walk(tree):
        if item.tag == "h2":
            section = item.text().strip(); continue
        if item.tag != "table" or not section or "新人" in section:
            continue
        for row in item.find("tr"):
            cells = [cell for cell in row.children if isinstance(cell, Node) and cell.tag in ("td", "th")]
            texts = [re.sub(r"\s+", " ", cell.text()).strip() for cell in cells]
            date_index = next((i for i, text in enumerate(texts) if re.search(r"20\d\d-\d\d-\d\d \d\d:\d\d", text)), None)
            if date_index is None or date_index + 1 >= len(cells): continue
            dates = re.findall(r"20\d\d-\d\d-\d\d \d\d:\d\d", texts[date_index])
            if len(dates) != 2: continue
            char_cell = cells[date_index + 1]
            names = list(dict.fromkeys((a.attrs.get("title") or a.text()).strip() for a in char_cell.find("a") if (a.attrs.get("title") or a.text()).strip()))
            if not names or len(names) > 2: continue
            links = list(cells[date_index - 1].find("a"))
            name = texts[date_index - 1] if date_index else ""
            if not name and links:
                name = (links[0].attrs.get("title") or links[0].text()).strip()
            if not name: continue
            if "常驻标准" in section:
                kind = "ak-cn-standard-dual-selection"; name = "常驻标准 " + texts[0]
            elif "常驻中坚" in section:
                kind = "ak-cn-kernel-dual-selection"; name = "中坚 " + texts[0]
            elif "限定寻访" in name and len(names) == 2:
                kind = "ak-cn-limited-dual-70"
            elif len(names) == 1 and "跨年" not in name and "联动" not in texts[date_index + 1]:
                kind = "ak-cn-single-150"
            else: continue
            if any(word in " ".join((name, texts[date_index + 1])) for word in ("仅在", "狩猎", "联动")): continue
            uid = "ak-" + dates[0][:10].replace("-", "") + "-" + hashlib.sha256(name.encode()).hexdigest()[:8]
            entries.append({"id": uid, "game_id": "arknights", "name": name + " · " + " / ".join(names),
                            "profile_id": kind, "up_names": names, "opens_at": dates[0].replace(" ", "T") + ":00+08:00",
                            "closes_at": dates[1].replace(" ", "T") + ":00+08:00", "status": "ready",
                            "source_urls": ["https://prts.wiki/w/卡池一览", "https://prts.wiki/w/寻访规则"],
                            "source_type": "wiki_archived", "evidence": source(path, "https://prts.wiki/w/卡池一览")})
    return entries


def _ba_up_names(name):
    """Extract selectable three-star names from a compact calendar cell."""
    cleaned = re.sub(r"【[^】]*】", "、", name)
    cleaned = re.sub(r"（[^）]*星）|\([^)]*星\)", "", cleaned)
    cleaned = re.sub(r"^\s*[（(](?:限定|复刻|FES|fes)[^）)]*[）)]\s*", "", cleaned)
    names = []
    for value in re.split(r"[、,，]", cleaned):
        rarities = re.findall(r"★\s*([1-5])", value)
        if rarities and "3" not in rarities:
            continue
        value = re.sub(r"\s+", " ", value).strip(" 、,，")
        value = re.sub(r"^[（(](?:限定|复刻)[^）)]*[）)]", "", value).strip()
        if not value or value in {"限定", "复刻", "FES", "fes"}:
            continue
        value = re.sub(r"★\s*[1-5]", "", value).strip()
        if value not in names:
            names.append(value)
    return names


def build_ba():
    path = ROOT / "out/ba-history-gamekee-599302.html"
    tree = Tree(path.read_text(encoding="utf-8")).root
    entries = []; inherited_dates = None; seen = set()
    for row in tree.find("tr"):
        cells = [cell for cell in row.children if isinstance(cell, Node) and cell.tag in ("td", "th")]
        texts = [re.sub(r"\s+", " ", cell.text()).strip() for cell in cells]
        date_cell = next((i for i, text in enumerate(texts) if re.search(r"20\d\d\.\d{1,2}\.\d{1,2}", text)), None)
        if date_cell is not None:
            dates = re.findall(r"20\d\d\.\d{1,2}\.\d{1,2}", texts[date_cell])
            if len(dates) == 2:
                inherited_dates = [datetime.strptime(date, "%Y.%m.%d").strftime("%Y-%m-%d") for date in dates]
        if inherited_dates is None:
            continue
        descriptive = [text for i, text in enumerate(texts) if i != date_cell and text]
        if not descriptive:
            continue
        name = descriptive[-1]
        if len(name) > 190 or "卡池时间" in name:
            continue
        key = (inherited_dates[0], inherited_dates[1], name)
        if key in seen:
            continue
        seen.add(key)
        # Fes and all concurrent pickup banners require their distinct 6% context.
        fes = bool(re.search(r"FES", name, re.IGNORECASE))
        names = _ba_up_names(name)
        special = "初音" in name or not names
        if special:
            continue
        profile_id = "ba-cn-fes-6pct" if fes else "ba-cn-pickup-3pct"
        source_type = "wiki_non_cn_reference_with_user_boundary" if fes else "wiki_dates_user_confirmed_probability"
        note = ("Fes历史期；公开Fes概率规则来自日服／国际服参考页，国服概率边界见机制快照。"
                if fes else "国服历史普通招募期。同期列出的角色是可切换的各自独立UP卡池，选择其中一个池时UP为该池角色，其余三星归非UP。")
        for up_name in names:
            key = (inherited_dates[0], inherited_dates[1], name, up_name)
            if key in seen:
                continue
            seen.add(key)
            entries.append({"id": "ba-cn-" + inherited_dates[0].replace("-", "") + "-" + hashlib.sha256((name + "|" + up_name).encode()).hexdigest()[:10],
                            "game_id": "blue_archive", "name": name, "up_names": [up_name], "profile_id": profile_id,
                            "opens_on": inherited_dates[0], "closes_on": inherited_dates[1], "status": "ready",
                            "schedule_precision": "date", "source_urls": ["https://www.gamekee.com/ba/599302.html"],
                            "source_type": source_type, "pending_reason": None, "note": note,
                            "evidence": source(path, "https://www.gamekee.com/ba/599302.html")})
    # A calendar row can omit the Fes marker while sharing the same Fes period.
    # Once a period is identified by an explicit Fes row, keep all selectable
    # entries in that period on the Fes profile instead of applying ordinary 3%.
    fes_dates = {(entry["opens_on"], entry["closes_on"]) for entry in entries if entry["profile_id"] == "ba-cn-fes-6pct"}
    for entry in entries:
        if (entry["opens_on"], entry["closes_on"]) in fes_dates:
            entry["profile_id"] = "ba-cn-fes-6pct"
            entry["source_type"] = "wiki_non_cn_reference_with_user_boundary"
            entry["note"] = "Fes历史期；公开Fes概率规则来自日服／国际服参考页，国服概率边界见机制快照。"
    return entries


if __name__ == "__main__":
    build_endfield()
    entries = build_arknights() + build_ba()
    save(ROOT / "data/history/cn-banners-20261126-r2.json", {"schema_version": 1, "snapshot_id": "cn-banners-20261126-r2",
         "captured_at": "2026-11-26T13:00:00+08:00", "notes": "国服历史目录更新；BA普通招募与Fes、明日方舟限定双UP按对应规则模板绑定。部分常驻历史页面没有完整日期，因此暂不虚构历史时间。",
         "banners": sorted(entries, key=lambda e: e.get("opens_at", e.get("opens_on", "")), reverse=True)})
    for game in ("arknights", "blue_archive"):
        selected = [e for e in entries if e["game_id"] == game]
        print(game, len(selected), "ready", sum(e["status"] == "ready" for e in selected))
