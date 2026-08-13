# custom_ext — 폐쇄망 배포용 확장

kotaemon을 **인덱싱 앱이 아니라 검색 + UI 레이어**로 쓰기 위한 확장 모음.
문서 수집은 외부 파이프라인이 담당하고, 이 앱은 이미 채워진 pgvector 테이블을
조회해서 답변과 근거를 보여준다.

upstream(`libs/kotaemon`, `libs/ktem`) 코드는 **수정하지 않는다.**
`flowsettings.py`와 `.env`에만 설정 블록이 추가되어 있고,
`USE_PGVECTOR=false`로 되돌리면 원래 kotaemon 동작으로 복구된다.

## 구성

| 파일 | 역할 |
|---|---|
| `internal_llm.py` | 사내 게이트웨이(`/api/v1/responses`)용 ChatLLM. SSE 스트리밍 파싱 |
| `internal_embeddings.py` | watsonx 배포 bge-m3 임베딩. authorize → 토큰 캐싱 → 배포 호출 |
| `pgvector_retriever.py` | pgvector 직접 조회. DSN 미설정 시 mock 모드 |
| `pgvector_index.py` | BaseIndex 구현. 인덱싱/업로드 비활성 |
| `pgvector_selector.py` | 보이지 않는 선택기 스텁 (아래 "upstream 제약" 참고) |
| `reasoning.py` | FullQAPipeline + top-k 요약 테이블 |
| `run.sh` | 기동 스크립트 (바인딩 주소 + 설정 누락 사전 점검) |

## 반입 절차

1. `custom_ext/` 폴더 전체, `flowsettings.py`, `.env` 반입
2. `psycopg2-binary` 설치 — **기본 의존성에 없다.** 도커로 배포하면 이미지에
   포함되므로 이 단계는 건너뛴다. 맨몸으로 설치할 때만 wheel을 미리 받아
   같이 반입한다 (바이너리라 git에는 올리지 않는다).

   ```bash
   # 인터넷 되는 장비에서 - 대상 장비의 파이썬 버전에 맞출 것
   pip download psycopg2-binary --only-binary=:all: \
       --python-version 310 --platform manylinux_2_17_x86_64 --abi cp310 \
       -d vendor_wheels

   # 폐쇄망 장비에서 - venv에 pip이 없으므로(uv 관리) uv pip을 쓴다
   uv pip install --python .venv/bin/python vendor_wheels/psycopg2_binary-*.whl
   ```
3. `.env` 채우기 — 아래 순서대로 하나씩 확인하며 진행할 것
4. 앱 기동 후 Settings에서 `Use LLM relevant scoring` 확인

### 3-1. 임베딩 먼저

가장 먼저 붙여야 한다. 이게 안 되면 검색 자체가 동작하지 않는다.

```
INTERNAL_EMB_URL / INTERNAL_EMB_AUTH_URL / INTERNAL_EMB_USERNAME / INTERNAL_EMB_API_KEY
INTERNAL_EMB_PAYLOAD_STYLE=input_data   # input_data | inputs | input | messages
```

`PAYLOAD_STYLE`은 배포 스키마에 따라 다르다. 4개를 순서대로 시도해서
200이 오는 것을 고른다. 응답에서 벡터를 꺼내는 경로는 `find_vectors()`가
자동 탐색하므로 별도 설정이 필요 없다.

**차원이 pgvector 컬럼과 일치하는지 반드시 확인할 것** (bge-m3 = 1024).
다르면 검색이 조용히 실패한다.

### 3-2. pgvector

```
PGVECTOR_DSN=postgresql://user:pw@host:5432/db
PGVECTOR_TABLE / PGVECTOR_COL_*
PGVECTOR_DISTANCE=cosine   # cosine | l2 | ip
```

실제 스키마를 보고 컬럼명을 채운다. **없는 컬럼은 빈 값으로 두면 되고**,
그 항목만 화면에서 빠진다.

`PGVECTOR_COL_PATH`는 PDF 원본의 **로컬 경로**여야 한다.
파일이 실제로 존재해야 `[Preview]` 링크가 붙는다 (`utils/render.py:82`에서
`os.path.isfile()` 검사). 원본이 외부 스토리지에 있으면 미리보기는 동작하지 않는다.

### 3-3. LLM

```
INTERNAL_LLM_URL / INTERNAL_LLM_API_KEY
INTERNAL_LLM_MODEL / INTERNAL_LLM_OPENAI_MODEL
INTERNAL_LLM_INPUT_MODE=text   # text = 대화를 한 문자열로 평탄화, messages = 배열 전송
```

게이트웨이가 `input`을 문자열로 받으면 `text`, 메시지 배열도 받으면 `messages`.
`messages`가 되면 시스템 프롬프트가 온전히 전달되므로 그쪽이 낫다.

## 도커 이미지

`Dockerfile`에 `closed` 스테이지가 추가되어 있다. **인터넷이 되는 장비에서
빌드해서 tar로 반입한다.** 빌드 자체가 apt / PyPI / github을 타므로 폐쇄망
안에서는 빌드할 수 없다.

```bash
# 반출 장비
docker build --target closed -t kotaemon-pgvector:1.0 .
docker save kotaemon-pgvector:1.0 | gzip > kotaemon-pgvector-1.0.tar.gz

# 폐쇄망 장비
gunzip -c kotaemon-pgvector-1.0.tar.gz | docker load
docker run -d --name kotaemon -p 7860:7860 \
    -v "$PWD/.env:/app/.env:ro" \
    -v kotaemon-data:/app/ktem_app_data \
    kotaemon-pgvector:1.0
```

`full`이 아니라 `lite` 기반이다. `full`의 무거운 것들(torch, unstructured,
libreoffice, tesseract)은 전부 **업로드 문서 파싱용**인데 이 배포는 인덱싱을
하지 않으므로 필요 없다.

**`.env`는 이미지에 굽지 않는다.** 실행 시 마운트한다. `.dockerignore`에
`.env`를 넣어둔 이유이기도 한데, 넣지 않으면 `COPY . /app`이 키가 든 `.env`를
레이어에 굽고 뒤에서 `.env.example`로 덮어써도 **앞 레이어에서 복구된다.**

`ktem_app_data`(대화 기록·계정·설정)는 볼륨으로 빼야 컨테이너를 갈아끼워도
남는다.

### 런타임에 받아오는 데이터

`uv sync`만으로는 자립형 이미지가 되지 않는다. 아래 셋은 설치 시점이 아니라
**첫 사용 시점에 네트워크로 받아오고, 기본 캐시가 `/tmp`라 컨테이너를 재시작할
때마다 다시 받는다.** `closed` 스테이지에서 캐시 경로를 `/app/.cache`로 옮기고
빌드 중에 미리 채워 둔다.

| 데이터 | 크기 | 없으면 |
|---|---|---|
| tiktoken cl100k BPE | 1.7MB | **답변 실패** (`format_context.py:42`가 답변 경로) |
| nltk `punkt_tab` | - | llama_index import 시 지연 |
| fast_langdetect `lid.176.bin` | 126MB | 근거 렌더링마다 타임아웃 대기 |

`detect()`는 기본값이 `auto`인데 이게 **대용량 모델을 받는다.** MemoryError에만
폴백하고 네트워크 오류에는 폴백하지 않는다.

`RUN` 마지막의 `test -n "$(ls -A ...)"`는 캐시가 실제로 채워졌는지 확인한다.
조용히 빈 채로 넘어가면 폐쇄망에 들어가서야 드러나기 때문이다.

컨테이너가 뜬 직후 `docker logs kotaemon` 앞부분의 preflight 경고 4줄이 모두
사라졌는지 확인할 것. 남아 있으면 `.env` 마운트가 안 된 것이다.

## 기동

```bash
./custom_ext/run.sh            # 포그라운드 (Ctrl-C로 종료)
./custom_ext/run.sh --daemon   # 백그라운드, ktem_app_data/kotaemon.log에 기록
```

**저장소의 `launch.sh`를 쓰지 말 것.** `ollama serve`를 같이 띄우는데 폐쇄망에는
붙을 대상이 없다.

`app.py`의 `launch()`에는 `server_name`이 없어서 그냥 실행하면 gradio 기본값인
`127.0.0.1`에 바인딩되고 **다른 장비에서 접속되지 않는다.** `run.sh`가
`GRADIO_SERVER_NAME=0.0.0.0`을 지정한다. 포트를 바꾸려면 `GRADIO_SERVER_PORT`를
export하고 실행하면 된다.

기동 전에 조용히 실패하는 항목(psycopg2 설치 여부, `PGVECTOR_DSN`,
`INTERNAL_EMB_URL`, `INTERNAL_LLM_URL`)을 점검해서 경고를 출력한다.
경고가 떠도 앱은 뜨므로 **반입 직후에는 경고 네 줄이 모두 사라졌는지 확인할 것.**

종료는 `kill $(cat ktem_app_data/kotaemon.pid)`.
`pkill -f 'python app.py'`는 **쓰지 말 것** — 그 패턴이 명령을 실행 중인 셸까지
매칭해서 자기 세션을 죽인다.

## 화면 기본값

채팅 화면 상단의 `Chat settings` 막대(Reasoning method / Model / Language /
Citation style)는 **숨겨져 있다.** 값은 아래 기본값으로 고정되고, 바꿔야 하면
Settings 탭에서 그대로 조정할 수 있다.

| 항목 | 기본값 | 정의 위치 |
|---|---|---|
| Language | `ko` (`KH_DEFAULT_LANG`로 변경) | `flowsettings.py` `USE_PGVECTOR` 블록 |
| Citation style | `highlight` | `reasoning.py` `get_user_settings()` |

숨기는 규칙은 `pgvector_selector.py`의 `HIDE_ACCORDION_CSS`
(`#chat-settings-expand`)에 있다. 컴포넌트를 제거하지 않고 CSS로만 가리는 이유는
ChatPage가 이 값들을 이벤트 체인에서 읽기 때문이다.

## 알려진 제약

**Answer confidence 지표는 나오지 않는다.**
`qa_score`는 LLM 응답의 logprobs로 계산되는데(`citation_qa.py:275`),
Responses 게이트웨이가 logprobs를 반환하지 않는다. 평가지표는
`LLM relevant score` 하나만 표시된다. 게이트웨이가 logprobs를 지원하게 되면
자동으로 살아난다.

**PDF가 아닌 문서는 미리보기가 없다.**
`Render.preview()`가 `file_type != application/pdf`이면 링크를 붙이지 않는다.

## upstream 제약 (수정 시 주의)

ChatPage에 문서화되지 않은 하드코딩 의존성이 둘 있다. 우회 코드가 이미
들어가 있으니 건드리지 말 것.

1. **reasoning id는 `simple`이어야 한다.**
   채팅 헤더의 Model/Citation 드롭다운이 `reasoning.options["simple"]`을
   직접 참조한다(`chat/__init__.py:339,345`). 다른 id를 쓰면 `KeyError`로 기동 실패.

2. **선택기 UI를 `None`으로 반환하면 안 된다.**
   ChatPage가 첫 인덱스의 gradio 컴포넌트를 위치로 참조하므로
   (`chat/__init__.py:452`의 `_indices_input[0]`, `[1]`) 빈 리스트면 `IndexError`.
   `pgvector_selector.HiddenSelector`가 숨겨진 컴포넌트 3개를 제공해 이를 만족시킨다.

3. **`selector_choices`는 `gr.State`여야 한다.**
   `submit_msg`가 이 값을 `[(name, id), ...]` 리스트로 순회한다
   (`chat/__init__.py:903`). `gr.JSON`을 쓰면 값이 직렬화된 문자열로 전달되어
   문자열을 한 글자씩 순회하다 `IndexError`가 난다. 이 예외는 Gradio가
   이벤트 체인 안에서 삼키기 때문에 **화면에는 아무 반응이 없고 로그에만 남는다.**
   채팅이 먹통이 되면 여기부터 확인할 것.

## 인덱스가 중복될 때

`IndexManager`는 설정과 무관하게 **DB에 등록된 모든 인덱스를 기동한다**
(`index/manager.py:1241`). 기존 `ktem_app_data`를 재사용하면 예전 File Collection
탭이 그대로 나타난다. 새 환경에서는 발생하지 않으며, 발생 시 해당 인덱스를
DB에서 삭제하면 된다.

## mock 모드

`PGVECTOR_DSN`이 비어 있으면 리트리버가 가짜 문서 5건을 반환한다.
DB 없이 화면·렌더링을 확인할 때 사용한다.
