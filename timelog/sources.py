"""Daily inputs from Google: Chat messages you sent and Meet meetings on your calendar.

Same logic as meet-report/chat_messages_report.py and meet_monthly_report.py, but
for a single day and returned as data instead of written to files.

Live mode needs the optional Google libraries (`pip install -e '.[google]'`) and a
`credentials.json` OAuth client in `day.google_dir`. Sign-in tokens are cached there
as token.json (Calendar) and chat_token.json (Chat), so the files the old scripts
created are reused. When live mode is not possible, the monthly CSV reports those
scripts wrote (meet_report_YYYY-MM.csv, chat_<name>_YYYY-MM.csv) are read instead.
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from .models import ChatMessage, Meeting

CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
CHAT_SCOPES = [
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/chat.messages.readonly",
]
MAX_MESSAGE_CHARS = 400


class SourceError(Exception):
    """A day input (chat / meetings) could not be read."""


# ---------------------------------------------------------------- helpers
def _local_tz():
    return datetime.now().astimezone().tzinfo


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=_local_tz())
    return start, start + timedelta(days=1)


def _service(google_dir: Path, api: str, version: str, scopes: list[str], token_name: str):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError:
        raise SourceError("Google libraries not installed — run: pip install -e '.[google]'") from None
    token, secrets = google_dir / token_name, google_dir / "credentials.json"
    creds = Credentials.from_authorized_user_file(str(token), scopes) if token.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not secrets.exists():
                raise SourceError(f"No credentials.json in {google_dir} — set day.google_dir")
            creds = InstalledAppFlow.from_client_secrets_file(str(secrets), scopes) \
                .run_local_server(port=0)
        token.write_text(creds.to_json(), encoding="utf-8")
    return build(api, version, credentials=creds, cache_discovery=False)


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_MESSAGE_CHARS else text[:MAX_MESSAGE_CHARS] + " …"


# ---------------------------------------------------------------- meetings
def _meet_link(ev: dict) -> str | None:
    if ev.get("hangoutLink"):
        return ev["hangoutLink"]
    for ep in ev.get("conferenceData", {}).get("entryPoints", []):
        if ep.get("entryPointType") == "video" and "meet.google.com" in ep.get("uri", ""):
            return ep["uri"]
    return None


def _my_response(ev: dict) -> str:
    for a in ev.get("attendees", []):
        if a.get("self"):
            return a.get("responseStatus", "needsAction")
    return "organizer"


def keep_meeting(status: str, include_unaccepted: bool) -> bool:
    if status == "declined":
        return False
    return include_unaccepted or status in ("accepted", "organizer")


def meetings_live(day: date, google_dir: Path, include_unaccepted: bool) -> list[Meeting]:
    svc = _service(google_dir, "calendar", "v3", CALENDAR_SCOPES, "token.json")
    from googleapiclient.errors import HttpError
    start, end = day_bounds(day)
    now, tz = datetime.now(timezone.utc), _local_tz()
    out, page = [], None
    try:
        while True:
            resp = svc.events().list(calendarId="primary", timeMin=start.isoformat(),
                                     timeMax=end.isoformat(), singleEvents=True,
                                     orderBy="startTime", maxResults=250, pageToken=page).execute()
            for ev in resp.get("items", []):
                if not _meet_link(ev) or ev.get("status") == "cancelled":
                    continue
                if "dateTime" not in ev.get("start", {}):        # all-day event
                    continue
                s = datetime.fromisoformat(ev["start"]["dateTime"].replace("Z", "+00:00"))
                e = datetime.fromisoformat(ev["end"]["dateTime"].replace("Z", "+00:00"))
                status = _my_response(ev)
                if s > now or not keep_meeting(status, include_unaccepted):
                    continue
                out.append(Meeting(start=f"{s.astimezone(tz):%H:%M}", end=f"{e.astimezone(tz):%H:%M}",
                                   minutes=int((e - s).total_seconds() // 60),
                                   title=ev.get("summary", "(no title)"), status=status))
            page = resp.get("nextPageToken")
            if not page:
                return out
    except HttpError as e:
        raise SourceError(f"Google Calendar: {e}") from None


def meetings_csv(day: date, google_dir: Path, include_unaccepted: bool) -> list[Meeting]:
    path = google_dir / f"meet_report_{day:%Y-%m}.csv"
    if not path.exists():
        raise SourceError(f"{path} not found")
    out = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("date") != day.isoformat():
                continue
            status = r.get("my_status", "")
            if not keep_meeting(status, include_unaccepted):
                continue
            out.append(Meeting(start=r["start"], end=r["end"], minutes=int(r["duration_min"]),
                               title=r.get("title") or "(no title)", status=status))
    return out


# ---------------------------------------------------------------- chat
def _parse_chat_time(s: str) -> datetime:
    """Chat timestamps look like 2026-10-05T10:12:33.123456789Z."""
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s).replace("Z", "+00:00"))


def _chat_label(space: dict) -> str:
    if space.get("displayName"):
        return space["displayName"]
    if space.get("spaceType") == "DIRECT_MESSAGE" or space.get("singleUserBotDm"):
        return "Direct message"
    return "Group chat"


def _chat_text(msg: dict) -> str:
    text = (msg.get("text") or "").strip()
    if msg.get("attachment") or msg.get("attachedGifs"):
        text = (text + " [attachment]").strip()
    return text or "[no text - card/attachment]"


def chat_live(day: date, email: str, google_dir: Path) -> list[ChatMessage]:
    svc = _service(google_dir, "chat", "v1", CHAT_SCOPES, "chat_token.json")
    from googleapiclient.errors import HttpError
    start, end = (t.astimezone(timezone.utc) for t in day_bounds(day))
    flt = (f'createTime > "{start:%Y-%m-%dT%H:%M:%SZ}" AND '
           f'createTime < "{end:%Y-%m-%dT%H:%M:%SZ}"')
    tz, rows = _local_tz(), []
    try:
        spaces, token = [], None
        while True:
            resp = svc.spaces().list(pageSize=1000, pageToken=token).execute()
            spaces += resp.get("spaces", [])
            token = resp.get("nextPageToken")
            if not token:
                break
        member_id = None                    # "users/123…": the same in every space
        for sp in spaces:
            last = sp.get("lastActiveTime")
            if last and _parse_chat_time(last) < start:
                continue                        # no message in this space since the day began
            if member_id is None:
                try:
                    me = svc.spaces().members().get(name=f"{sp['name']}/members/{email}").execute()
                except HttpError as e:
                    if e.resp.status in (403, 404):
                        continue
                    raise
                member_id = me.get("member", {}).get("name")
            token = None
            while True:
                resp = svc.spaces().messages().list(parent=sp["name"], filter=flt, pageSize=1000,
                                                    pageToken=token).execute()
                for msg in resp.get("messages", []):
                    if msg.get("sender", {}).get("name") != member_id:
                        continue
                    t = _parse_chat_time(msg["createTime"]).astimezone(tz)
                    rows.append(ChatMessage(time=f"{t:%H:%M}", chat=_chat_label(sp),
                                            text=_clip(_chat_text(msg))))
                token = resp.get("nextPageToken")
                if not token:
                    break
    except HttpError as e:
        raise SourceError(f"Google Chat: {e}") from None
    return sorted(rows, key=lambda m: m.time)


def chat_csv(day: date, email: str, google_dir: Path) -> list[ChatMessage]:
    safe = re.sub(r"[^a-z0-9]+", "_", email.lower().split("@")[0])
    path = google_dir / f"chat_{safe}_{day:%Y-%m}.csv"
    if not path.exists():
        raise SourceError(f"{path} not found")
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [ChatMessage(time=r["time"], chat=r["chat"], text=_clip(r["message"]))
                for r in csv.DictReader(f) if r.get("date") == day.isoformat()]


# ---------------------------------------------------------------- doctor
def check_calendar(google_dir: Path) -> str:
    """Sign in if needed (opens a browser once) and read one event. Raises SourceError."""
    def run():
        svc = _service(google_dir, "calendar", "v3", CALENDAR_SCOPES, "token.json")
        svc.events().list(calendarId="primary", maxResults=1).execute()
        return "signed in, calendar readable"
    return _as_source_error(run)


def check_chat(google_dir: Path) -> str:
    def run():
        svc = _service(google_dir, "chat", "v1", CHAT_SCOPES, "chat_token.json")
        n = len(svc.spaces().list(pageSize=100).execute().get("spaces", []))
        return f"signed in, {n}{'+' if n == 100 else ''} chats visible"
    return _as_source_error(run)


def _as_source_error(fn):
    try:
        return fn()
    except SourceError:
        raise
    except Exception as e:
        if isinstance(e, OSError) or type(e).__module__.startswith(("google", "httplib2", "oauthlib")):
            raise SourceError(f"{type(e).__name__}: {str(e)[:300]}") from None
        raise


# ---------------------------------------------------------------- dispatch
MODES = ("auto", "live", "csv")


def _fetch(live, from_csv, mode: str, what: str, warnings: list[str]):
    if mode == "csv":
        return from_csv()
    try:
        return _as_source_error(live)   # expired sign-in, network, quota ... → SourceError
    except SourceError as e:
        if mode == "live":
            raise
        try:
            rows = from_csv()
        except SourceError as e2:
            raise SourceError(f"{what}: live failed ({e}); CSV fallback failed ({e2})") from None
        warnings.append(f"{what}: live fetch failed ({e}) — used the saved CSV report")
        return rows


def fetch_meetings(day: date, google_dir: Path, include_unaccepted: bool, mode: str,
                   warnings: list[str]) -> list[Meeting]:
    return _fetch(lambda: meetings_live(day, google_dir, include_unaccepted),
                  lambda: meetings_csv(day, google_dir, include_unaccepted),
                  mode, "Meetings", warnings)


def fetch_chat(day: date, email: str, google_dir: Path, mode: str,
               warnings: list[str]) -> list[ChatMessage]:
    return _fetch(lambda: chat_live(day, email, google_dir),
                  lambda: chat_csv(day, email, google_dir),
                  mode, "Chat", warnings)
