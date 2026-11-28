#!/usr/bin/env python3
"""
List all Google Meet meetings from your Google Calendar for a given month.

Usage:
    python meet_monthly_report.py 2026-10            # October 2026
    python meet_monthly_report.py 2026-10 --all      # include meetings you didn't accept

Output: meet_report_YYYY-MM.csv + a summary printed to the console.

One-time setup:
    1. pip install google-api-python-client google-auth-oauthlib
    2. Go to https://console.cloud.google.com -> create a project
    3. Enable "Google Calendar API"
    4. APIs & Services -> OAuth consent screen -> configure (External/Internal, add yourself as test user)
    5. Credentials -> Create credentials -> OAuth client ID -> "Desktop app"
    6. Download the JSON and save it next to this script as credentials.json
    First run opens a browser to sign in; the token is cached in token.json.

Note: Calendar only knows what you were invited to and how you RSVP'd, not whether
you actually joined the call. "Accepted + Meet link + already happened" is used as
the best available proxy for "attended".
"""

import argparse
import calendar
import csv
import os
from datetime import datetime, timezone

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]


def get_service():
    creds = None
    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as f:
            f.write(creds.to_json())
    return build("calendar", "v3", credentials=creds)


def meet_link(event):
    """Return the Google Meet URL of an event, or None."""
    if event.get("hangoutLink"):
        return event["hangoutLink"]
    for ep in event.get("conferenceData", {}).get("entryPoints", []):
        if ep.get("entryPointType") == "video" and "meet.google.com" in ep.get("uri", ""):
            return ep["uri"]
    return None


def my_response(event):
    """Your RSVP status: accepted / tentative / declined / needsAction / organizer."""
    for a in event.get("attendees", []):
        if a.get("self"):
            return a.get("responseStatus", "needsAction")
    # No attendee list -> event on your own calendar that you created
    return "organizer"


def parse_dt(d):
    s = d.get("dateTime") or d.get("date")
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("month", help="Month as YYYY-MM, e.g. 2026-10")
    ap.add_argument("--all", action="store_true", help="Include declined/unanswered invites")
    ap.add_argument("--calendar", default="primary", help="Calendar ID (default: primary)")
    args = ap.parse_args()

    year, mon = map(int, args.month.split("-"))
    last_day = calendar.monthrange(year, mon)[1]
    local_tz = datetime.now().astimezone().tzinfo
    time_min = datetime(year, mon, 1, tzinfo=local_tz)
    time_max = datetime(year, mon, last_day, 23, 59, 59, tzinfo=local_tz)
    now = datetime.now(timezone.utc)

    service = get_service()
    rows, page_token = [], None
    while True:
        resp = service.events().list(
            calendarId=args.calendar,
            timeMin=time_min.isoformat(),
            timeMax=time_max.isoformat(),
            singleEvents=True,          # expands recurring meetings into individual occurrences
            orderBy="startTime",
            maxResults=2500,
            pageToken=page_token,
        ).execute()

        for ev in resp.get("items", []):
            link = meet_link(ev)
            if not link or ev.get("status") == "cancelled":
                continue
            start, end = parse_dt(ev["start"]), parse_dt(ev["end"])
            if end.tzinfo is None:      # all-day event
                continue
            if start > now:             # hasn't happened yet
                continue
            status = my_response(ev)
            if not args.all and status not in ("accepted", "organizer"):
                continue
            minutes = int((end - start).total_seconds() // 60)
            rows.append({
                "date": start.astimezone(local_tz).strftime("%Y-%m-%d"),
                "start": start.astimezone(local_tz).strftime("%H:%M"),
                "end": end.astimezone(local_tz).strftime("%H:%M"),
                "duration_min": minutes,
                "title": ev.get("summary", "(no title)"),
                "organizer": ev.get("organizer", {}).get("email", ""),
                "my_status": status,
                "attendee_count": len(ev.get("attendees", [])),
                "meet_link": link,
            })

        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    out = f"meet_report_{args.month}.csv"
    fields = ["date", "start", "end", "duration_min", "title", "organizer",
              "my_status", "attendee_count", "meet_link"]
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    total = sum(r["duration_min"] for r in rows)
    print(f"\nGoogle Meet meetings in {args.month}: {len(rows)}")
    print(f"Total scheduled time: {total // 60}h {total % 60}m\n")
    for r in rows:
        print(f"{r['date']} {r['start']}-{r['end']}  {r['title'][:60]}")
    print(f"\nSaved to {out}")


if __name__ == "__main__":
    main()
