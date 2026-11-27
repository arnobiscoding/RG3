"""
escape_sniper.py

Low-turnover "+200 Tk/day" Size (Big/Small) Sniper strategy with Escape Mode.

Why this improves over sweetspot_utils.py:
1. Bets ONLY on Big/Small (1.96x payout, -2.0% house edge vs -6.9% on Color / -11.8% on Violet).
2. Replaces 300+ daily 1-Tk Martingale bets (~2,730+ Tk daily turnover, -53 Tk/day fee drag)
   with an Exact-Target Sniper (~1.9 bets/day, ~1,027 Tk daily turnover, -20.5 Tk/day fee drag).
3. Waits for a streak >= 6 of Big or Small before entering (prevents overtrading; only busts
   if the streak extends to 11+ consecutive identical sizes on the active sequence).
4. Uses "Escape Mode" on emergency bullets 4 & 5: aims for +200 Tk on bullets 1-3 (87.5% of days),
   and switches to 0-Tk break-even recovery on bullets 4-5 (9.38% of days) and stops for the day,
   cutting required bankroll from 7,000 Tk down to 6,283 Tk.
"""

from math import ceil
import pandas as pd


# Precomputed stakes for Target = +200 Tk on 1.96x payout:
# Bullets 1-3 target +200 Tk net profit; Bullets 4-5 target 0 Tk break-even escape.
ESCAPE_SNIPER_STAKES = [209, 427, 871, 1570, 3206]  # Max risk: 6,283 Tk
PURE_SNIPER_STAKES = [209, 427, 871, 1779, 3632]    # Max risk: 6,918 Tk


def build_sniper_ladder(target_profit=200.0, total_bullets=5, escape_from_bullet=4, payout_mult=1.96):
    """
    Build exact integer bet stakes for a daily target.
    - Bullets 1 .. (escape_from_bullet - 1): win achieves +target_profit.
    - Bullets escape_from_bullet .. total_bullets: win recovers 100% of session losses (0 loss escape).
    """
    net_win_mult = payout_mult - 1.0  # 0.96
    stakes = []
    cum_loss = 0
    for b in range(1, total_bullets + 1):
        goal = target_profit if b < escape_from_bullet else 0.0
        stake = int(ceil((cum_loss + goal) / net_win_mult))
        stakes.append(stake)
        cum_loss += stake
    return stakes


def simulate_day_sniper(numbers, wait_streak=6, stakes=None):
    """
    Simulate one day of Wingo draws (chronological iterable of integers 0-9).

    Rules:
    - Track consecutive Big (5-9 -> 1) or Small (0-4 -> 0) streak.
    - Trigger entry when streak >= wait_streak.
    - Bet the OPPOSITE size using `stakes[bullet_idx]`.
    - Stop immediately for the day upon ANY win (either +200 Tk target on bullets 1-3,
      or +0 Tk emergency escape on bullets 4-5) OR if all bullets are exhausted.
    """
    if stakes is None:
        stakes = ESCAPE_SNIPER_STAKES

    sizes = [1 if int(n) >= 5 else 0 for n in numbers]
    if len(sizes) < 2:
        return {"pnl": 0.0, "bets": 0, "wagered": 0, "outcome": "NO_TRIGGER", "log": []}

    pnl = 0.0
    bullet_idx = 0
    wagered = 0
    in_sequence = False
    cur_streak = 1
    log = []

    for i in range(1, len(sizes)):
        if in_sequence or cur_streak >= wait_streak:
            in_sequence = True
            stake = stakes[bullet_idx]
            bet_big = 1 - sizes[i - 1]  # bet against the streak
            wagered += stake

            won = (sizes[i] == bet_big)
            if won:
                pnl += stake * 0.96
                outcome = "TARGET_HIT" if pnl >= 100.0 else "ESCAPED_BREAKEVEN"
                log.append((i, bullet_idx + 1, "BIG" if bet_big else "SMALL", stake, "WIN", round(pnl, 2)))
                return {
                    "pnl": round(pnl, 2),
                    "bets": len(log),
                    "wagered": wagered,
                    "outcome": outcome,
                    "log": log,
                }
            else:
                pnl -= stake
                log.append((i, bullet_idx + 1, "BIG" if bet_big else "SMALL", stake, "LOSS", round(pnl, 2)))
                bullet_idx += 1
                if bullet_idx >= len(stakes):
                    return {
                        "pnl": round(pnl, 2),
                        "bets": len(log),
                        "wagered": wagered,
                        "outcome": "BUST",
                        "log": log,
                    }

        if sizes[i] == sizes[i - 1]:
            cur_streak += 1
        else:
            cur_streak = 1

    return {
        "pnl": round(pnl, 2),
        "bets": len(log),
        "wagered": wagered,
        "outcome": "INCOMPLETE",
        "log": log,
    }


def next_live_action(recent_numbers, current_bullet_idx=0, wait_streak=6, stakes=None):
    """
    Helper for live play: pass recent chronological numbers (at least `wait_streak` items)
    and your current bullet index (0 if not yet in a sequence today).
    Returns (action_str, stake_tk).
    """
    if stakes is None:
        stakes = ESCAPE_SNIPER_STAKES
    if current_bullet_idx >= len(stakes):
        return ("STOP_FOR_DAY_BUST", 0)
    if not recent_numbers:
        return ("WAIT", 0)

    sizes = [1 if int(n) >= 5 else 0 for n in recent_numbers]
    last_size = sizes[-1]
    streak = 0
    for s in reversed(sizes):
        if s == last_size:
            streak += 1
        else:
            break

    if current_bullet_idx > 0 or streak >= wait_streak:
        bet_side = "SMALL (0-4)" if last_size == 1 else "BIG (5-9)"
        return (f"BET {bet_side}", stakes[current_bullet_idx])

    return (f"WAIT (current streak={streak}/{wait_streak})", 0)


if __name__ == "__main__":
    import os

    csv_path = os.path.join(os.path.dirname(__file__), "..", "data", "wingo_01-04-2025_to_20-04-2025.csv")
    raw = pd.read_csv(csv_path)
    df = raw.drop_duplicates(subset=["period"]).sort_values("period").reset_index(drop=True)
    df["dt_sort"] = pd.to_datetime(df["date_folder"], format="%d-%m-%Y")

    print("=== Escape Sniper (+200 Tk/day, wait_streak=6, max_risk=6,283 Tk) ===")
    print(f"Ladder stakes: {ESCAPE_SNIPER_STAKES} (sum = {sum(ESCAPE_SNIPER_STAKES)} Tk)\n")

    total_pnl = 0.0
    total_bets = 0
    total_wagered = 0
    for dt, grp in df.groupby("dt_sort", sort=True):
        res = simulate_day_sniper(grp["number"].values, wait_streak=6, stakes=ESCAPE_SNIPER_STAKES)
        total_pnl += res["pnl"]
        total_bets += res["bets"]
        total_wagered += res["wagered"]
        print(
            f"{dt.strftime('%Y-%m-%d')} | {res['outcome']:17s} | "
            f"Bets={res['bets']} | Wagered={res['wagered']:4d} Tk | PnL={res['pnl']:+7.2f} Tk"
        )

    print("-" * 72)
    print(
        f"20-Day Summary | Total PnL: {total_pnl:+.2f} Tk | "
        f"Avg Bets/Day: {total_bets / 20:.2f} | Avg Turnover/Day: {total_wagered / 20:.1f} Tk"
    )
