"""Visual identity: colours, CSS, Plotly template and plain-language metric glossary."""

PROFIT, LOSS, WARN, INFO, MUTED = "#2ee6a6", "#ff5c7a", "#ffb454", "#7aa7ff", "#8b93a7"
ACCENT, ACCENT2 = "#8b7bff", "#2ee6a6"
BG, PANEL, PANEL2, LINE, TEXT = "#0b0e14", "#121722", "#171d2b", "#232b3d", "#e8ecf6"
SERIES = ["#8b7bff", "#2ee6a6", "#ffb454", "#7aa7ff", "#ff7ad9", "#5fd4f4", "#c3e86d"]

STATUS = {
    "real-time": (PROFIT, "Real-time"),
    "delayed": (WARN, "Delayed"),
    "stale": (LOSS, "Stale"),
    "unavailable": (MUTED, "Unavailable"),
}

GLOSSARY = {
    "equity": "Everything the account is worth right now: cash plus open positions at current prices.",
    "net_pnl": "Profit or loss after trading costs, excluding money you deposited.",
    "twr": "Time-weighted return: performance of the strategy itself, ignoring when you added money.",
    "mwr": "Money-weighted return: your personal annualised return, which depends on when deposits happened.",
    "max_drawdown": "Largest fall from a previous high. -20% means the account once dropped a fifth from its peak.",
    "sharpe": "Return per unit of volatility. Higher is better; below about 1 is unremarkable. Unreliable on short histories.",
    "sortino": "Like Sharpe but only counts downside swings.",
    "profit_factor": "Money won divided by money lost. Above 1 means winners outweighed losers; needs many trades to trust.",
    "win_rate": "Share of trades that made money. A low win rate can still profit if winners are large.",
    "expectancy": "Average profit per trade after costs.",
    "exposure": "Share of the account currently invested rather than held in cash.",
    "leverage": "Borrowed multiple on your money. 2x doubles gains AND losses and can wipe out the position.",
    "liquidation": "The price where a leveraged position is force-closed because losses used up its collateral.",
    "es": "Expected shortfall: the average loss in the worst 5% of cases. Describes how bad bad days get.",
    "ruin": "Chance the account falls below a minimum survivable balance in the simulations. Simulated, not a forecast.",
    "buying_power": "Cash available for new positions. Equals cash here because leverage is off in paper trading.",
    "freshness": "How old the newest price is. 'Real-time' needs a real-time feed; free Yahoo data is delayed.",
    "benchmark": "What the same money would have done in the S&P 500 (SPY, dividends reinvested) with identical deposits.",
}

CSS = f"""
<style>
:root {{ --bg:{BG}; --panel:{PANEL}; --panel2:{PANEL2}; --line:{LINE}; --text:{TEXT}; }}
.stApp {{ background: radial-gradient(1200px 600px at 10% -10%, #1a1f3a 0%, {BG} 55%); color:{TEXT}; }}
[data-testid="stSidebar"] {{ background:{PANEL}; border-right:1px solid {LINE}; }}
h1,h2,h3 {{ letter-spacing:-0.02em; font-weight:650; }}
.qa-brand {{ font-size:1.35rem; font-weight:750; letter-spacing:-0.03em; }}
.qa-brand span {{ color:{ACCENT}; }}
.qa-card {{ background:{PANEL}; border:1px solid {LINE}; border-radius:14px; padding:16px 18px; }}
.qa-card h4 {{ margin:0 0 6px 0; font-size:.78rem; color:{MUTED}; font-weight:600; text-transform:uppercase; letter-spacing:.06em; }}
.qa-big {{ font-size:1.9rem; font-weight:700; letter-spacing:-0.02em; line-height:1.1; }}
.qa-sub {{ color:{MUTED}; font-size:.82rem; margin-top:4px; }}
.qa-pill {{ display:inline-block; padding:2px 10px; border-radius:999px; font-size:.74rem; font-weight:650; border:1px solid currentColor; }}
.qa-banner {{ border-radius:12px; padding:10px 14px; font-weight:600; margin-bottom:10px; border:1px solid; }}
.qa-profit {{ color:{PROFIT}; }} .qa-loss {{ color:{LOSS}; }} .qa-warn {{ color:{WARN}; }} .qa-muted {{ color:{MUTED}; }}
.qa-lock {{ text-align:center; padding:60px 20px; border:1px dashed {LOSS}; border-radius:16px; background:#1a1218; }}
[data-testid="stMetricValue"] {{ font-weight:700; }}
div[data-testid="stTabs"] button {{ font-weight:600; }}
</style>
"""

MODE_BANNERS = {
    "Backtest": (INFO, "BACKTEST - historical simulation on past data. Not real trading, not a forecast."),
    "Paper": (
        WARN,
        "PAPER TRADING - simulated account. No real money moves. Prices come from free delayed data.",
    ),
    "Live": (
        LOSS,
        "LIVE TRADING - DISABLED. No broker is connected and real-money execution is not authorised.",
    ),
}


def plotly_layout(fig, height: int = 380, title: str | None = None):
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Inter, -apple-system, Segoe UI, sans-serif", "color": TEXT, "size": 12},
        height=height,
        margin={"l": 8, "r": 8, "t": 36 if title else 10, "b": 8},
        title={"text": title, "x": 0.01, "font": {"size": 14}} if title else None,
        legend={"orientation": "h", "y": 1.08, "x": 0},
        hoverlabel={"bgcolor": PANEL2, "bordercolor": LINE},
        xaxis={"gridcolor": "rgba(255,255,255,0.04)", "zeroline": False},
        yaxis={"gridcolor": "rgba(255,255,255,0.06)", "zeroline": False},
        colorway=SERIES,
    )
    return fig


def money(x: float | None, signed: bool = False) -> str:
    if x is None:
        return "n/a"
    return f"{x:+,.2f}".replace("+", "+$").replace("-", "-$") if signed else f"${x:,.2f}"


def pct(x: float | None, digits: int = 2, signed: bool = True) -> str:
    if x is None:
        return "n/a"
    return f"{x * 100:{'+' if signed else ''}.{digits}f}%"


def tone(x: float | None) -> str:
    return "qa-muted" if x is None or x == 0 else "qa-profit" if x > 0 else "qa-loss"
