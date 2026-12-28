import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler

KST = timezone(timedelta(hours=9))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BASE_DIR, "..", "data", "posts.json")
MODEL_ID = "solar-mini-4-5"
UPSTAGE_URL = "https://api.upstage.ai/v1/chat/completions"
MAX_POSTS = 20


def load_posts():
    with open(DATA_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def build_prompt(question, posts):
    lines = [
        f"사용자 질문: {question}",
        "",
        f"수집된 Threads 게시물 {len(posts)}건이야. 질문의 의도를 해석하고, 질문에 맞는 게시물을 골라 근거와 함께 한국어로 답해.",
        "제공된 게시물에 없는 내용은 추측하지 말고 '제공된 데이터에서 확인되지 않아요'라고 말해.",
        "답변에는 어떤 게시물을 근거로 썼는지 ID나 링크를 포함해.",
        "",
        "아래 키만 가진 JSON 객체로만 답해. 코드블록 없이.",
        '{"interpretation": "질문 해석 한 문장", "answer": "사용자에게 보여줄 답변", "matched_ids": ["게시물 ID"], "reasoning": [{"id": "게시물 ID", "reason": "왜 관련 있는지 한 문장"}]}',
        "",
        "게시물:",
    ]
    for index, post in enumerate(posts, start=1):
        lines.append(f"[{index}] id={post.get('id', '')} | date={post.get('posted_date', '')} | link={post.get('permalink', '')}")
        lines.append(f"text: {post.get('text', '')}")
        if post.get("summary"):
            lines.append(f"기존 요약: {post.get('summary')}")
        lines.append("")
    return "\n".join(lines)


def get_api_key():
    key = os.environ.get("UPSTAGE_API_KEY", "").strip()
    if key:
        return key
    env_path = os.path.join(BASE_DIR, "..", ".env")
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("UPSTAGE_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def call_solar(prompt):
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError("UPSTAGE_API_KEY가 .env나 환경 변수에 없어요.")
    payload = {
        "model": MODEL_ID,
        "messages": [
            {
                "role": "system",
                "content": "너는 수집된 Threads 게시물을 근거로 답하는 한국어 어시스턴트야. 제공된 게시물만 사용하고, 없는 내용은 확인되지 않았다고 말해.",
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


def parse_json(text):
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```", 2)[1]
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.rsplit("```", 1)[0]
    try:
        return json.loads(cleaned)
    except ValueError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start:end + 1])
            except ValueError:
                return None
    return None


def answer_question(question):
    data = load_posts()
    posts = data.get("posts", [])[:MAX_POSTS]
    if not posts:
        return {
            "ok": True,
            "question": question,
            "interpretation": "수집된 게시물이 없어요.",
            "answer": "아직 수집된 게시물이 없어서 질문에 답할 근거가 없어요. 수집이 끝난 뒤 다시 물어봐 주세요.",
            "matched": [],
            "model": MODEL_ID,
            "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        }

    raw = call_solar(build_prompt(question, posts))
    parsed = parse_json(raw) or {}
    answer = str(parsed.get("answer") or raw).strip()
    interpretation = str(parsed.get("interpretation") or "질문을 해석했어요.")
    matched_ids = [str(item) for item in parsed.get("matched_ids", []) if str(item)]
    by_id = {post.get("id"): post for post in posts}
    matched = []
    for post_id in matched_ids:
        post = by_id.get(post_id)
        if post:
            matched.append(
                {
                    "id": post.get("id"),
                    "permalink": post.get("permalink"),
                    "posted_date": post.get("posted_date"),
                }
            )
    if not matched:
        matched = [
            {"id": post.get("id"), "permalink": post.get("permalink"), "posted_date": post.get("posted_date")}
            for post in posts[:1]
        ]

    return {
        "ok": True,
        "question": question,
        "interpretation": interpretation,
        "answer": answer,
        "matched": matched,
        "model": MODEL_ID,
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
    }


def build_summary_prompt(date_text, posts):
    lines = [
        f"다음은 {date_text}(KST)에 Threads에 업로드된 게시물 {len(posts)}건이야.",
        "각 게시물의 텍스트와 링크만 사용해 한국어로 요약해줘.",
        "원문에 없는 내용은 추측하지 말고, 확인되지 않은 부분은 '확인되지 않음'이라고 표시해.",
        "",
        "출력 형식:",
        "1) 전체 요약: 3문장 이내",
        "2) 게시물별 요약: 게시물마다 한 줄",
        "3) 핵심 포인트: 3개",
        "4) 태그: 3개 이내",
        "5) 근거 링크: 게시물 링크",
        "",
    ]
    for index, post in enumerate(posts, start=1):
        lines.append(f"[{index}] {post.get('text', '')}")
        lines.append(f"링크: {post.get('permalink', '')}")
        lines.append("")
    return "\n".join(lines)


def summarize_date(date_text):
    try:
        datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:
        return False, {"ok": False, "error": "날짜는 YYYY-MM-DD 형식으로 보내줘."}

    data = load_posts()
    posts = [post for post in data.get("posts", []) if post.get("posted_date") == date_text]
    posts = posts[-MAX_POSTS:]
    if not posts:
        return True, {
            "ok": True,
            "date": date_text,
            "count": 0,
            "summary": "이 날짜에는 수집된 게시물이 없어요. 수집 일정을 확인하거나 다른 날짜를 보내줘.",
            "model": MODEL_ID,
            "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            "posts": [],
        }

    try:
        summary = call_solar(build_summary_prompt(date_text, posts))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        return False, {
            "ok": False,
            "error": f"요약 API가 오류를 냈어요(HTTP {error.code}). 잠시 후 다시 시도해줘. 상세: {detail}",
        }
    except Exception as error:
        return False, {"ok": False, "error": f"요약 API를 호출하지 못했어요: {error}"}

    return True, {
        "ok": True,
        "date": date_text,
        "count": len(posts),
        "summary": summary,
        "model": MODEL_ID,
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "posts": [
            {"id": post.get("id"), "permalink": post.get("permalink"), "posted_label": post.get("posted_label")}
            for post in posts
        ],
    }


class handler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/api/summarize":
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                self.send_json(400, {"ok": False, "error": "JSON 본문이 필요해요."})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                self.send_json(400, {"ok": False, "error": "JSON 형식이 아니에요."})
                return
            ok, result = summarize_date(str(payload.get("date", "")))
            self.send_json(200 if ok else 400, result)
            return
        if path != "/api/ask":
            self.send_json(404, {"ok": False, "error": "찾을 수 없어요."})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self.send_json(400, {"ok": False, "error": "JSON 본문이 필요해요."})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            self.send_json(400, {"ok": False, "error": "JSON 형식이 아니에요."})
            return
        question = str(payload.get("question") or payload.get("q") or "").strip()
        if not question:
            self.send_json(400, {"ok": False, "error": "질문을 입력해줘."})
            return
        if len(question) > 1000:
            self.send_json(400, {"ok": False, "error": "질문은 1000자 이내로 보내줘."})
            return
        try:
            result = answer_question(question)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:300]
            self.send_json(502, {"ok": False, "error": f"요약 API가 오류를 냈어요(HTTP {error.code}). 상세: {detail}"})
            return
        except Exception as error:
            self.send_json(500, {"ok": False, "error": f"질문 처리를 못 했어요: {error}"})
            return
        self.send_json(200, result)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/ask":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            question = (query.get("question") or query.get("q") or [""])[0].strip()
            if not question:
                self.send_json(200, {"ok": True, "service": "Threads Q&A", "model": MODEL_ID})
                return
            if len(question) > 1000:
                self.send_json(400, {"ok": False, "error": "질문은 1000자 이내로 보내줘."})
                return
            try:
                result = answer_question(question)
            except Exception as error:
                self.send_json(500, {"ok": False, "error": f"질문 처리를 못 했어요: {error}"})
                return
            self.send_json(200, result)
            return
        if path == "/api/summarize":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            date_text = (query.get("date") or [""])[0]
            ok, payload = summarize_date(date_text)
            self.send_json(200 if ok else 400, payload)
            return
        self.send_json(404, {"ok": False, "error": "찾을 수 없어요."})