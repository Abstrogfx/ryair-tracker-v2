from datetime import date, timedelta

import pandas as pd
import streamlit as st

from daily_alert import run_alerts
from ryanair_core import (
    DEFAULT_AIRPORTS,
    combine_round_trips,
    detect_telegram_chat_id,
    load_config,
    load_history,
    save_config,
    scan_routes,
    send_telegram_message,
)

st.set_page_config(page_title="Ryanair Radar", page_icon="✈️", layout="wide")


def style_price(val, min_p, max_p):
    if pd.isna(val):
        return ""
    ratio = (val - min_p) / (max_p - min_p) if max_p > min_p else 0.0
    red = int(220 * ratio)
    green = int(180 * (1 - ratio))
    return f"background-color: rgba({red}, {green}, 90, 0.35); font-weight: 600;"


def style_delta(val):
    if pd.isna(val) or val == 0:
        return ""
    if val < 0:
        return "color: #2ecc71; font-weight: 700;"
    return "color: #ff6b6b; font-weight: 700;"


def init_state():
    if "origins" not in st.session_state:
        st.session_state["origins"] = ["FKB", "HHN", "CGN", "NRN"]
    if "destinations" not in st.session_state:
        st.session_state["destinations"] = ["AGA", "RAK"]


def swap_airports():
    st.session_state["origins"], st.session_state["destinations"] = (
        st.session_state["destinations"],
        st.session_state["origins"],
    )


def main():
    init_state()
    cfg = load_config()
    airports = DEFAULT_AIRPORTS

    st.title("✈️ Ryanair Multi-Airport Radar")

    # Sidebar: Ground Transfer Costs
    with st.sidebar:
        st.header("🚆 Door-to-Door Transfer Costs (€)")
        st.caption("Added per leg to show the true cost (e.g., €0 with Deutschlandticket, €18 Hahn shuttle, €13 Marrakech CTM bus).")
        transfer_costs = cfg.get("transfer_costs", {}).copy()
        for code in ["FKB", "HHN", "CGN", "NRN", "AGA", "RAK"]:
            transfer_costs[code] = st.number_input(
                f"{code} transfer (€)",
                min_value=0.0,
                max_value=200.0,
                value=float(transfer_costs.get(code, 0.0)),
                step=1.0,
            )
        if st.button("Save Transfer Costs", use_container_width=True):
            cfg["transfer_costs"] = transfer_costs
            save_config(cfg)
            st.success("Saved!")

    tab_search, tab_history, tab_alerts = st.tabs(
        ["🔍 Flight Search", "📉 Price History", "🤖 Daily Telegram Alerts"]
    )

    # ---------------------------------------------------------
    # TAB 1: FLIGHT SEARCH (ONE-WAY & ROUND-TRIP MIX-AND-MATCH)
    # ---------------------------------------------------------
    with tab_search:
        mode = st.radio(
            "Trip Mode",
            ["One-Way", "Round-Trip (Mix & Match Airports)"],
            horizontal=True,
        )

        col1, col_swap, col2 = st.columns([5, 1, 5])
        with col1:
            origins = st.multiselect(
                "Origin Airports",
                options=sorted(airports.keys()),
                key="origins",
                format_func=lambda x: airports.get(x, x),
            )
        with col_swap:
            st.write("")
            st.write("")
            st.button("⇄", on_click=swap_airports, help="Swap Origin & Destination", use_container_width=True)
        with col2:
            destinations = st.multiselect(
                "Destination Airports",
                options=sorted(airports.keys()),
                key="destinations",
                format_func=lambda x: airports.get(x, x),
            )

        today = date.today()
        max_date = today + timedelta(days=365)
        default_start = max(today, date(2027, 3, 21))
        default_end = max(default_start, date(2027, 4, 9))

        col3, col4 = st.columns(2)
        with col3:
            start_date = st.date_input("Window Start", min_value=today, max_value=max_date, value=default_start)
        with col4:
            end_date = st.date_input("Window End", min_value=start_date, max_value=max_date, value=default_end)

        if mode.startswith("Round-Trip"):
            max_possible = max(1, (end_date - start_date).days)
            default_min = min(10, max_possible)
            default_max = min(19, max_possible)
            stay_range = st.slider(
                "Trip Duration (days)",
                min_value=1,
                max_value=max(2, max_possible),
                value=(default_min, max(default_min, default_max)),
            )
            selected_days = []
        else:
            days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            selected_days = st.multiselect("Filter by Day of Week (optional)", options=days, default=[])

        if st.button("🚀 Search Flights", type="primary"):
            if not origins or not destinations:
                st.warning("Select at least one origin and one destination.")
            else:
                progress = st.progress(0.0, text="Scanning Ryanair monthly fares...")

                def update_bar(pct, msg):
                    progress.progress(min(pct, 1.0), text=msg)

                if mode == "One-Way":
                    df = scan_routes(
                        origins,
                        destinations,
                        start_date,
                        end_date,
                        selected_days=selected_days,
                        transfer_costs=transfer_costs,
                        save_history=True,
                        progress_callback=update_bar,
                    )
                    progress.empty()

                    if df.empty:
                        st.warning("No direct flights found for those dates and airports.")
                    else:
                        min_total = df["True Total (€)"].min()
                        min_ticket = df["Ticket (€)"].min()
                        drops = df["Δ vs Prev (€)"].dropna()
                        biggest_drop = drops.min() if not drops.empty and drops.min() < 0 else None

                        m1, m2, m3 = st.columns(3)
                        m1.metric("Cheapest True Total", f"€{min_total:.2f}")
                        m2.metric("Cheapest Base Ticket", f"€{min_ticket:.2f}")
                        m3.metric(
                            "Biggest Drop vs Last Scan",
                            f"€{biggest_drop:.2f}" if biggest_drop is not None else "No drop yet",
                        )

                        max_total = df["True Total (€)"].max()
                        styled = (
                            df.style.map(lambda v: style_price(v, min_total, max_total), subset=["True Total (€)"])
                            .map(style_delta, subset=["Δ vs Prev (€)"])
                            .format(
                                {
                                    "Ticket (€)": "€{:.2f}",
                                    "Transfer (€)": "€{:.2f}",
                                    "True Total (€)": "€{:.2f}",
                                    "Δ vs Prev (€)": lambda x: "—" if pd.isna(x) else f"{x:+.2f}€",
                                }
                            )
                        )
                        st.dataframe(
                            styled,
                            use_container_width=True,
                            hide_index=True,
                            column_config={
                                "Book": st.column_config.LinkColumn("Book", display_text="Open ↗")
                            },
                        )
                else:
                    df_out = scan_routes(
                        origins,
                        destinations,
                        start_date,
                        end_date,
                        transfer_costs=transfer_costs,
                        save_history=True,
                        progress_callback=lambda p, m: update_bar(p * 0.5, f"Outbound: {m}"),
                    )
                    df_ret = scan_routes(
                        destinations,
                        origins,
                        start_date,
                        end_date,
                        transfer_costs=transfer_costs,
                        save_history=True,
                        progress_callback=lambda p, m: update_bar(0.5 + p * 0.5, f"Return: {m}"),
                    )
                    progress.empty()

                    combos = combine_round_trips(df_out, df_ret, stay_range[0], stay_range[1])
                    if combos.empty:
                        st.warning("No round-trip combinations match that date window and stay duration.")
                    else:
                        best = combos.iloc[0]
                        m1, m2, m3 = st.columns(3)
                        m1.metric("Cheapest Round-Trip (True Total)", f"€{best['True Total (€)']:.2f}")
                        m2.metric("Best Tickets Only", f"€{best['Tickets (€)']:.2f}")
                        m3.metric("Best Stay Length", f"{int(best['Days'])} days")

                        min_c, max_c = combos["True Total (€)"].min(), combos["True Total (€)"].max()
                        styled = (
                            combos.head(60)
                            .style.map(lambda v: style_price(v, min_c, max_c), subset=["True Total (€)"])
                            .format(
                                {
                                    "Tickets (€)": "€{:.2f}",
                                    "Transfers (€)": "€{:.2f}",
                                    "True Total (€)": "€{:.2f}",
                                }
                            )
                        )
                        st.dataframe(
                            styled,
                            use_container_width=True,
                            hide_index=True,
                            column_config={
                                "Book Out": st.column_config.LinkColumn("Outbound", display_text="Book Out ↗"),
                                "Book Ret": st.column_config.LinkColumn("Return", display_text="Book Ret ↗"),
                            },
                        )

    # ---------------------------------------------------------
    # TAB 2: PRICE HISTORY
    # ---------------------------------------------------------
    with tab_history:
        history = load_history()
        if history.empty:
            st.info("Run at least one search to start logging price history.")
        else:
            history["Route"] = history["From"] + " → " + history["To"]
            routes_avail = sorted(history["Route"].unique())
            chosen_route = st.selectbox("Route", routes_avail)
            sub = history[history["Route"] == chosen_route]
            dates_avail = sorted(sub["Date"].unique())
            chosen_date = st.selectbox("Flight Date", dates_avail)

            flight_hist = sub[sub["Date"] == chosen_date].sort_values("checked_at")
            st.subheader(f"{chosen_route} on {chosen_date}")
            st.line_chart(flight_hist.set_index("checked_at")["Ticket (€)"])
            st.dataframe(flight_hist, use_container_width=True, hide_index=True)

    # ---------------------------------------------------------
    # TAB 3: TELEGRAM DAILY ALERTS
    # ---------------------------------------------------------
    with tab_alerts:
        st.subheader("1. Connect Your Telegram Bot")
        st.markdown(
            "1. Open **@BotFather** in Telegram → send `/newbot` → copy your **Bot Token**.\n"
            "2. Open your new bot and press **Start** (`/start`).\n"
            "3. Paste your token + Telegram `@handle` below and click **Auto-Detect Chat ID**."
        )

        tg = cfg.get("telegram", {})
        c1, c2, c3 = st.columns([2, 1, 1])
        with c1:
            bot_token = st.text_input("Bot Token", value=tg.get("bot_token", ""), type="password")
        with c2:
            tg_handle = st.text_input("Your Telegram @handle", value=tg.get("username", ""), placeholder="@yourusername")
        with c3:
            chat_id = st.text_input("Chat ID (auto-filled)", value=tg.get("chat_id", ""))

        b1, b2, b3 = st.columns(3)
        with b1:
            if st.button("🔍 Auto-Detect Chat ID", use_container_width=True):
                cid, uname, err = detect_telegram_chat_id(bot_token, tg_handle)
                if err:
                    st.error(err)
                else:
                    cfg["telegram"] = {
                        "bot_token": bot_token.strip(),
                        "username": f"@{uname}" if uname else tg_handle.strip(),
                        "chat_id": cid,
                    }
                    save_config(cfg)
                    st.success(f"Detected Chat ID: {cid} — saved!")
                    st.rerun()
        with b2:
            if st.button("💾 Save Telegram Settings", use_container_width=True):
                cfg["telegram"] = {
                    "bot_token": bot_token.strip(),
                    "username": tg_handle.strip(),
                    "chat_id": chat_id.strip(),
                }
                save_config(cfg)
                st.success("Telegram settings saved.")
        with b3:
            if st.button("📨 Send Test Notification", use_container_width=True):
                ok, msg = send_telegram_message(
                    bot_token,
                    chat_id,
                    "✈️ <b>Ryanair Radar connected!</b>\nDaily price drop alerts are ready.",
                )
                if ok:
                    st.success("Check Telegram — test message sent!")
                else:
                    st.error(f"Failed: {msg}")

        st.divider()
        st.subheader("2. Saved Flight Watchers (Checked Daily)")

        watchers = cfg.get("watchers", [])
        for idx, w in enumerate(watchers):
            with st.expander(
                f"📌 {w['name']}  |  {','.join(w['origins'])} → {','.join(w['destinations'])}  |  {w['start_date']} to {w['end_date']}  |  Target ≤ €{w['target_price']}"
            ):
                st.write(
                    f"**Alert Mode:** {'Drops or Target Price Only' if w.get('drops_or_target_only') else 'Always send daily summary + highlight drops'}"
                )
                if st.button("🗑️ Delete Watcher", key=f"del_{idx}"):
                    watchers.pop(idx)
                    cfg["watchers"] = watchers
                    save_config(cfg)
                    st.rerun()

        with st.form("add_watcher_form"):
            st.markdown("**Add a New Watcher**")
            w_name = st.text_input("Label", placeholder="e.g. Sister Easter Return")
            wc1, wc2 = st.columns(2)
            with wc1:
                w_orig = st.multiselect("Origins", sorted(airports.keys()), default=["FKB", "HHN"])
                w_start = st.date_input("Start Date", value=date(2027, 3, 20), key="w_start")
            with wc2:
                w_dest = st.multiselect("Destinations", sorted(airports.keys()), default=["AGA"])
                w_end = st.date_input("End Date", value=date(2027, 3, 25), key="w_end")

            wc3, wc4 = st.columns(2)
            with wc3:
                w_target = st.number_input("Target Ticket Price (€)", min_value=10.0, max_value=500.0, value=95.0, step=5.0)
            with wc4:
                w_drops_only = st.checkbox("Only notify if price drops or hits target", value=False)

            if st.form_submit_button("➕ Save Watcher"):
                if not w_name.strip() or not w_orig or not w_dest:
                    st.warning("Fill in a label, origins, and destinations.")
                else:
                    watchers.append(
                        {
                            "name": w_name.strip(),
                            "origins": w_orig,
                            "destinations": w_dest,
                            "start_date": w_start.isoformat(),
                            "end_date": w_end.isoformat(),
                            "target_price": float(w_target),
                            "drops_or_target_only": w_drops_only,
                        }
                    )
                    cfg["watchers"] = watchers
                    save_config(cfg)
                    st.success("Watcher added!")
                    st.rerun()

        st.divider()
        if st.button("🔔 Run Daily Alert Check & Send to Telegram Now", type="primary"):
            with st.spinner("Scanning all saved watchers and sending Telegram digest..."):
                ok, report = run_alerts()
            if ok:
                st.success(report)
            else:
                st.error(report)


if __name__ == "__main__":
    main()