from copy import deepcopy
import json
from pathlib import Path

from endfield_luck.input import AnalysisRequest
from endfield_luck.rules import RuleSet

ROOT = Path(__file__).resolve().parents[1]
RULES = RuleSet.load(ROOT / "data/rules/endfield/user-confirmed-cn-2026-11-25-r1.json")


def example(name="individual-weights"):
    return json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))


def request(data=None):
    return AnalysisRequest.from_dict(deepcopy(data or example()), RULES)


def scope(total=0, pending=True, expedited=0, book=False):
    return {"normal_count": total, "guarantee_pending": pending,
            "expedited_remaining": expedited, "book_pending": book}


def reconstruction(banner_id, up="A", family="A-reruns"):
    return {"id": banner_id, "name": banner_id, "type": "reconstruction", "version": "test",
            "is_demo": True, "family_id": family, "up_id": up,
            "characters": [{"id": up, "name": up, "kind": "limited"},
                           {"id": "C", "name": "C", "kind": "standard"}]}
