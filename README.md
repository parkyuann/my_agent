# Threads AI 정보 수집과 정리

Day 5 주제 페이지 기준의 1인 과제예요. 사용자가 '오늘 새로운 소식 알려줘' 또는 '어제 소식 알려줘'라고 말하면, 해당 날짜에 업로드된 Threads 게시물 내용을 Solar Mini 4.5 API로 요약해 전달하는 것이 목표예요.

## 과제 이름
Threads AI 정보 수집과 정리 (Day 5 · 1인 완료 기준)

## 누가 쓰는지
- 박유안 · AI 엔지니어 취업 준비
- Threads AI 정보를 팔로우·알림·틈틈이 직접 확인하는 사람이에요.
- 놓치는 정보가 많고, 틈틈이 시간을 내야 하는 부담이 있어요.
- 이번 범위는 수집된 새 글 중에서 사용자가 말한 날짜(오늘·어제)의 글을 골라 요약해 전달하는 것이에요. 자동 수집은 후순위로 미뤘어요.

## 폴더 구성
```
my_agent/
├─ index.html            Threads AI 현황판(한 줄 요약, 지금과 목표, 로드맵, 막힌 점, 결과물 링크)
├─ topic.html            과제 요구사항 요약(사용자·목적·입력·출력·제약조건·성공 기준·제외 범위)
├─ app/index.html        카드 뉴스 결과 화면(수집 현황, 카드 여러 장, 체크리스트, 처리 기록)
├─ summary.html          오늘·어제 요약 요청 화면(채팅형)
├─ ask.html              질문·답변 화면(ChatGPT 스타일 채팅, 근거 링크 포함)
├─ talk/intro.html        1분 과제 소개 발표 화면
├─ talk/roadmap.html      1분 검증 결과·로드맵 발표 화면
├─ api/ask.py            질문 해석·근거 매칭 Vercel 서버리스 함수
├─ tools/local_server.py       로컬 요약 API·수집 스케줄러·정적 파일 서버
├─ data/posts.json       수집된 글의 원문·시각·링크·요약·포인트·태그·근거·한계
├─ game/                 카드 짝 맞추기 게임(16장, 4×4/8×8, 시간·시도·점수)
├─ sample/               입력 예시(가상 자료)
├─ work/                 수집·정리 기록과 작업 목록
├─ 데이터 수집,정리/      수집·정리 스킬
├─ draft.md, agents-*.md, 데이터 관리 에이전트.md  요구사항 초안과 역할별 계획·메모
├─ *.zip                 index.html 사본
├─ .env.example          Threads API 설정 예시
└─ github-publish/       업로드 도구(저장소에 올리지 않음)
```

## 실행 방법
로컬에서는 `python tools/local_server.py`를 실행한 뒤 `http://localhost:8000/summary.html` 또는 `http://localhost:8000/ask.html`을 열어요. 현황판은 `http://localhost:8000/index.html`에서 볼 수 있어요.

Vercel에는 정적 화면과 `api/ask.py` 함수만 배포해요. 자동 수집 스케줄러는 Vercel 서버리스에서 계속 돌지 않으므로 후순위로 미뤘어요. `ann-my-agent`에는 `public/` 정적 파일과 `UPSTAGE_API_KEY`를 포함해 배포했고, `/`·`/ask.html`·`/talk/...`와 API를 확인했어요. 이후 화면 수정 시 `public/`에도 반영해야 해요.

## Vercel 배포
1. `npx vercel login`으로 로그인한 뒤, Vercel에 `UPSTAGE_API_KEY` 환경 변수를 추가해요.
2. 이 폴더를 프로젝트로 연결하거나 `npx vercel deploy --prod`를 실행해요.
3. 배포된 주소에서 `ask.html`과 `summary.html`을 열어요.

익명 임시 배포는 정적 파일과 환경 변수를 포함하지 못해서, 로그인 후 배포하는 게 좋아요.

## 요약 요청
- `summary.html`에서 날짜를 고르고 ‘요약 받기’를 누르면, 해당 날짜의 `data/posts.json` 게시물을 Solar Mini 4.5(`solar-mini-4-5`)로 요약해요.
- API 키는 서버에서만 읽고 응답이나 브라우저에 내보내지 않아요.
- 로컬 수집은 08:00 KST부터 3시간 간격으로 시도하고, `data/collect_state.json`에 마지막 시도·성공 시각을 남겨요. Vercel 배포에는 포함하지 않아요.

## 질문·답변
- `ask.html`(ChatGPT 스타일 채팅)에서 질문을 넣으면 Solar Mini 4.5가 질문을 해석하고, `data/posts.json`에서 맞는 게시물을 골라 근거 링크와 함께 답해요.
- 근거가 없으면 “제공된 데이터에서 확인되지 않아요”라고 답해요.
- 배포에서는 `data/posts.json`이 포함되며, 새 수집 파일을 반영하려면 재배포해요.

## 발표 자료
- `talk/intro.html`: 1분 과제 소개(문제→해결→범위, 발표 구성).
- `talk/roadmap.html`: 1분 검증 결과와 로드맵(지표, 남은 일, Day 4~6).
- 3분 앱 시연: 새 입력 1건을 넣고 결과 화면이 나오는 것을 보여줘요.

## 참고
- 대상 범위는 choi.openai 1곳의 'AI' 관련 새 글이고, 키워드는 추후 확장해요.
- 수집은 매일 08:00 KST부터 3시간 간격(08·11·14·17·20·23시)에 시도하고, 최근 30일 이내 게시물을 대상으로 해요. 처리 시간은 10분 이내(목표 5분)를 목표로 하고, 갱신은 하루 3회예요.
- 성공 기준은 처리 시간 5분 이내, 누락 점검 체크리스트 3항목, 근거 링크 1개 이상이에요. 현재 값은 처리 시간 00:03(시연), 체크리스트 3/3, 근거 링크 실제 3건이고, 점수는 아직 산정하지 않았어요.
- 자동 수집은 후순위로 미뤘고, Vercel 배포에는 스케줄러를 포함하지 않아요. Vercel에서는 `/api/ask`·`/api/summarize`와 정적 화면이 배포/검증됐어요.
- 공유 범위는 본인만 비공개예요.