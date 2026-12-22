import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent
HISTORY_FILE = BASE_DIR / "price_history.csv"
WATCHERS_FILE = BASE_DIR / "watchers.json"
TELEGRAM_FILE = BASE_DIR / "telegram_local.json"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.ryanair.com/",
}

# Used only if Ryanair's live airport endpoint is temporarily unreachable
FALLBACK_AIRPORTS = {
    "STN": "London Stansted — United Kingdom (STN)",
    "MAN": "Manchester — United Kingdom (MAN)",
    "EDI": "Edinburgh — United Kingdom (EDI)",
    "DUB": "Dublin — Ireland (DUB)",
    "BVA": "Paris Beauvais — France (BVA)",
    "MRS": "Marseille — France (MRS)",
    "CRL": "Brussels Charleroi — Belgium (CRL)",
    "EIN": "Eindhoven — Netherlands (EIN)",
    "BER": "Berlin Brandenburg — Germany (BER)",
    "CGN": "Cologne Bonn — Germany (CGN)",
    "HHN": "Frankfurt Hahn — Germany (HHN)",
    "FKB": "Karlsruhe / Baden-Baden — Germany (FKB)",
    "NRN": "Düsseldorf Weeze — Germany (NRN)",
    "FMM": "Memmingen — Germany (FMM)",
    "MAD": "Madrid — Spain (MAD)",
    "BCN": "Barcelona — Spain (BCN)",
    "AGP": "Málaga — Spain (AGP)",
    "SVQ": "Seville — Spain (SVQ)",
    "ALC": "Alicante — Spain (ALC)",
    "PMI": "Palma de Mallorca — Spain (PMI)",
    "LIS": "Lisbon — Portugal (LIS)",
    "OPO": "Porto — Portugal (OPO)",
    "FAO": "Faro — Portugal (FAO)",
    "BGY": "Milan Bergamo — Italy (BGY)",
    "FCO": "Rome Fiumicino — Italy (FCO)",
    "CIA": "Rome Ciampino — Italy (CIA)",
    "NAP": "Naples — Italy (NAP)",
    "VIE": "Vienna — Austria (VIE)",
    "PRG": "Prague — Czechia (PRG)",
    "BUD": "Budapest — Hungary (BUD)",
    "KRK": "Krakow — Poland (KRK)",
    "WMI": "Warsaw Modlin — Poland (WMI)",
    "ATH": "Athens — Greece (ATH)",
    "AGA": "Agadir — Morocco (AGA)",
    "RAK": "Marrakech — Morocco (RAK)",
    "FEZ": "Fes — Morocco (FEZ)",
    "TNG": "Tangier — Morocco (TNG)",
    "RBA": "Rabat — Morocco (RBA)",
}


def get_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)
    try:
        session.get("https://www.ryanair.com/", timeout=10)
    except requests.RequestException:
        pass
    return session


def fetch_all_airports() -> dict[str, str]:
    """Fetch all active Ryanair airports globally, falling back to major hubs if blocked."""
    session = get_session()
    endpoints = [
        "https://www.ryanair.com/api/views/locate/5/airports/en/active",
        "https://www.ryanair.com/api/views/locate/3/airports/en/active",
    ]
    for url in endpoints:
        try:
            resp = session.get(url, timeout=12)
            if resp.status_code != 200 or not resp.text.strip():
                continue
            data = resp.json()
            if isinstance(data, list) and len(data) > 0:
                airports = {}
                for item in data:
                    code = item.get("code")
                    if not code:
                        continue
                    name = item.get("name", code)
                    country_obj = item.get("country")
                    if isinstance(country_obj, dict):
                        country = country_obj.get("name", "")
                    else:
                        country = item.get("countryName", "")
                    airports[code] = f"{name} — {country} ({code})" if country else f"{name} ({code})"
                if airports:
                    return airports
        except Exception:
            continue
    return FALLBACK_AIRPORTS.copy()


def build_booking_url(origin: str, destination: str, date_str: str) -> str:
    params = {
        "adults": 1,
        "teens": 0,
        "children": 0,
        "infants": 0,
        "dateOut": date_str,
        "dateIn": "",
        "isConnectedFlight": "false",
        "isReturn": "false",
        "discount": 0,
        "promoCode": "",
        "originIata": origin,
        "destinationIata": destination,
        "tpAdults": 1,
        "tpTeens": 0,
        "tpChildren": 0,
        "tpInfants": 0,
        "tpStartDate": date_str,
        "tpEndDate": "",
        "tpDiscount": 0,
        "tpPromoCode": "",
        "tpOriginIata": origin,
        "tpDestinationIata": destination,
    }
    return f"https://www.ryanair.com/gb/en/trip/flights/select?{urlencode(params)}"


def months_in_range(start_date: date, end_date: date) -> list[str]:
    months = []
    y, m = start_date.year, start_date.month
    while (y, m) <= (end_date.year, end_date.month):
        months.append(f"{y:04d}-{m:02d}-01")
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1
    return months


def _fetch_single_day_fallback(
    session: requests.Session, origin: str, destination: str, day_str: str
) -> list[dict]:
    url = "https://services-api.ryanair.com/farfnd/3/oneWayFares"
    params = {
        "departureAirportIataCode": origin,
        "arrivalAirportIataCode": destination,
        "outboundDepartureDateFrom": day_str,
        "outboundDepartureDateTo": day_str,
        "language": "en",
        "market": "en-gb",
        "currency": "EUR",
    }
    rows = []
    try:
        resp = session.get(url, params=params, timeout=10)
        if resp.status_code != 200 or not resp.text.strip():
            return rows
        data = resp.json()
        for fare in data.get("fares", []):
            outbound = fare.get("outbound")
            if not outbound or not outbound.get("price"):
                continue
            dep_dt = datetime.fromisoformat(outbound["departureDate"].replace("Z", ""))
            arr_dt = datetime.fromisoformat(outbound["arrivalDate"].replace("Z", ""))
            d_str = dep_dt.strftime("%Y-%m-%d")
            rows.append(
                {
                    "From": origin,
                    "To": destination,
                    "Date": d_str,
                    "Day": dep_dt.strftime("%A"),
                    "Departure": dep_dt.strftime("%H:%M"),
                    "Arrival": arr_dt.strftime("%H:%M"),
                    "Ticket (€)": round(float(outbound["price"]["value"]), 2),
                    "Book": build_booking_url(origin, destination, d_str),
                }
            )
    except Exception:
        pass
    return rows


def fetch_route_fares(
    session: requests.Session,
    origin: str,
    destination: str,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Fast monthly fare scanner with automatic fallback to daily endpoint."""
    rows = []
    months = months_in_range(start_date, end_date)
    fallback_needed = False

    for month_start in months:
        url = (
            f"https://services-api.ryanair.com/farfnd/3/oneWayFares/"
            f"{origin}/{destination}/cheapestPerDay"
        )
        params = {
            "outboundMonthOfDate": month_start,
            "currency": "EUR",
            "market": "en-gb",
        }
        try:
            resp = session.get(url, params=params, timeout=12)
            if resp.status_code != 200 or not resp.text.strip():
                fallback_needed = True
                continue
            data = resp.json()
            fares = data.get("outbound", {}).get("fares", [])
            for fare in fares:
                if fare.get("unavailable") or fare.get("soldOut") or not fare.get("price"):
                    continue
                day_str = fare.get("day")
                if not day_str:
                    continue
                f_date = date.fromisoformat(day_str)
                if not (start_date <= f_date <= end_date):
                    continue

                dep_raw = fare.get("departureDate")
                arr_raw = fare.get("arrivalDate")
                dep_time = (
                    datetime.fromisoformat(dep_raw.replace("Z", "")).strftime("%H:%M")
                    if dep_raw
                    else "--:--"
                )
                arr_time = (
                    datetime.fromisoformat(arr_raw.replace("Z", "")).strftime("%H:%M")
                    if arr_raw
                    else "--:--"
                )
                rows.append(
                    {
                        "From": origin,
                        "To": destination,
                        "Date": day_str,
                        "Day": f_date.strftime("%A"),
                        "Departure": dep_time,
                        "Arrival": arr_time,
                        "Ticket (€)": round(float(fare["price"]["value"]), 2),
                        "Book": build_booking_url(origin, destination, day_str),
                    }
                )
        except Exception:
            fallback_needed = True

    if not rows and fallback_needed:
        curr = start_date
        while curr <= end_date:
            rows.extend(_fetch_single_day_fallback(session, origin, destination, curr.isoformat()))
            curr += timedelta(days=1)

    return pd.DataFrame(rows)


def load_history() -> pd.DataFrame:
    if HISTORY_FILE.exists():
        try:
            return pd.read_csv(HISTORY_FILE)
        except Exception:
            pass
    return pd.DataFrame(
        columns=["checked_at", "From", "To", "Date", "Departure", "Ticket (€)"]
    )


def record_and_diff_history(df: pd.DataFrame, save: bool = True) -> pd.DataFrame:
    """Attach Δ vs Prev (€) based on the most recent saved price, then log new snapshot."""
    if df.empty:
        return df

    history = load_history()
    prev_map: dict[tuple[str, str, str], float] = {}

    if not history.empty:
        history_sorted = history.sort_values("checked_at")
        for _, row in history_sorted.iterrows():
            key = (str(row["From"]), str(row["To"]), str(row["Date"]))
            prev_map[key] = float(row["Ticket (€)"])

    deltas = []
    for _, row in df.iterrows():
        key = (str(row["From"]), str(row["To"]), str(row["Date"]))
        if key in prev_map:
            deltas.append(round(float(row["Ticket (€)"]) - prev_map[key], 2))
        else:
            deltas.append(None)

    df = df.copy()
    df["Δ vs Prev (€)"] = deltas

    if save:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        snap = df[["From", "To", "Date", "Departure", "Ticket (€)"]].copy()
        snap.insert(0, "checked_at", now_str)
        updated = pd.concat([history, snap], ignore_index=True)
        updated.to_csv(HISTORY_FILE, index=False)

    return df


def scan_routes(
    origins: list[str],
    destinations: list[str],
    start_date: date,
    end_date: date,
    selected_days: list[str] | None = None,
    transfer_costs: dict[str, float] | None = None,
    save_history: bool = True,
    progress_callback=None,
) -> pd.DataFrame:
    transfer_costs = transfer_costs or {}
    routes = [(o, d) for o in origins for d in destinations if o != d]
    if not routes:
        return pd.DataFrame()

    session = get_session()
    frames = []

    for idx, (orig, dest) in enumerate(routes, start=1):
        if progress_callback:
            progress_callback(idx / len(routes), f"Scanning {orig} → {dest}...")
        df_route = fetch_route_fares(session, orig, dest, start_date, end_date)
        if not df_route.empty:
            frames.append(df_route)

    if not frames:
        return pd.DataFrame()

    df = pd.concat(frames, ignore_index=True)
    if selected_days:
        df = df[df["Day"].isin(selected_days)]

    if df.empty:
        return df

    df["Transfer (€)"] = df.apply(
        lambda r: round(
            float(transfer_costs.get(r["From"], 0.0))
            + float(transfer_costs.get(r["To"], 0.0)),
            2,
        ),
        axis=1,
    )
    df["True Total (€)"] = (df["Ticket (€)"] + df["Transfer (€)"]).round(2)
    df = record_and_diff_history(df, save=save_history)
    df = df.sort_values(["True Total (€)", "Date"]).reset_index(drop=True)

    ordered_cols = [
        "From",
        "To",
        "Date",
        "Day",
        "Departure",
        "Arrival",
        "Ticket (€)",
        "Transfer (€)",
        "True Total (€)",
        "Δ vs Prev (€)",
        "Book",
    ]
    return df[ordered_cols]


def combine_round_trips(
    df_out: pd.DataFrame, df_ret: pd.DataFrame, min_stay: int, max_stay: int
) -> pd.DataFrame:
    if df_out.empty or df_ret.empty:
        return pd.DataFrame()

    combos = []
    for _, o in df_out.iterrows():
        o_date = date.fromisoformat(o["Date"])
        for _, r in df_ret.iterrows():
            r_date = date.fromisoformat(r["Date"])
            stay = (r_date - o_date).days
            if min_stay <= stay <= max_stay:
                tickets = round(float(o["Ticket (€)"]) + float(r["Ticket (€)"]), 2)
                transfers = round(float(o["Transfer (€)"]) + float(r["Transfer (€)"]), 2)
                combos.append(
                    {
                        "Outbound": f"{o['From']}→{o['To']} ({o['Date']} {o['Departure']})",
                        "Return": f"{r['From']}→{r['To']} ({r['Date']} {r['Departure']})",
                        "Days": stay,
                        "Tickets (€)": tickets,
                        "Transfers (€)": transfers,
                        "True Total (€)": round(tickets + transfers, 2),
                        "Book Out": o["Book"],
                        "Book Ret": r["Book"],
                    }
                )

    if not combos:
        return pd.DataFrame()

    return (
        pd.DataFrame(combos)
        .sort_values(["True Total (€)", "Days"])
        .reset_index(drop=True)
    )


# ---------------------------------------------------------
# CONFIG STORAGE (SAFE WATCHERS vs. PRIVATE TELEGRAM CREDS)
# ---------------------------------------------------------
def load_watchers_config() -> dict:
    """Public-safe config: holds only flight watchers & transfer costs (NO tokens)."""
    base = {"transfer_costs": {}, "watchers": []}
    if WATCHERS_FILE.exists():
        try:
            with open(WATCHERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            base.update(data)
        except Exception:
            pass
    return base


def save_watchers_config(cfg: dict) -> None:
    payload = {
        "transfer_costs": cfg.get("transfer_costs", {}),
        "watchers": cfg.get("watchers", []),
    }
    with open(WATCHERS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def load_telegram_config() -> dict:
    """Private local-only Telegram credentials (gitignored)."""
    base = {"bot_token": "", "username": "", "chat_id": ""}
    if TELEGRAM_FILE.exists():
        try:
            with open(TELEGRAM_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            base.update(data)
        except Exception:
            pass
    return base


def save_telegram_config(tg: dict) -> None:
    payload = {
        "bot_token": tg.get("bot_token", "").strip(),
        "username": tg.get("username", "").strip(),
        "chat_id": tg.get("chat_id", "").strip(),
    }
    with open(TELEGRAM_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def detect_telegram_chat_id(bot_token: str, handle: str = "") -> tuple[str | None, str, str]:
    """Reads recent bot updates after you send /start to find your numeric chat_id."""
    if not bot_token.strip():
        return None, "", "Paste your Bot Token from @BotFather first."

    clean_handle = handle.strip().lstrip("@").lower()
    url = f"https://api.telegram.org/bot{bot_token.strip()}/getUpdates"
    try:
        resp = requests.get(url, timeout=10)
        payload = resp.json()
        if not payload.get("ok"):
            return None, "", payload.get("description", "Invalid Bot Token.")

        updates = payload.get("result", [])
        if not updates:
            return (
                None,
                "",
                "No messages found yet. Open your bot in Telegram, press /start, then click Detect again.",
            )

        fallback_chat = None
        for upd in reversed(updates):
            msg = upd.get("message") or upd.get("channel_post") or {}
            chat = msg.get("chat")
            if not chat:
                continue
            chat_id = str(chat["id"])
            username = (chat.get("username") or "").lower()
            if fallback_chat is None:
                fallback_chat = (chat_id, chat.get("username") or "")
            if clean_handle and username == clean_handle:
                return chat_id, chat.get("username") or "", ""

        if fallback_chat:
            return fallback_chat[0], fallback_chat[1], ""
        return None, "", "Could not find a chat ID. Send a fresh message to your bot."
    except Exception as exc:
        return None, "", f"Network error: {exc}"


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> tuple[bool, str]:
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
    cid = (chat_id or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not cid:
        return False, "Missing Bot Token or Chat ID."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": cid,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=12)
        data = resp.json()
        if data.get("ok"):
            return True, "Sent!"
        return False, data.get("description", "Telegram API rejected the message.")
    except Exception as exc:
        return False, str(exc)