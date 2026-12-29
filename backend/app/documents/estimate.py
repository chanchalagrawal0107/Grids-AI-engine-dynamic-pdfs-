"""Cost and time estimate before processing (Recording 3: "ترى التكلفة قبل أن تبدأ", PDF-11/17).

Counts model calls, tokens and narration characters per output from the page count and text length, then prices them
with the rate cards of the models routing would pick. Cost is null when a model has no price (local models); time comes
from throughput measured on the dev machine (README §N.4, §O.4, §Q.3, §R.2). An estimate, not a quote.
"""
from ..gateway.router import TenantPolicy, route
from ..gateway.schemas import Capability, GatewayError, GenerateRequest

OUTPUTS = ("activities", "knowledge", "lesson_videos", "book_video", "dialogues")
# seconds per unit, measured with local qwen3:8b + Piper on an RTX 3050 6 GB
SECONDS = {"understand_page": 6.6, "activity_call": 19, "knowledge_chapter": 195, "lesson_video": 45, "book_video": 68, "dialogue": 78}


def _plan(pages: int, chars: int) -> dict[str, dict]:
    chapters, lessons = max(1, round(pages / 6)), max(1, round(pages / 2.5))
    per_page = min(chars / max(pages, 1) / 2.5, 2500)  # tokens of text on an average page (~2.5 chars per token, Arabic included)
    return {
        "understand": {"calls": pages + 2, "in": int(pages * (per_page + 300) + 2 * 3000), "out": pages * 150 + 1500, "tts": 0,
                       "seconds": pages * SECONDS["understand_page"], "embed_tokens": int(chars / 2.5)},
        "activities": {"calls": int(pages * 1.1), "in": int(pages * 1.1 * 1500), "out": int(pages * 1.1 * 400), "tts": 0, "seconds": pages * 1.1 * SECONDS["activity_call"]},
        "knowledge": {"calls": 1 + chapters * 5, "in": 3000 + chapters * 5 * 2800, "out": 400 + chapters * 5 * 700, "tts": 0,
                      "seconds": chapters * SECONDS["knowledge_chapter"]},
        "lesson_videos": {"calls": lessons * 2, "in": lessons * 2 * 2200, "out": lessons * 2 * 600, "tts": lessons * 900, "seconds": lessons * SECONDS["lesson_video"]},
        "book_video": {"calls": 2, "in": 2 * 3000, "out": 1200, "tts": 1000, "seconds": SECONDS["book_video"]},
        "dialogues": {"calls": chapters + 1, "in": (chapters + 1) * 3000, "out": (chapters + 1) * 1200, "tts": (chapters + 1) * 1600,
                      "seconds": (chapters + 1) * SECONDS["dialogue"]},
    }


def estimate(gateway, policy: TenantPolicy, pages: int, chars: int, lang: str) -> dict:
    live = gateway.live_state()
    try:
        chat = route(GenerateRequest(messages=[{"role": "user", "content": "x"}]), gateway.registry, policy, live, lang, 1000)[0]
    except GatewayError:
        chat = None
    speech = next(iter(gateway.speech_candidates(lang, policy)), None)
    embed = next(iter(gateway._capable(Capability.embeddings, policy)), None)
    items = []
    for name, p in _plan(pages, chars).items():
        cost_parts = [chat.cost(p["in"], p["out"]) if chat else None]
        if p["tts"]:
            cost_parts.append(speech.char_cost(p["tts"]) if speech else None)
        if p.get("embed_tokens") and embed:  # without an embedding model nothing is spent (keyword search only)
            cost_parts.append(embed.cost(p["embed_tokens"], 0))
        cost = None if None in cost_parts else round(sum(cost_parts), 4)
        items.append({"output": name, "model_calls": p["calls"], "input_tokens": p["in"], "output_tokens": p["out"], "tts_chars": p["tts"],
                      "minutes": round(p["seconds"] / 60, 1), "cost_usd": cost, "required": name == "understand"})
    return {"pages": pages, "chars": chars, "lang": lang, "chapters_estimated": max(1, round(pages / 6)), "lessons_estimated": max(1, round(pages / 2.5)),
            "models": {"chat": chat.id if chat else None, "speech": speech.id if speech else None, "embeddings": embed.id if embed else None},
            "priced": all(i["cost_usd"] is not None for i in items), "currency": "USD", "items": items}
