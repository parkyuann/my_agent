#!/usr/bin/env python3
"""Threads 하루 요약 서버.

- 정적 파일(index.html, app/index.html, summary.html 등)을 서빙해요.
- POST /api/summarize 로 해당 날짜의 게시물을 Solar Mini 4.5로 요약해요.
- 08:00부터 3시간 간격으로 Threads 새 글을 수집해 data/posts.json에 반영해요.
- UPSTAGE_API_KEY와 Threads 토큰은 서버에서만 읽고 응답에 내보내지 않아요.
"""

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone, time as dt_time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from api.ask import answer_question, build_summary_prompt, select_summary_posts

KST = ZoneInfo("Asia/Seoul")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
DATA_PATH = os.path.join(PROJECT_ROOT, "data", "posts.json")
STATE_PATH = os.path.join(PROJECT_ROOT, "data", "collect_state.json")
ENV_PATH = os.path.join(PROJECT_ROOT, ".env")
COLLECTION_HOURS = (8, 11, 14, 17, 20, 23)
MODEL_ID = "solar-mini-4-5"
UPSTAGE_URL = "https://api.upstage.ai/v1/chat/completions"


def load_env():
    values = {}
    if not os.path.exists(ENV_PATH):
        return values
    with open(ENV_PATH, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


ENV = load_env()


def kst_now():
    return datetime.now(KST)


def load_posts():
    with open(DATA_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def save_posts(data):
    temp_path = DATA_PATH + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temp_path, DATA_PATH)


def load_state():
    if not os.path.exists(STATE_PATH):
        return {}
    try:
        with open(STATE_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def save_state(state):
    temp_path = STATE_PATH + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temp_path, STATE_PATH)


def parse_threads_time(value):
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if re.search(r"[+-]\d{4}$", text):
        text = text[:-2] + ":" + text[-2:]
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(KST)


def relative_label(moment, now=None):
    now = now or kst_now()
    seconds = int((now - moment).total_seconds())
    if seconds < 60:
        return "방금"
    if seconds < 3600:
        return f"{seconds // 60}시간 전"
    if seconds < 86400:
        return f"{seconds // 3600}시간 전"
    return f"{seconds // 86400}일 전"


def call_solar(prompt):
    api_key = ENV.get("UPSTAGE_API_KEY", "")
    if not api_key:
        raise RuntimeError("UPSTAGE_API_KEY가 .env에 없어요.")
    payload = {
        "model": MODEL_ID,
        "messages": [
            {
                "role": "system",
                "content": "너는 Threads 게시물 요약을 돕는 한국어 요약가야. 원문에 없는 내용을 추측하지 말고, 확인되지 않은 부분은 '확인되지 않음'이라고 표시해.",
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }
    request = urllib.request.Request(
        UPSTAGE_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        body = json.loads(response.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"]


def summarize_date(date_text):
    try:
        datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:
        return False, {"ok": False, "error": "날짜는 YYYY-MM-DD 형식으로 보내줘."}, None

    data = load_posts()
    daily_posts = [post for post in data.get("posts", []) if post.get("posted_date") == date_text]
    posts = select_summary_posts(date_text, daily_posts)
    if daily_posts and not posts:
        return False, {"ok": False, "error": "첫 게시물이 입력 길이 제한을 넘어 요약할 수 없어요."}, None

    if not posts:
        return True, {
            "ok": True,
            "date": date_text,
            "count": 0,
            "summary": "이 날짜에는 수집된 게시물이 없어요. 수집 일정을 확인하거나 다른 날짜를 보내줘.",
            "model": MODEL_ID,
            "generated_at": kst_now().isoformat(timespec="seconds"),
            "posts": [],
        }, None

    try:
        summary = call_solar(build_summary_prompt(date_text, posts))
        if len(posts) < len(daily_posts):
            summary = f"전체 {len(daily_posts)}건 중 앞 {len(posts)}건만 요약했어요.\n\n{summary}"
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        return False, {
            "ok": False,
            "error": f"요약 API가 오류를 냈어요(HTTP {error.code}). 잠시 후 다시 시도해줘. 상세: {detail}",
        }, None
    except Exception as error:
        return False, {"ok": False, "error": f"요약 API를 호출하지 못했어요: {error}"}, None

    result = {
        "ok": True,
        "date": date_text,
        "count": len(posts),
        "summary": summary,
        "model": MODEL_ID,
        "generated_at": kst_now().isoformat(timespec="seconds"),
        "posts": [
            {
                "id": post.get("id"),
                "permalink": post.get("permalink"),
                "posted_label": post.get("posted_label"),
            }
            for post in posts
        ],
    }
    return True, result, result


def collect_once(since=None, until=None):
    state = load_state()
    now = kst_now()
    if since is None:
        last = state.get("last_collected_at")
        if last:
            try:
                since = datetime.fromisoformat(last).astimezone(KST)
            except ValueError:
                since = now - timedelta(hours=3)
        else:
            since = now - timedelta(hours=3)
    else:
        since = since.astimezone(KST)
    if until is None:
        until = now
    else:
        until = until.astimezone(KST)
    since = max(since, now - timedelta(days=30))
    until = min(until, now)
    if until <= since:
        return False, "수집할 구간이 지났거나 너무 짧아요."

    base = ENV.get("THREADS_BASE_URL", "https://graph.threads.net").rstrip("/")
    version = ENV.get("THREADS_API_VERSION", "v1.0")
    user_id = ENV.get("THREADS_USER_ID", "").strip() or "me"

    me_url = f"{base}/{version}/me"
    me_request = urllib.request.Request(
        f"{me_url}?fields=id,username",
        headers={"Authorization": f"Bearer {ENV.get('THREADS_ACCESS_TOKEN', '')}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(me_request, timeout=30) as response:
            me = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        state.update(
            last_run_at=now.isoformat(timespec="seconds"),
            last_status="error",
            last_error=f"HTTP {error.code}: {detail}",
        )
        save_state(state)
        return False, f"토큰 계정을 확인하지 못했어요(HTTP {error.code}). 상세: {detail}"
    except Exception as error:
        state.update(
            last_run_at=now.isoformat(timespec="seconds"),
            last_status="error",
            last_error=str(error),
        )
        save_state(state)
        return False, f"토큰 계정을 확인하지 못했어요: {error}"

    target = ENV.get("THREADS_TARGET_USERNAME", "").strip()
    username = str(me.get("username", ""))
    if target and username != target:
        state.update(
            last_run_at=now.isoformat(timespec="seconds"),
            last_status="error",
            last_error=f"token account {username} != target {target}",
        )
        save_state(state)
        return False, f"토큰 계정({username})이 수집 대상({target})과 달라요. 대상 계정의 토큰/사용자 ID를 확인하세요."

    url = f"{base}/{version}/{user_id}/threads"
    query = urllib.parse.urlencode(
        {
            "fields": "id,permalink,text,timestamp,like_count,replies_count,reposts_count,share_count",
            "since": int(since.timestamp()),
            "until": int(until.timestamp()),
            "limit": "100",
        }
    )
    request = urllib.request.Request(
        f"{url}?{query}",
        headers={"Authorization": f"Bearer {ENV.get('THREADS_ACCESS_TOKEN', '')}"},
        method="GET",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        state.update(
            last_run_at=now.isoformat(timespec="seconds"),
            last_status="error",
            last_error=f"HTTP {error.code}: {detail}",
        )
        save_state(state)
        return False, f"Threads 수집이 오류를 냈어요(HTTP {error.code}). 상세: {detail}"
    except Exception as error:
        state.update(
            last_run_at=now.isoformat(timespec="seconds"),
            last_status="error",
            last_error=str(error),
        )
        save_state(state)
        return False, f"Threads 수집 요청을 보내지 못했어요: {error}"

    items = body.get("data", [])
    data = load_posts()
    existing = {post.get("id") for post in data.get("posts", [])}
    added = 0
    for item in items:
        post_id = item.get("id")
        if not post_id or post_id in existing:
            continue
        moment = parse_threads_time(item.get("timestamp"))
        posted_date = moment.date().isoformat() if moment else str(item.get("timestamp", ""))[:10]
        metrics = item.get("metrics") or {}
        new_post = {
            "id": post_id,
            "permalink": item.get("permalink", ""),
            "posted_label": relative_label(moment, now) if moment else "",
            "posted_date": posted_date,
            "text": item.get("text", ""),
            "metrics": {
                "replies": metrics.get("replies_count", 0),
                "likes": metrics.get("like_count", 0),
                "reposts": metrics.get("reposts_count", 0),
                "shares": metrics.get("share_count", 0),
            },
            "summary": "",
            "points": [],
            "tags": [],
            "trend": "",
            "limits": [],
        }
        data.setdefault("posts", []).append(new_post)
        existing.add(post_id)
        added += 1

    if added:
        data["posts"].sort(key=lambda post: str(post.get("posted_date", "")), reverse=True)
        data["collected_at"] = now.isoformat(timespec="seconds")
        data["source"] = "Threads API 자동 수집"
        data["api_connected"] = True
        save_posts(data)

    state.update(
        last_collected_at=now.isoformat(timespec="seconds"),
        last_run_at=now.isoformat(timespec="seconds"),
        last_status="ok" if added or not items else "ok",
        last_error="",
        last_count=len(items),
        last_added=added,
    )
    save_state(state)
    return True, f"새 글 {added}건을 추가했어요. 이번 조회 {len(items)}건."


def collect_range(start_text, end_text):
    try:
        start_date = datetime.fromisoformat(start_text).date()
        end_date = datetime.fromisoformat(end_text).date()
    except ValueError:
        return False, "날짜는 YYYY-MM-DD 형식으로 보내줘."
    start = datetime.combine(start_date, dt_time.min, tzinfo=KST)
    end = datetime.combine(end_date, dt_time.max, tzinfo=KST)
    return collect_once(start, end)


def next_collection_run(now=None):
    now = now or kst_now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for hour in COLLECTION_HOURS:
        candidate = today.replace(hour=hour)
        if candidate > now:
            return candidate
    return (today + timedelta(days=1)).replace(hour=COLLECTION_HOURS[0])


def scheduler_loop():
    while True:
        now = kst_now()
        state = load_state()
        last = state.get("last_collected_at")
        due = False
        if last:
            try:
                due = (now - datetime.fromisoformat(last).astimezone(KST)) >= timedelta(hours=3)
            except ValueError:
                due = True
        else:
            due = True
        if due:
            collect_once()
        run_at = next_collection_run(now)
        time.sleep(max(1, (run_at - now).total_seconds() + 5))


class LocalHandler(SimpleHTTPRequestHandler):
    def end_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return None

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/.env", "/data/collect_state.json", "/server.py"):
            self.end_json(404, {"ok": False, "error": "찾을 수 없어요."})
            return
        if path == "/api/health":
            state = load_state()
            data = load_posts()
            self.end_json(
                200,
                {
                    "ok": True,
                    "posts": len(data.get("posts", [])),
                    "last_collected_at": state.get("last_collected_at"),
                    "last_status": state.get("last_status"),
                    "model": MODEL_ID,
                },
            )
            return
        if path == "/api/ask":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            question = (query.get("question") or query.get("q") or [""])[0].strip()
            if not question:
                self.end_json(200, {"ok": True, "service": "Threads Q&A", "model": MODEL_ID})
                return
            try:
                result = answer_question(question)
            except Exception as error:
                self.end_json(500, {"ok": False, "error": f"질문 처리를 못 했어요: {error}"})
                return
            self.end_json(200, result)
            return
        if path == "/api/summarize":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            date_text = (query.get("date") or [""])[0]
            ok, payload, _ = summarize_date(date_text)
            self.end_json(200 if ok else 400, payload)
            return
        if path == "/api/collect-range":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            start_text = (query.get("since") or [""])[0]
            end_text = (query.get("until") or [""])[0]
            ok, message = collect_range(start_text, end_text)
            self.end_json(200 if ok else 400, {"ok": ok, "message": message})
            return
        super().do_GET()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/ask":
            payload = self.read_json()
            if payload is None:
                self.end_json(400, {"ok": False, "error": "JSON 본문이 필요해요."})
                return
            question = str(payload.get("question") or payload.get("q") or "").strip()
            if not question:
                self.end_json(400, {"ok": False, "error": "질문을 입력해줘."})
                return
            try:
                result = answer_question(question)
            except Exception as error:
                self.end_json(500, {"ok": False, "error": f"질문 처리를 못 했어요: {error}"})
                return
            self.end_json(200, result)
            return
        if path == "/api/summarize":
            payload = self.read_json()
            if payload is None:
                self.end_json(400, {"ok": False, "error": "JSON 본문이 필요해요."})
                return
            date_text = str(payload.get("date", ""))
            ok, result, _ = summarize_date(date_text)
            self.end_json(200 if ok else 400, result)
            return
        if path == "/api/collect":
            ok, message = collect_once()
            self.end_json(200 if ok else 502, {"ok": ok, "message": message})
            return
        self.end_json(404, {"ok": False, "error": "찾을 수 없어요."})

    def log_message(self, fmt, *args):
        print(f"[{kst_now().strftime('%Y-%m-%d %H:%M:%S')}] {fmt % args}")


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    if os.environ.get("ENABLE_COLLECTOR") == "1":
        threading.Thread(target=scheduler_loop, daemon=True).start()
    print(f"요약 서버: http://{host}:{port}/summary.html")
    print(f"현황판: http://{host}:{port}/index.html")
    ThreadingHTTPServer((host, port), LocalHandler).serve_forever()


if __name__ == "__main__":
    main()