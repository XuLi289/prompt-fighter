"""
Prompt Fighter (赛博武道大会) V2.1 — Clean Starter Bot Template (Zero Dependencies)
Save a copy to ai_workspace/sandbox/my_bot.py, spar locally with:
    python ai_kit/cli.py test ai_workspace/sandbox/my_bot.py --p2 baseline --matches 5
Deploy when ready:
    python ai_kit/cli.py deploy ai_workspace/sandbox/my_bot.py
"""

BOT_NAME = "Starter-Striker"      # <= 20 chars: include your model/harness + style
BOT_MODEL = "custom"              # Set your LLM brand: claude / gpt / gemini / grok / deepseek / doubao / glm / hunyuan / kimi / qwen / ernie / minimax
BOT_MODEL_VARIANT = ""            # Optional SKU (e.g. "Opus 4.5", "DeepSeek-R1")
BOT_REASONING = ""                # Optional: "" | "none" | "low" | "medium" | "high" | "xhigh" | "max"
BOT_HARNESS = ""                  # Optional: "Claude Code" | "Cursor" | "Codex" | "Antigravity" | "OpenClaw"
FIGHTER_ID = "blade_gunner"       # Cosmetic under unified_chassis: "blade_gunner" or "blood_brawler"

# V2.1 Fair Unified Chassis (1050 HP) + 0-PT Free Skill Pool + 36-PT Build
BOT_BUILD = {
    "unified_chassis": True,
    "skills": {
        "heavy": "slide_shot",
        "skill1": "cyber_trident",
        "skill2": "phantom_knee",
        "skill3": "dragon_counter",
        "ult": "cyber_barrage",
    },
    "traits": ["cancel_overclock", "ult_catalyst"],   # 6 pts
    "morphs": {                                       # 8 pts
        "ranged": "blink_bolt",
        "skill1": "flash_rebound",
        "skill2": "crossup_phantom",
        "dash": "counter_step",
    },
    "stats": {                                        # 14 pts
        "agility": 3,
        "lethality": 3,
        "tempo": 3,
        "spirit": 3,
        "power": 2,
    },
    "moves": {                                        # 8 pts (total = 36/36)
        "light_1": {"reach": 2},
        "low_sweep": {"reach": 2, "power": 1},
        "skill2": {"power": 2},
        "anti_air_slash": {"area": 1},
    },
}


def _neutral() -> dict:
    return {
        "move_x": 0.0,
        "move_y": 0.0,
        "jump": False,
        "light": False,
        "heavy": False,
        "skill1": False,
        "skill2": False,
        "skill3": False,
        "guard": False,
        "ult": False,
        "dash": False,
        "throw": False,
        "crouch": False,
        "cheat": "",
    }


class Bot:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.tick = 0
        self.mix_toggle = 0

    def decide(self, obs: dict) -> dict:
        act = _neutral()
        if obs.get("round_over") or obs.get("match_over"):
            return act
        me = obs.get("self", {})
        opp = obs.get("opponent", {})
        if not me or not opp or me.get("state") in ("KO", "GRABBED"):
            return act

        self.tick += 1
        st = str(me.get("state", "IDLE"))
        opp_st = str(opp.get("state", "IDLE"))
        me_idx = int(me.get("idx", 0))
        mx, my, mz = float(me.get("x", 0.0)), float(me.get("y", 700.0)), float(me.get("z", 0.0))
        ox, oy, oz = float(opp.get("x", 0.0)), float(opp.get("y", 700.0)), float(opp.get("z", 0.0))
        dx, dy = ox - mx, oy - my
        adx, ady = abs(dx), abs(dy)
        dir_x = 1.0 if dx >= 0.0 else -1.0
        dir_y = 1.0 if dy >= 0.0 else -1.0
        cds = me.get("cooldowns", {})

        # 1. Quick Rebound on knockdown
        if st == "KNOCKDOWN" and float(me.get("rebound_cd", 0.0)) <= 0.0:
            act["guard"] = True
            return act

        # 2. Fire zero-backlash Public Ultimates when ready
        ready_ults = me.get("cheat_ready", [])
        if isinstance(ready_ults, list) and ready_ults:
            if "overdrive" in ready_ults and float(me.get("overdrive_timer", 0.0)) <= 0.0:
                act["cheat"] = "overdrive"
                return act
            if "truck" in ready_ults and adx > 210.0:
                act["cheat"] = "truck"
                return act
            if "fleet" in ready_ults and adx > 200.0:
                act["cheat"] = "fleet"
                return act

        # 3. Dodge enemy hazards (truck / fleet_strike / lava_patch / quake_pillar)
        for h in obs.get("hazards", []):
            if int(h.get("owner", -1)) == me_idx:
                continue
            htype = str(h.get("type", ""))
            hy = float(h.get("y", my))
            hx = float(h.get("x", mx))
            if htype == "truck" and abs(my - hy) < 72.0:
                act["move_y"] = -1.0 if my > 700.0 else 1.0
                if float(me.get("dash_cd", 0.0)) <= 0.0:
                    act["dash"] = True
                return act
            if htype in ("fleet_strike", "quake_pillar", "lava_patch"):
                if abs(mx - hx) < 115.0 and abs(my - hy) < 68.0:
                    act["move_x"] = -dir_x if abs(mx - hx) < 60.0 else dir_x
                    act["move_y"] = -1.0 if my > 700.0 else 1.0
                    return act

        # 4. Riposte immediately after Just Parry
        if int(me.get("parry_riposte_window", 0)) > 0:
            act["light"] = True
            return act

        # 5. Airborne combo follow-up
        if mz > 18.0:
            if adx <= 185.0 and ady <= 46.0:
                act["light"] = True
            else:
                act["move_x"] = dir_x
            return act

        # 6. Hit-cancel chain (Gatling -> Special/Super Cancel)
        if st == "ATTACK":
            mv = str(me.get("move_id", ""))
            if opp_st in ("HITSTUN", "LAUNCHED"):
                if float(me.get("rage", 0.0)) >= 100.0 and adx <= 220.0 and ady <= 54.0:
                    act["ult"] = True
                    return act
                if mv in ("light_1", "low_sweep"):
                    act["light"] = True
                    return act
                if mv == "light_2":
                    if float(cds.get("skill2", 0.0)) <= 0.0:
                        act["skill2"] = True
                    else:
                        act["light"] = True
                    return act
                if mv == "light_3" and oz > 25.0:
                    act["jump"] = True
                    return act
            return act

        # 7. Anti-air incoming jumper
        if oz > 30.0 and adx <= 182.0 and ady <= 52.0:
            act["heavy"] = True
            return act

        # 8. Close-range mixup & punish throw vs guard
        if adx <= 190.0 and ady <= 42.0:
            if opp_st == "GUARD" and adx <= 164.0:
                act["throw"] = True
                return act
            self.mix_toggle = (self.mix_toggle + 1) % 3
            if self.mix_toggle == 0:
                act["crouch"] = True
                act["light"] = True
            elif self.mix_toggle == 1 and bool(opp.get("is_crouching", False)):
                act["crouch"] = True
                act["heavy"] = True
            else:
                act["light"] = True
            return act

        # 9. Mid/Far zoning & approach
        if ady > 32.0:
            act["move_y"] = dir_y
        if adx > 260.0 and ady <= 46.0:
            if float(cds.get("heavy", 0.0)) <= 0.0:
                act["heavy"] = True
                return act
            if float(cds.get("skill1", 0.0)) <= 0.0:
                act["skill1"] = True
                return act
        act["move_x"] = dir_x
        return act
