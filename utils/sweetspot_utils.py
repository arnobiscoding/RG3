# sweetspot_utils.py

import os
import pandas as pd
from datetime import datetime

def read_betting_data(directory):
    """Read betting data from a directory of .txt files and return a DataFrame with columns
    [GameNumber, Number, Label, Target]."""
    data = []
    
    if not os.path.exists(directory):
        # If the folder doesn’t exist, return an empty DataFrame
        return pd.DataFrame(columns=["GameNumber", "Number", "Label", "Target"])
    
    for filename in os.listdir(directory):
        if not filename.endswith(".txt"):
            continue
        filepath = os.path.join(directory, filename)
        with open(filepath, 'r') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    game_number, number = map(int, line.split(","))
                    label = 0 if number < 5 else 1
                    data.append((game_number, number, label))
                except ValueError:
                    # Skip any malformed line
                    continue
    
    if not data:
        return pd.DataFrame(columns=["GameNumber", "Number", "Label", "Target"])
    
    df = pd.DataFrame(data, columns=["GameNumber", "Number", "Label"])
    df = df.sort_values("GameNumber")
    df.drop_duplicates(subset=["GameNumber"], keep="first", inplace=True)
    df.reset_index(drop=True, inplace=True)
    
    # “Target” is next round’s label
    df["Target"] = df["Label"].shift(-1)
    df.dropna(inplace=True)
    df["Target"] = df["Target"].astype(int)
    return df


def simulate_betting_strategy(df, sweetspot_a=1, sweetspot_b=1, starting_balance=7000, target_profit=1500):
    """
    Run one day’s simulation for given sweetspot parameters.
    Returns (metrics_dict, log_data_list).
    """
    Modest_Bets = [1, 3, 6, 12, 24, 49, 100, 205, 418, 854, 1743, 3559, 7266, 14835, 30288, 61838]
    
    balance = starting_balance
    bet_amount = Modest_Bets[0]
    loss_streak = 0
    max_loss_streak = 0
    lowest_balance = balance
    highest_balance = balance
    opposite_bet_counter = 0
    correct_predictions = 0
    total_bets = 0
    target_balance = starting_balance + target_profit
    
    log_data = []
    
    for _, row in df.iterrows():
        if balance >= target_balance:
            break
        if bet_amount > balance:
            break
        
        game_number = int(row["GameNumber"])
        number = int(row["Number"])
        true_label = int(row["Label"])
        next_label = int(row["Target"])
        
        # Decide whether to “flip” (opposite) or follow true_label
        if (loss_streak % (sweetspot_a + sweetspot_b)) >= sweetspot_a and opposite_bet_counter < sweetspot_b:
            bet_on = 1 if true_label == 0 else 0
            opposite_bet_counter += 1
        else:
            bet_on = true_label
            opposite_bet_counter = 0
        
        stake = bet_amount
        prev_balance = balance
        
        # Place bet
        balance -= stake
        total_bets += 1
        
        # Resolve bet
        if bet_on == next_label:
            # Win: payout = 1.96 × stake
            balance += stake * 1.96
            profit_loss = balance - prev_balance
            bet_amount = Modest_Bets[0]
            loss_streak = 0
            correct_predictions += 1
        else:
            # Loss
            loss_streak += 1
            profit_loss = -stake
            if loss_streak < len(Modest_Bets):
                bet_amount = Modest_Bets[loss_streak]
            else:
                bet_amount = Modest_Bets[-1]
        
        # Update stats
        max_loss_streak = max(max_loss_streak, loss_streak)
        lowest_balance = min(lowest_balance, balance)
        highest_balance = max(highest_balance, balance)
        
        log_data.append((game_number, number, bet_on, stake, balance, loss_streak, profit_loss))
    
    accuracy = (correct_predictions / total_bets * 100) if total_bets > 0 else 0
    metrics = {
        "final_balance": balance,
        "profit_loss": balance - starting_balance,
        "max_loss_streak": max_loss_streak,
        "lowest_balance": lowest_balance,
        "highest_balance": highest_balance,
        "accuracy": accuracy,
        "total_bets": total_bets,
        "target_reached": balance >= target_balance
    }
    return metrics, log_data


def find_optimal_sweetspot(start_date_str, end_date_str, starting_balance=7000, target_profit=1500):
    """
    For each date in [start_date .. end_date], gather that day’s data and
    test every (A, B) combination (A in {2,4,6,8,10}, B in {2..10}).  
    Return the first (A, B) such that every single day in the range reaches its
    target profit. If none “perfect” combination exists, return (2, 2).
    
    Example arguments:
      start_date_str = "2025-03-28"
      end_date_str   = "2025-04-24"
    """
    # Convert to pandas Timestamps
    start_dt = pd.to_datetime(start_date_str)
    end_dt   = pd.to_datetime(end_date_str)
    
    all_dfs = []
    for single_date in pd.date_range(start_dt, end_dt):
        date_str_disk = single_date.strftime("%d-%m-%Y")
        directory_path = f"D:/Python Projects/Restless Gambler 2/Data Logs/{date_str_disk}/WinGo"
        df_day = read_betting_data(directory_path)
        if not df_day.empty:
            all_dfs.append(df_day)
    
    if not all_dfs:
        # If no data found in that window
        return 2, 2
    
    # Try combinations
    for a in range(2, 11, 2):
        for b in range(2, 11):
            success_count = 0
            for df_day in all_dfs:
                metrics, _ = simulate_betting_strategy(
                    df_day, sweetspot_a=a, sweetspot_b=b,
                    starting_balance=starting_balance,
                    target_profit=target_profit
                )
                if metrics["target_reached"]:
                    success_count += 1
            if success_count == len(all_dfs):
                return a, b
    
    return 2, 2
