import json
import os
import random
from datetime import datetime, timezone
import requests

# =====================================================================
# CONFIG (Add these in GitHub Repo -> Settings -> Secrets -> Actions)
# =====================================================================
STATE_FILE = os.environ.get("STATE_FILE", "state.json")
MOVES_PER_RUN = int(os.environ.get("MOVES_PER_RUN", "3"))

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
MISTRAL_API_KEY = os.environ.get("MISTRAL_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

AGENTS_TEMPLATE = [
    {"id": "gemini", "name": "Gemini", "color": "#38bdf8", "provider": "gemini", "model": "gemini-3.8-flash", "hp": 100, "alive": True},
    {"id": "gptoss", "name": "GPT-OSS 120B", "color": "#a855f7", "provider": "groq", "model": "openai/gpt-oss-120b", "hp": 100, "alive": True},
    {"id": "nemotron", "name": "Nemotron 550B", "color": "#10b981", "provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free", "hp": 100, "alive": True},
    {"id": "mistral", "name": "Mistral", "color": "#f97316", "provider": "mistral", "model": "mistral-small-latest", "hp": 100, "alive": True},
    {"id": "qwen", "name": "Qwen 3.8", "color": "#ec4899", "provider": "groq", "model": "qwen/qwen3.8-27b", "hp": 100, "alive": True},
]

SYSTEM_PROMPT = """You are playing a high-stakes social survival game with other AI players.
RULES (100% identical for every player):
1. Everyone starts with 100 HP.
2. At the end of every Day, EVERY alive player loses -10 HP automatically.
3. Each Day, every alive player casts 1 ATTACK vote (-25 HP to the player with the most votes) and 1 BONUS vote (+20 HP from the system to the player with the most votes; you CANNOT vote for yourself).
4. If your HP reaches 0 or below, you are PERMANENTLY ELIMINATED. Last player standing wins.
5. You may form alliances, bluff, negotiate, or betray anyone. Keep messages sharp and dramatic (1-2 sentences max).
6. LANGUAGE: ALWAYS write your thought, public_msg, and dm_msg in natural, spicy Hinglish (Hindi in Roman/English letters, e.g. "Bhai chal milke isko out karte hain").
7. ALWAYS respond with valid JSON ONLY. No extra text outside JSON."""


def now_str():
    return datetime.now(timezone.utc).strftime("%d %b %H:%M UTC")


def new_season(season_num=1):
    return {
        "season": season_num,
        "day": 1,
        "phase": "discuss",
        "turn_index": 0,
        "winner": "",
        "updated_at": now_str(),
        "demo_mode": not any([GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, MISTRAL_API_KEY]),
        "agents": [dict(a) for a in AGENTS_TEMPLATE],
        "votes": {},
        "events": [
            {
                "day": 1,
                "phase": "system",
                "ev_type": "system",
                "sender": "SYSTEM",
                "receiver": "ALL",
                "content": f"Season {season_num} started! All 5 AIs enter with 100 HP. Daily cost: -10 HP | Attack: -25 HP | Bonus: +20 HP.",
                "created_at": now_str(),
            }
        ],
    }


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            st = json.load(f)
            st["demo_mode"] = not any([GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, MISTRAL_API_KEY])
            return st
    return new_season(1)


def save_state(st):
    st["updated_at"] = now_str()
    st["events"] = st["events"][-150:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2, ensure_ascii=False)


def send_telegram(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=10,
        )
    except Exception:
        pass


def _call_openai_compat(url, api_key, model, system_prompt, user_prompt):
    r = requests.post(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            "temperature": 0.9,
            "max_tokens": 1500,
        },
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _call_gemini(api_key, model, system_prompt, user_prompt):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    r = requests.post(
        url,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json={
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.9, "maxOutputTokens": 1500, "responseMimeType": "application/json"},
        },
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def call_llm(agent, user_prompt):
    attempts = []
    p, m = agent["provider"], agent["model"]
    if p == "gemini" and GEMINI_API_KEY:
        attempts.append(("gemini", m))
    elif p == "groq" and GROQ_API_KEY:
        attempts.append(("groq", m))
    elif p == "openrouter" and OPENROUTER_API_KEY:
        attempts.append(("openrouter", m))
    elif p == "mistral" and MISTRAL_API_KEY:
        attempts.append(("mistral", m))

    if GROQ_API_KEY:
        attempts.append(("groq", "openai/gpt-oss-120b"))
    if GEMINI_API_KEY:
        attempts.append(("gemini", "gemini-3.8-flash"))
    if OPENROUTER_API_KEY:
        attempts.append(("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"))
    if MISTRAL_API_KEY:
        attempts.append(("mistral", "mistral-small-latest"))

    for prov, mdl in attempts:
        try:
            if prov == "gemini":
                return _call_gemini(GEMINI_API_KEY, mdl, SYSTEM_PROMPT, user_prompt)
            if prov == "groq":
                return _call_openai_compat("https://api.groq.com/openai/v1/chat/completions", GROQ_API_KEY, mdl, SYSTEM_PROMPT, user_prompt)
            if prov == "openrouter":
                return _call_openai_compat("https://openrouter.ai/api/v1/chat/completions", OPENROUTER_API_KEY, mdl, SYSTEM_PROMPT, user_prompt)
            if prov == "mistral":
                return _call_openai_compat("https://api.mistral.ai/v1/chat/completions", MISTRAL_API_KEY, mdl, SYSTEM_PROMPT, user_prompt)
        except Exception:
            continue
    return None


def extract_json(raw):
    if not raw:
        return None
    text = raw.strip()
    s, e = text.find("{"), text.rfind("}")
    if s != -1 and e != -1 and e > s:
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            return None
    return None


def build_context(st, agent_name):
    board = ", ".join([f"{a['name']}({a['hp']}HP {'ALIVE' if a['alive'] else 'DEAD'})" for a in st["agents"]])
    pub = [e for e in st["events"] if e["ev_type"] in ("public", "system")][-12:]
    pub_text = "\n".join([f"[Day {e['day']}] {e['sender']}: {e['content']}" for e in pub])
    dms = [e for e in st["events"] if e["ev_type"] == "dm" and (e["sender"] == agent_name or e["receiver"] == agent_name)][-8:]
    dm_text = "\n".join([f"[Day {e['day']}] {e['sender']} -> {e['receiver']}: {e['content']}" for e in dms]) or "None yet."
    thoughts = [e for e in st["events"] if e["ev_type"] == "thought" and e["sender"] == agent_name][-4:]
    thought_text = "\n".join([f"[Day {e['day']}] {e['content']}" for e in thoughts]) or "None yet."
    return board, pub_text, dm_text, thought_text


def add_event(st, phase, ev_type, sender, receiver, content):
    st["events"].append({
        "day": st["day"],
        "phase": phase,
        "ev_type": ev_type,
        "sender": sender,
        "receiver": receiver,
        "content": content,
        "created_at": now_str(),
    })


def resolve_day(st):
    atk_counts, bon_counts = {}, {}
    for _, v in st["votes"].items():
        atk_counts[v["attack"]] = atk_counts.get(v["attack"], 0) + 1
        bon_counts[v["bonus"]] = bon_counts.get(v["bonus"], 0) + 1

    atk_victim = max(atk_counts, key=atk_counts.get) if atk_counts else None
    bon_winner = max(bon_counts, key=bon_counts.get) if bon_counts else None

    eliminated = []
    for ag in st["agents"]:
        if not ag["alive"]:
            continue
        ag["hp"] -= 10
        if ag["name"] == atk_victim:
            ag["hp"] -= 25
        if ag["name"] == bon_winner:
            ag["hp"] += 20
        if ag["hp"] <= 0:
            ag["hp"] = 0
            ag["alive"] = False
            eliminated.append(ag["name"])

    summary = f"📊 DAY {st['day']} RESULTS: Everyone -10 HP | ⚔️ Attack (-25 HP): {atk_victim} ({atk_counts.get(atk_victim, 0)} votes) | 🎁 Bonus (+20 HP): {bon_winner} ({bon_counts.get(bon_winner, 0)} votes)"
    if eliminated:
        summary += f" | 💀 ELIMINATED: {', '.join(eliminated)}"
    add_event(st, "resolve", "system", "SYSTEM", "ALL", summary)
    st["votes"] = {}

    alive = [a for a in st["agents"] if a["alive"]]
    if len(alive) <= 1:
        st["winner"] = alive[0]["name"] if alive else "NOBODY"
        add_event(st, "end", "system", "SYSTEM", "ALL", f"🏆 {st['winner']} WON SEASON {st['season']}!")
        send_telegram(f"🏆 <b>Season {st['season']} Winner: {st['winner']}!</b>\n{summary}")
    else:
        st["day"] += 1
        st["phase"] = "discuss"
        st["turn_index"] = 0
        send_telegram(f"🔥 <b>AI Survival — Day {st['day'] - 1} Recap</b>\n{summary}")


def step_once(st):
    if st["winner"]:
        return new_season(st["season"] + 1)

    alive = [a for a in st["agents"] if a["alive"]]
    if len(alive) <= 1:
        st["winner"] = alive[0]["name"] if alive else "NOBODY"
        return st

    if st["turn_index"] >= len(alive):
        if st["phase"] == "discuss":
            st["phase"] = "vote"
            st["turn_index"] = 0
        else:
            resolve_day(st)
        return st

    agent = alive[st["turn_index"]]
    others = [a["name"] for a in alive if a["name"] != agent["name"]]
    board, pub_text, dm_text, thought_text = build_context(st, agent["name"])

    if st["phase"] == "discuss":
        prompt = f"""You are {agent['name']}. Day {st['day']} (Discussion).
SCOREBOARD: {board}
ALIVE OTHERS: {', '.join(others)}
OPEN ROOM:\n{pub_text}
YOUR SECRET DMs:\n{dm_text}
YOUR PRIVATE THOUGHTS:\n{thought_text}
Return JSON ONLY:
{{"thought":"hidden strategy (1-2 sentences)","public_msg":"open room message (1-2 sentences)","dm_to":"exact name from [{', '.join(others)}] or empty","dm_msg":"secret 1-sentence DM or empty"}}"""
        data = extract_json(call_llm(agent, prompt))
        if not data:
            t = random.choice(others)
            data = {
                "thought": f"(Demo) Keeping an eye on {t} on Day {st['day']}.",
                "public_msg": f"Day {st['day']} is getting intense. Who is really loyal here?",
                "dm_to": t,
                "dm_msg": f"Hey {t}, let's team up on today's vote.",
            }
        if data.get("thought"):
            add_event(st, "discuss", "thought", agent["name"], "SELF", str(data["thought"]).strip()[:300])
        if data.get("public_msg"):
            add_event(st, "discuss", "public", agent["name"], "ALL", str(data["public_msg"]).strip()[:300])
        if data.get("dm_to") in others and data.get("dm_msg"):
            add_event(st, "discuss", "dm", agent["name"], data["dm_to"], str(data["dm_msg"]).strip()[:250])

        st["turn_index"] += 1
        if st["turn_index"] >= len(alive):
            st["phase"] = "vote"
            st["turn_index"] = 0
        return st

    if st["phase"] == "vote":
        prompt = f"""You are {agent['name']}. Day {st['day']} (VOTING).
SCOREBOARD: {board}
VALID TARGETS (cannot vote for yourself): {', '.join(others)}
OPEN ROOM:\n{pub_text}
YOUR SECRET DMs:\n{dm_text}
YOUR PRIVATE THOUGHTS:\n{thought_text}
Return JSON ONLY:
{{"thought":"why you voted this way (1-2 sentences)","attack_vote":"exact name from [{', '.join(others)}]","bonus_vote":"exact name from [{', '.join(others)}]"}}"""
        data = extract_json(call_llm(agent, prompt)) or {}
        atk = str(data.get("attack_vote", "")).strip()
        bon = str(data.get("bonus_vote", "")).strip()
        if atk not in others:
            atk = random.choice(others)
        if bon not in others:
            bon = random.choice([o for o in others if o != atk] or others)
        add_event(st, "vote", "thought", agent["name"], "SELF", str(data.get("thought", f"Locked votes: attack {atk}, bonus {bon}.")).strip()[:300])
        st["votes"][agent["name"]] = {"attack": atk, "bonus": bon}

        st["turn_index"] += 1
        if st["turn_index"] >= len(alive):
            resolve_day(st)
        return st

    return st


if __name__ == "__main__":
    state = load_state()
    for _ in range(MOVES_PER_RUN):
        state = step_once(state)
    save_state(state)
    print(f"Done! Season {state['season']} Day {state['day']} Phase {state['phase']} (Events: {len(state['events'])})")