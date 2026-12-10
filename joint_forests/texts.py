"""Write short corridor reports with a local open model:
python -m joint_forests.texts [--config config.toml] [--area SLUG].

Runs after the pipeline, on the corridors it wrote. The model is served by any OpenAI-compatible
local server (llama.cpp's llama-server, Ollama, LM Studio) at texts.url or the LLM_URL variable.
Each report uses only the corridor's data and is discarded if it names species outside the
corridor's lists. Reports are cached by their input, so unchanged corridors are not rewritten.
"""

import argparse
import hashlib
import json
import logging
import os
import re
import tomllib
from pathlib import Path

import requests

log = logging.getLogger("joint_forests.texts")

SYSTEM = (
    "Sei un tecnico forestale che scrive schede per un ente pubblico. Scrivi in italiano, in prosa piana, "
    "tra 120 e 200 parole, senza titoli né elenchi. Usa solo i fatti del JSON fornito: non aggiungere numeri, "
    "luoghi, specie o normative che non ci sono. Scrivi i nomi scientifici delle specie in corsivo Markdown, "
    "per esempio *Fagus sylvatica*, e solo quelli presenti nel JSON. Chiudi ricordando che costi e "
    "parametri sono indicativi e vanno verificati sul posto."
)
FACTS = ["municipalities", "length_m", "elevation_m", "belt", "landcover_pct", "crossings", "reforest_ha",
         "urban_m", "protected_areas", "species", "planting_eur", "crossing_eur", "cost_eur", "gain_pct"]


def facts(corridor, profile_name):
    data = {k: corridor[k] for k in FACTS if k in corridor}
    data["specie_target"] = profile_name
    if corridor.get("narrowest"):
        data["punto_piu_stretto"] = {"larghezza_m": corridor["narrowest"]["width_m"],
                                     "distanza_dall_inizio_m": corridor["narrowest"]["pos_m"]}
    return data


def problems(text, corridor):
    """Why a report cannot be used: species outside the corridor's lists, or the wrong length."""
    if not text:
        return ["empty or cut short"]
    allowed = {s for group in corridor["species"].values() for s in group}
    unknown = sorted(set(re.findall(r"\*([A-Z][a-z]+ [a-z-]+)\*", text)) - allowed)
    words = len(text.split())
    out = [f"species not in the sheet: {', '.join(unknown)}"] if unknown else []
    if not 80 <= words <= 260:
        out.append(f"{words} words")
    return out


def valid(text, corridor):
    return not problems(text, corridor)


def model_name(cfg):
    """The model to ask for: LLM_MODEL if set (the name your local server uses), else [texts] model."""
    return os.environ.get("LLM_MODEL", cfg["texts"]["model"])


def generate(prompt, cfg):
    t = cfg["texts"]
    # thinking off: reports need no reasoning, and on a CPU it would use the whole token budget
    body = {"model": model_name(cfg), "temperature": 0.2, "max_tokens": t["max_tokens"],
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    r = requests.post(os.environ.get("LLM_URL", t["url"]), json=body, timeout=t["timeout_s"])
    r.raise_for_status()
    choice = r.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        return ""  # cut short: not usable, and not worth keeping in the cache as a good answer
    return (choice["message"].get("content") or "").strip()


def write(corridors, profile_name, cfg, cache):
    """Add a 'text' to the best ranked corridors (dicts of properties); returns how many were written."""
    t = cfg["texts"]
    ranked = sorted((c for c in corridors if c.get("rank")), key=lambda c: c["rank"])[: t["max_corridors"]]
    written = 0
    for c in ranked:
        prompt = json.dumps(facts(c, profile_name), ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(f"{model_name(cfg)}|{SYSTEM}|{prompt}".encode()).hexdigest()
        if key not in cache:
            cache[key] = generate(prompt, cfg)
        issues = problems(cache[key], c)
        if not issues:
            c["text"] = cache[key]
            written += 1
        else:
            log.warning("%s, corridor %s: report rejected (%s)", profile_name, c["rank"], "; ".join(issues))
            del cache[key]  # try again next run
    return written


def write_area(area_dir, cfg, cache):
    """Add reports to every profile of one computed area."""
    summary_path = area_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    for key, profile in summary["profiles"].items():
        path = area_dir / key / "corridors.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        n = write([f["properties"] for f in data["features"]], profile["name"], cfg, cache)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        profile["stats"]["texts"] = n
        log.info("%s, %s: %d reports", area_dir.name, profile["name"], n)
    summary["texts_model"] = model_name(cfg)
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--area", help="slug (default: every computed area in out_dir)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    out_dir = Path(cfg["data"]["out_dir"])
    dirs = [out_dir / args.area] if args.area else sorted(p.parent for p in out_dir.glob("*/summary.json"))
    cache_path = Path(cfg["texts"]["cache"])
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    try:
        for area_dir in dirs:
            write_area(area_dir, cfg, cache)
    finally:  # keep what was generated even if the server stops halfway
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
