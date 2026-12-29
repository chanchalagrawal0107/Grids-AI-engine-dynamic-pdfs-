"""Narration with word timings, cached per text: Hala's voice for a text is generated the first time it is played,
then reused (Recording 1: "يُسجَّل عند تشغيله لأول مرة", R1-15; PDF-17 "reuse generated audio")."""
import hashlib
import json
import re
import uuid

from .render import probe_ms


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def asset_view(row, cached: bool) -> dict:
    return {"id": row["id"], "format": row["format"], "duration_ms": row["duration_ms"], "marks": json.loads(row["marks"]),
            "marks_estimated": bool(row["marks_estimated"]), "model": row["model"], "voice": row["voice"], "lang": row["lang"], "cached": cached}


def speak(gateway, storage, conn, policy, text: str, lang: str, voice: str, request_id: str) -> dict:
    """Returns the audio asset for (text, voice, lang), generating it only if no current voice model has made it yet."""
    text = normalise(text)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    candidates = gateway.speech_candidates(lang, policy)
    made = {r["model"]: r for r in conn.execute("SELECT * FROM audio_assets WHERE tenant_id = ? AND text_hash = ? AND voice = ? AND lang = ?",
                                                (policy.tenant_id, digest, voice, lang))}
    for spec in candidates:  # best available model first; a file made by a model no longer routable is not served
        row = made.get(spec.id)
        if row and storage.audio_file(policy.tenant_id, row["id"], row["format"]).exists():
            return asset_view(row, cached=True)
    reply, spec = gateway.speak(text, lang, voice, policy, request_id, candidates)
    asset_id = str(uuid.uuid4())
    path = storage.audio_file(policy.tenant_id, asset_id, reply.format)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(reply.audio)
    duration = reply.duration_ms or probe_ms(path)
    marks = [{**m, "end_ms": m["end_ms"] if m["end_ms"] is not None else duration} for m in reply.marks]
    with conn:
        conn.execute("DELETE FROM audio_assets WHERE tenant_id = ? AND text_hash = ? AND voice = ? AND lang = ? AND model = ?",
                     (policy.tenant_id, digest, voice, lang, spec.id))
        conn.execute("INSERT INTO audio_assets (id, tenant_id, text_hash, voice, lang, model, format, duration_ms, marks, marks_estimated, chars) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (asset_id, policy.tenant_id, digest, voice, lang, spec.id, reply.format, duration, json.dumps(marks), int(reply.marks_estimated), len(text)))
    return asset_view(conn.execute("SELECT * FROM audio_assets WHERE id = ?", (asset_id,)).fetchone(), cached=False)
