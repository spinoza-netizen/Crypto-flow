
# ==========================================
# RISK TIER TABLE
# Format: (upper_limit, max_leverage, MMR)
# MMR is stored as a decimal.
# ==========================================

RISK_TIERS = [
    (100_000,      200, 0.003),
    (400_000,      150, 0.004),
    (1_000_000,    100, 0.005),
    (4_000_000,     75, 0.0065),
    (10_000_000,    50, 0.01),
    (20_000_000,    25, 0.02),
    (30_000_000,    20, 0.025),
    (50_000_000,    10, 0.05),
    (80_000_000,     5, 0.10),
    (120_000_000,    2, 0.25),
    (200_000_000,    1, 0.50),
]


def get_risk_tier(notional):
    for i, (upper, max_lev, mmr) in enumerate(RISK_TIERS):
        if notional < upper or i == len(RISK_TIERS) - 1:
            lower = 0 if i == 0 else RISK_TIERS[i - 1][0]

            return {
                "tier": i + 1,
                "lower_limit": lower,
                "upper_limit": upper,
                "max_leverage": max_lev,
                "mmr": mmr
            }

    raise ValueError("Position exceeds the configured risk tiers.")


# ==========================================
# POSITION CALCULATOR
# ==========================================

def calculate_position(entry, margin, leverage, side,
                       fee_open, fee_close):

    if entry <= 0 or margin <= 0 or leverage <= 0:
        raise ValueError("Invalid entry, margin or leverage.")

    side = side.lower()

    # Position size
    notional = margin * leverage
    Q = notional / entry

    # Automatically select risk tier
    tier = get_risk_tier(notional)
    mmr = tier["mmr"]

    # Check tier leverage limit
    if leverage > tier["max_leverage"]:
        raise ValueError("Leverage exceeds this tier's maximum.")

    # Opening fee
    F_open = notional * fee_open

    # Liquidation price
    if side == "long":
        denominator = Q * (1 - mmr - fee_close)

        if denominator <= 0:
            raise ValueError("Invalid liquidation denominator.")

        P_liq = (Q * entry - margin + F_open) / denominator

    elif side == "short":
        denominator = Q * (1 + mmr + fee_close)

        P_liq = (Q * entry + margin - F_open) / denominator

    else:
        raise ValueError("Side must be long or short.")

    # Closing fee at liquidation
    F_close = Q * P_liq * fee_close

    # Maintenance margin
    MM = Q * P_liq * mmr

    # Unrealized PnL at liquidation
    if side == "long":
        UPNL_liq = Q * (P_liq - entry)
    else:
        UPNL_liq = Q * (entry - P_liq)

    equity_liq = margin - F_open + UPNL_liq

    return {
        "side": side,
        "entry": entry,
        "margin": margin,
        "leverage": leverage,
        "notional": notional,
        "quantity": Q,

        "tier": tier["tier"],
        "tier_max_leverage": tier["max_leverage"],
        "mmr": mmr,

        "fee_open_rate": fee_open,
        "fee_close_rate": fee_close,
        "fee_open": F_open,

        "liquidation_price": P_liq,
        "fee_close": F_close,
        "maintenance_margin": MM,

        "upnl_at_liquidation": UPNL_liq,
        "equity_at_liquidation": equity_liq
    }


# ==========================================
# STOP ANALYSIS
# ==========================================

def evaluate_stop(position, stop_price):

    side = position["side"]
    entry = position["entry"]
    Q = position["quantity"]

    if side == "long":
        gap = stop_price - position["liquidation_price"]
        stop_upnl = Q * (stop_price - entry)

    else:
        gap = position["liquidation_price"] - stop_price
        stop_upnl = Q * (entry - stop_price)

    stop_close_fee = Q * stop_price * position["fee_close_rate"]

    net_pnl = (
        stop_upnl
        - position["fee_open"]
        - stop_close_fee
    )

    return {
        "stop_price": stop_price,
        "stop_upnl": stop_upnl,
        "stop_close_fee": stop_close_fee,
        "net_pnl": net_pnl,
        "distance_from_liquidation": gap,
        "stop_before_liquidation": gap > 0
    }


# ==========================================
# FIND MAXIMUM SAFE LEVERAGE
# ==========================================

def find_max_safe_leverage(
    entry, stop, margin, side,
    fee_open, fee_close,
    max_leverage=200,
    safety_buffer_pct=0.5,
    step=0.01
):

    side = side.lower()

    if side == "long" and not (0 < stop < entry):
        raise ValueError("LONG stop must be below entry.")

    if side == "short" and not (stop > entry):
        raise ValueError("SHORT stop must be above entry.")

    required_gap = entry * safety_buffer_pct / 100

    best = None
    best_stop = None

    n = int(max_leverage / step)

    for i in range(1, n + 1):

        leverage = round(i * step, 8)
        notional = margin * leverage

        tier = get_risk_tier(notional)

        # Check tier's maximum allowed leverage
        if leverage > tier["max_leverage"]:
            continue

        try:
            position = calculate_position(
                entry, margin, leverage, side,
                fee_open, fee_close
            )

            stop_result = evaluate_stop(position, stop)

            gap = stop_result["distance_from_liquidation"]

            if gap >= required_gap:
                best = position
                best_stop = stop_result

        except ValueError:
            continue

    return best, best_stop


# ==========================================
# REPORT
# ==========================================

def print_report(position, stop_result):

    print("\n" + "=" * 55)
    print("POSITION CALCULATION REPORT")
    print("=" * 55)

    for key, value in position.items():
        if isinstance(value, float):
            print(f"{key:32s}: {value:.10f}")
        else:
            print(f"{key:32s}: {value}")

    print("\n" + "-" * 55)
    print("STOP ANALYSIS")
    print("-" * 55)

    for key, value in stop_result.items():
        if isinstance(value, float):
            print(f"{key:32s}: {value:.10f}")
        else:
            print(f"{key:32s}: {value}")

    print("\n" + "-" * 55)
    print("LIQUIDATION VALIDATION")
    print("-" * 55)

    equity = position["equity_at_liquidation"]
    required = (
        position["maintenance_margin"]
        + position["fee_close"]
    )

    print(f"Position equity       : {equity:.10f}")
    print(f"MM + Closing fee      : {required:.10f}")
    print(f"Difference            : {equity - required:.12f}")


# ==========================================
# USER INPUTS
# ==========================================

side = input("Position side (long/short): ").strip().lower()

entry = float(input("Entry price: "))
stop = float(input("Stop price: "))
margin = float(input("Isolated margin (USDT): "))

fee_open = float(input("Opening fee rate (e.g. 0.0005): "))
fee_close = float(input("Closing fee rate (e.g. 0.0005): "))

max_leverage = float(input("Maximum leverage to test: "))

safety_buffer_pct = float(
    input("Safety buffer % (e.g. 0.5): ")
)

best, best_stop = find_max_safe_leverage(
    entry=entry,
    stop=stop,
    margin=margin,
    side=side,
    fee_open=fee_open,
    fee_close=fee_close,
    max_leverage=max_leverage,
    safety_buffer_pct=safety_buffer_pct,
    step=0.01
)

if best is None:
    print("\nNo leverage satisfies the safety condition.")

else:
    print("\nMAXIMUM SAFE LEVERAGE:", best["leverage"])
    print_report(best, best_stop)
