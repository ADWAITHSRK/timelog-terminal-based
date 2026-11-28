#!/usr/bin/env python3
"""
Pull every Google Chat message a person sent in a given month, grouped day by day.

Usage:
    python chat_messages_report.py 2026-10 rahul@company.com
    (use your own email address to get your own messages)

Output:
    chat_<name>_<YYYY-MM>.csv   - one row per message (open in Excel / Sheets)
    chat_<name>_<YYYY-MM>.txt   - readable day-by-day report
    + a per-day message count printed in the terminal

What it can see:
    Only chats YOU are part of (DMs, group chats, spaces). It looks in every
    chat where both you and that person are currently members.
    Needs a company / school Google Workspace account (Google Chat API does not
    work with personal @gmail.com accounts).

Setup: see the steps Claude gave you. Uses the same credentials.json as the Meet
script; it keeps its own sign-in token in chat_token.json.
"""

import argparse
import calendar
import csv
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = [
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/chat.messages.readonly",
]
TOKEN_FILE = "chat_token.json"


def get_service():
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())
    return build("chat", "v1", credentials=creds)


def parse_time(s):
    """Chat timestamps look like 2026-10-05T10:12:33.123456789Z."""
    s = re.sub(r"(\.\d{6})\d+", r"\1", s).replace("Z", "+00:00")
    return datetime.fromisoformat(s)


def list_spaces(service):
    spaces, token = [], None
    while True:
        resp = service.spaces().list(pageSize=1000, pageToken=token).execute()
        spaces.extend(resp.get("spaces", []))
        token = resp.get("nextPageToken")
        if not token:
            return spaces


def space_label(space):
    if space.get("displayName"):
        return space["displayName"]
    if space.get("spaceType") == "DIRECT_MESSAGE" or space.get("singleUserBotDm"):
        return "Direct message"
    return "Group chat"


def find_member_id(service, space_name, email):
    """Return 'users/123...' if this person is in the space, else None."""
    try:
        m = service.spaces().members().get(name=f"{space_name}/members/{email}").execute()
        return m.get("member", {}).get("name")
    except HttpError as e:
        if e.resp.status in (403, 404):
            return None
        raise


def list_messages(service, space_name, start_utc, end_utc):
    flt = (f'createTime > "{start_utc.strftime("%Y-%m-%dT%H:%M:%SZ")}" AND '
           f'createTime < "{end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")}"')
    token = None
    while True:
        resp = service.spaces().messages().list(
            parent=space_name, filter=flt, pageSize=1000, pageToken=token
        ).execute()
        yield from resp.get("messages", [])
        token = resp.get("nextPageToken")
        if not token:
            return


def message_text(msg):
    text = (msg.get("text") or "").strip()
    if msg.get("attachment") or msg.get("attachedGifs"):
        text = (text + " [attachment]").strip()
    return text or "[no text - card/attachment]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("month", help="Month as YYYY-MM, e.g. 2026-10")
    ap.add_argument("person", help="The person's email address")
    args = ap.parse_args()

    year, mon = map(int, args.month.split("-"))
    local_tz = datetime.now().astimezone().tzinfo
    start_local = datetime(year, mon, 1, tzinfo=local_tz)
    end_local = start_local + timedelta(days=calendar.monthrange(year, mon)[1])
    start_utc, end_utc = start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)

    service = get_service()
    email = args.person.strip().lower()

    print("Finding your chats...")
    try:
        spaces = list_spaces(service)
    except HttpError as e:
        body = str(e)
        if "SERVICE_DISABLED" in body or "has not been used" in body:
            raise SystemExit(
                "\nGoogle Chat API is not enabled for this Cloud project.\n"
                "1. Open https://console.cloud.google.com/apis/library/chat.googleapis.com\n"
                "   (same project as credentials.json) and click ENABLE.\n"
                "2. On the API's 'Configuration' tab fill in an app name, avatar URL and\n"
                "   description, then Save (Chat API needs this even for personal scripts).\n"
                "3. Wait 2-5 minutes and run this script again.")
        if e.resp.status == 404 and "Chat app not found" in body:
            raise SystemExit(
                "\nChat API is enabled but the Chat app is not configured.\n"
                "Open https://console.cloud.google.com/apis/api/chat.googleapis.com/hangouts-chat\n"
                "fill in app name, avatar URL and description, Save, then retry.")
        raise
    print(f"You are in {len(spaces)} chats. Checking which ones include {email}...")

    rows = []
    for sp in spaces:
        member_id = find_member_id(service, sp["name"], email)
        if not member_id:
            continue
        label = space_label(sp)
        for msg in list_messages(service, sp["name"], start_utc, end_utc):
            if msg.get("sender", {}).get("name") != member_id:
                continue
            t = parse_time(msg["createTime"]).astimezone(local_tz)
            rows.append({
                "date": t.strftime("%Y-%m-%d"),
                "time": t.strftime("%H:%M"),
                "chat": label,
                "message": message_text(msg),
            })

    rows.sort(key=lambda r: (r["date"], r["time"]))
    safe = re.sub(r"[^a-z0-9]+", "_", email.split("@")[0])

    # CSV
    csv_file = f"chat_{safe}_{args.month}.csv"
    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["date", "time", "chat", "message"])
        w.writeheader()
        w.writerows(rows)

    # Day-by-day text report
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(r)

    txt_file = f"chat_{safe}_{args.month}.txt"
    with open(txt_file, "w", encoding="utf-8") as f:
        f.write(f"Google Chat messages from {email} - {args.month}\n")
        f.write(f"Total: {len(rows)} messages on {len(by_day)} days\n\n")
        for day in sorted(by_day):
            d = datetime.strptime(day, "%Y-%m-%d")
            f.write(f"===== {day} ({d.strftime('%A')}) - {len(by_day[day])} messages =====\n")
            for r in by_day[day]:
                f.write(f"  {r['time']}  [{r['chat']}]  {r['message']}\n")
            f.write("\n")

    # Console summary: every day of the month, including zero days
    print(f"\nMessages from {email} in {args.month}: {len(rows)}\n")
    day = start_local
    while day < end_local:
        key = day.strftime("%Y-%m-%d")
        n = len(by_day.get(key, []))
        print(f"  {key} {day.strftime('%a')}  {n:4d}  {'#' * min(n, 50)}")
        day += timedelta(days=1)
    print(f"\nSaved: {csv_file}\n       {txt_file}")


if __name__ == "__main__":
    main()
