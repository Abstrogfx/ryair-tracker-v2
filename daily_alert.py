import os
from datetime import date, datetime

import pandas as pd

from ryanair_core import load_config, scan_routes, send_telegram_message


def format_watcher_section(watcher: dict, df: pd.DataFrame) -> tuple[str, bool]:
    name = watcher["name"]
    target = float(watcher.get("target_price", 999))

    if df.empty:
        return f"<b>{name}</b>\n• No direct flights found.\n", False

    drops = df[df["Δ vs Prev (€)"].notna() & (df["Δ vs Prev (€)"] < 0)]
    hits = df[df["Ticket (€)"] <= target]
    has_trigger = (not drops.empty) or (not hits.empty)

    lines = [f"<b>✈️ {name}</b> ({watcher['start_date']} → {watcher['end_date']})"]

    if not drops.empty:
        lines.append("🔥 <b>PRICE DROPS:</b>")
        for _, r in drops.head(4).iterrows():
            lines.append(
                f"  • {r['From']}→{r['To']} {r['Date']} ({r['Departure']}): "
                f"<b>€{r['Ticket (€)']:.2f}</b> ({r['Δ vs Prev (€)']:+.2f}€) "
                f"— <a href=\"{r['Book']}\">Book</a>"
            )

    if not hits.empty:
        lines.append(f"🎯 <b>UNDER €{target:.0f} TARGET:</b>")
        for _, r in hits.head(3).iterrows():
            lines.append(
                f"  • {r['From']}→{r['To']} {r['Date']}: "
                f"<b>€{r['Ticket (€)']:.2f}</b> (True: €{r['True Total (€)']:.2f}) "
                f"— <a href=\"{r['Book']}\">Book</a>"
            )

    lines.append("🏆 <b>Top 3 Cheapest (True Total):</b>")
    for _, r in df.head(3).iterrows():
        delta_txt = (
            f" ({r['Δ vs Prev (€)']:+.2f}€)"
            if pd.notna(r["Δ vs Prev (€)"]) and r["Δ vs Prev (€)"] != 0
            else ""
        )
        lines.append(
            f"  • {r['From']}→{r['To']} {r['Date']} {r['Day'][:3]} {r['Departure']}: "
            f"€{r['Ticket (€)']:.2f} | True <b>€{r['True Total (€)']:.2f}</b>{delta_txt} "
            f"— <a href=\"{r['Book']}\">Book</a>"
        )

    return "\n".join(lines) + "\n", has_trigger


def run_alerts() -> tuple[bool, str]:
    cfg = load_config()
    tg = cfg.get("telegram", {})
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN") or tg.get("bot_token", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID") or tg.get("chat_id", "")
    watchers = cfg.get("watchers", [])
    transfer_costs = cfg.get("transfer_costs", {})

    if not watchers:
        return False, "No watchers configured."

    sections = []
    for w in watchers:
        start_d = date.fromisoformat(w["start_date"])
        end_d = date.fromisoformat(w["end_date"])
        df = scan_routes(
            w["origins"],
            w["destinations"],
            start_d,
            end_d,
            transfer_costs=transfer_costs,
            save_history=True,
        )
        section_text, triggered = format_watcher_section(w, df)
        if w.get("drops_or_target_only") and not triggered:
            continue
        sections.append(section_text)

    if not sections:
        return True, "Scan finished — no price drops or target hits today (notification skipped)."

    header = f"📡 <b>Daily Ryanair Radar</b> — {datetime.now().strftime('%d %b %Y, %H:%M')}\n\n"
    full_msg = header + "\n".join(sections)

    ok, info = send_telegram_message(bot_token, chat_id, full_msg)
    if ok:
        return True, "Telegram alert sent successfully!"
    return False, f"Telegram error: {info}"


if __name__ == "__main__":
    success, message = run_alerts()
    print(message)
    if not success:
        raise SystemExit(1)