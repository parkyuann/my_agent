import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from heapq import nlargest

KST = timezone(timedelta(hours=9))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BASE_DIR, "..", "data", "posts.json")
MODEL_ID = "solar-mini-4-5"
UPSTAGE_URL = "https://api.upstage.ai/v1/chat/completions"
MAX_EVIDENCE_POSTS = 5
MAX_PROMPT_BYTES = 16_384


def load_posts():
    with open(DATA_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def search_terms(text):
    """검색용 단어와 한글 두 글자 조합을 추출한다. 원문은 게시물 단위로 유지한다."""
    terms = set()
    for word in re.findall(r"[a-z]+|\d+(?:\.\d+)?|[가-힣]+", text.casefold()):
        if word.isdigit() or word in {"ai", "관련", "게시물", "수집된", "무엇인가요", "얼마인가요"}:
            continue
        if len(word) >= 2:
            terms.add(word)
        if len(word) > 2 and "가" <= word[0] <= "힣":
            terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


class PostIndex:
    def __init__(self, posts):
        self.posts = posts
        self.by_date = defaultdict(list)
        self.latest_date = {}
        self.by_term = defaultdict(list)
        for index, post in enumerate(posts):
            date = post.get("posted_date")
            self.by_date[date].append(index)
            if date:
                month_day = date[5:]
                self.latest_date[month_day] = max(date, self.latest_date.get(month_day, ""))
            text = " ".join((post.get("text") or "", post.get("summary") or ""))
            for term in search_terms(text):
                self.by_term[term].append(index)

    def candidates(self, question, date_text):
        scope = self.by_date.get(date_text, []) if date_text else range(len(self.posts))
        if len(scope) <= MAX_EVIDENCE_POSTS:
            return [self.posts[i] for i in scope]

        # 희소한 검색어에 높은 가중치를 주고, 같은 점수에서는 저장 순서를 유지한다.
        scores = Counter()
        for term in sorted(search_terms(question)):
            matches = self.by_term.get(term, [])
            weight = math.log((len(self.posts) + 1) / (len(matches) + 1))
            for i in matches:
                if not date_text or self.posts[i].get("posted_date") == date_text:
                    scores[i] += weight
        if not scores:
            return [self.posts[i] for i in scope[:MAX_EVIDENCE_POSTS]]
        ranked = nlargest(MAX_EVIDENCE_POSTS, scores, key=lambda i: (scores[i], -i))
        return [self.posts[i] for i in ranked]


@lru_cache(maxsize=1)
def _read_index(path, modified_ns, size):
    return PostIndex(load_posts().get("posts", []))


def load_index():
    stat = os.stat(DATA_PATH)
    return _read_index(DATA_PATH, stat.st_mtime_ns, stat.st_size)


def select_evidence(index, question):
    date_text = detect_question_date(question)
    if not date_text:
        match = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", question)
        if match:
            month, day = map(int, match.groups())
            month_day = f"{month:02d}-{day:02d}"
            date_text = index.latest_date.get(month_day, f"{datetime.now(KST).year}-{month_day}")
    candidates = index.candidates(question, date_text)
    selected = []
    for post in candidates:
        prompt = build_prompt(question, selected + [post], date_text)
        if len(prompt.encode("utf-8")) <= MAX_PROMPT_BYTES:
            selected.append(post)
    return date_text, selected


def build_prompt(question, posts, scope_date=None):
    scope = f"{scope_date}(KST)에 게시된" if scope_date else "검색된"
    lines = [
        f"사용자 질문: {question}",
        "",
        f"{scope} Threads 게시물 {len(posts)}건이야. 질문의 의도를 해석하고, 질문에 맞는 게시물을 골라 근거와 함께 한국어로 답해.",
        "제공된 게시물에 없는 내용은 추측하지 말고 '검색된 게시물에서 확인되지 않아요'라고 말해.",
        "답변에는 어떤 게시물을 근거로 썼는지 ID나 링크를 포함해.",
        "",
        "아래 키만 가진 JSON 객체로만 답해. 코드블록 없이. 관련 게시물이 없으면 matched_ids를 빈 배열 []로 두고, 답변에 근거를 억지로 붙이지 마.",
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

    def loads(value):
        try:
            return json.loads(value)
        except ValueError:
            return None

    parsed = loads(cleaned)
    if isinstance(parsed, str):
        parsed = loads(parsed.strip())
    if isinstance(parsed, dict):
        return parsed

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = loads(cleaned[start:end + 1])
        if isinstance(parsed, dict):
            return parsed
    return None


def detect_question_date(question):
    text = question.strip()
    match = re.search(r'(20\d{2})\s*[-/.년]\s*(\d{1,2})\s*[-/.월]\s*(\d{1,2})\s*일?', text)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=KST).date().isoformat()
        except ValueError:
            pass
    now = datetime.now(KST).date()
    if re.search(r'오늘', text):
        return now.isoformat()
    if re.search(r'어제', text):
        return (now - timedelta(days=1)).isoformat()
    if re.search(r'그제', text):
        return (now - timedelta(days=2)).isoformat()
    if re.search(r'글피', text):
        return (now + timedelta(days=2)).isoformat()
    return None


def matched_post_ids(parsed, posts):
    ids = [post["id"] for post in posts]
    matched = []
    values = parsed.get("matched_ids")
    if not isinstance(values, list):
        return []
    for value in values:
        post_id = str(value)
        if post_id not in ids and re.fullmatch(r"[1-9]\d{0,2}", post_id):
            position = int(post_id) - 1
            if position < len(ids):
                post_id = ids[position]
        if post_id in ids and post_id not in matched:
            matched.append(post_id)
    return matched


def answer_question(question):
    index = load_index()
    date_text, posts = select_evidence(index, question)
    if not posts:
        if index.posts and (not date_text or index.by_date.get(date_text)):
            return {
                "ok": True,
                "question": question,
                "answer": "검색된 게시물이 입력 길이 제한을 넘어 답변에 사용할 수 없어요.",
                "matched": [],
                "model": MODEL_ID,
                "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            }
        if date_text:
            return {
                "ok": True,
                "question": question,
                "date": date_text,
                "interpretation": f"{date_text}에는 수집된 게시물이 없어요.",
                "answer": f"{date_text}에는 수집된 게시물이 없어요. 수집 일정을 확인하거나 다른 날짜를 보내줘.",
                "matched": [],
                "model": MODEL_ID,
                "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            }
        return {
            "ok": True,
            "question": question,
            "interpretation": "수집된 게시물이 없어요.",
            "answer": "아직 수집된 게시물이 없어서 질문에 답할 근거가 없어요. 수집이 끝난 뒤 다시 물어봐 주세요.",
            "matched": [],
            "model": MODEL_ID,
            "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        }

    raw = call_solar(build_prompt(question, posts, date_text))
    parsed = parse_json(raw) or {}
    answer = str(parsed.get("answer") or raw).strip()
    if date_text:
        answer = f"{date_text} 게시물 기준\n\n{answer}"
    interpretation = str(parsed.get("interpretation") or "질문을 해석했어요.")
    matched_ids = matched_post_ids(parsed, posts)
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
    return {
        "ok": True,
        "question": question,
        "date": date_text,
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
        lines.append(summary_entry(index, post))
    return "\n".join(lines)


def summary_entry(index, post):
    return f"[{index}] {post.get('text', '')}\n링크: {post.get('permalink', '')}\n"


def select_summary_posts(date_text, posts):
    size = len(build_summary_prompt(date_text, []).encode("utf-8"))
    for count, post in enumerate(posts, start=1):
        size += 1 + len(summary_entry(count, post).encode("utf-8"))
        if size + len(str(count)) - 1 > MAX_PROMPT_BYTES:
            return posts[:count - 1]
    return posts


def summarize_date(date_text):
    try:
        datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:
        return False, {"ok": False, "error": "날짜는 YYYY-MM-DD 형식으로 보내줘."}

    data = load_posts()
    daily_posts = [post for post in data.get("posts", []) if post.get("posted_date") == date_text]
    posts = select_summary_posts(date_text, daily_posts)
    if daily_posts and not posts:
        return False, {"ok": False, "error": "첫 게시물이 입력 길이 제한을 넘어 요약할 수 없어요."}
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
        if len(posts) < len(daily_posts):
            summary = f"전체 {len(daily_posts)}건 중 앞 {len(posts)}건만 요약했어요.\n\n{summary}"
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


def _json_response(start_response, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    start_response(
        f"{status} OK",
        [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
        ],
    )
    return [body]


def _read_json(environ):
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        return "empty", None
    raw = environ["wsgi.input"].read(length)
    try:
        return "ok", json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "invalid", None


def _query(environ):
    return urllib.parse.parse_qs(environ.get("QUERY_STRING") or "")


def _answer(method, path, query, environ):
    if path == "/api/ask":
        if method == "GET":
            question = (query.get("question") or query.get("q") or [""])[0].strip()
            if not question:
                return 200, {"ok": True, "service": "Threads Q&A", "model": MODEL_ID}
        else:
            state, payload = _read_json(environ)
            if state == "empty":
                return 400, {"ok": False, "error": "JSON 본문이 필요해요."}
            if state == "invalid":
                return 400, {"ok": False, "error": "JSON 형식이 아니에요."}
            question = str(payload.get("question") or payload.get("q") or "").strip()
            if not question:
                return 400, {"ok": False, "error": "질문을 입력해줘."}
        if len(question) > 1000:
            return 400, {"ok": False, "error": "질문은 1000자 이내로 보내줘."}
        try:
            return 200, answer_question(question)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:300]
            if method == "POST":
                return 502, {"ok": False, "error": f"요약 API가 오류를 냈어요(HTTP {error.code}). 상세: {detail}"}
            return 500, {"ok": False, "error": f"질문 처리를 못 했어요: {error}"}
        except Exception as error:
            return 500, {"ok": False, "error": f"질문 처리를 못 했어요: {error}"}

    if path == "/api/summarize":
        if method == "GET":
            date_text = (query.get("date") or [""])[0]
        else:
            state, payload = _read_json(environ)
            if state == "empty":
                return 400, {"ok": False, "error": "JSON 본문이 필요해요."}
            if state == "invalid":
                return 400, {"ok": False, "error": "JSON 형식이 아니에요."}
            date_text = str(payload.get("date") or "")
        ok, result = summarize_date(date_text)
        return (200 if ok else 400), result

    return 404, {"ok": False, "error": "찾을 수 없어요."}


def handler(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO") or "/"
    status, payload = _answer(method, path, _query(environ), environ)
    return _json_response(start_response, status, payload)


if __name__ == "__main__":
    from wsgiref.simple_server import make_server

    print("http://127.0.0.1:8000")
    make_server("127.0.0.1", 8000, handler).serve_forever()
