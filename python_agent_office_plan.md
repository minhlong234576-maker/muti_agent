# Kế Hoạch Xây Dựng Phòng Làm Việc 2.5D Multi-Agent Bằng Python

Tài liệu này tổng hợp đầy đủ kiến trúc, cấu trúc thư mục, thư viện (`pyproject.toml` / `requirements.txt`), mô hình dữ liệu Pydantic, bộ gọi LLM đa provider, luồng xử lý 7 bước tạo App/Webapp, cấu hình API riêng cho từng agent và lộ trình triển khai để xây dựng **Phòng Làm Việc 2.5D Multi-Agent** bằng **Python**.

---

## 1. Mục tiêu & Phạm vi

- **Không gian 2.5D Isometric** nhẹ, mượt (không dùng 3D nặng), hiển thị 7 khu vực làm việc, bàn họp Sprint trung tâm, nhân vật di chuyển, bong bóng chat và gói dữ liệu bay giữa các bước.
- **Đầy đủ quy trình 7 bước chuẩn tạo App & Webapp (SDLC):**
  1. **Atlas (PM / Product Owner)** — Phân tích yêu cầu & viết `PRD_Backlog.md`
  2. **Pixel (UI/UX Designer)** — Thiết kế Wireframe & Design System (`UI_Spec_Flows.md`)
  3. **Nova (System Architect)** — Kiến trúc hệ thống, API Contract & ERD (`Architecture_ERD.md`)
  4. **Cipher (Backend & API Dev)** — Lập trình REST/GraphQL API, xác thực & DB (`backend_api_setup.ts`)
  5. **Lyra (Frontend & Mobile Dev)** — Dựng Client App & Webapp (`client_structure.md`)
  6. **Vega (QA & Security Tester)** — Unit/E2E test, rà soát bảo mật OWASP & vòng lặp trả bug về sửa (`QA_Security_Report.md`)
  7. **Orion (DevOps & Release)** — CI/CD pipeline, Docker & phát hành Production (`deploy_pipeline.yml`)
- **Cấu hình API độc lập cho từng agent:** mỗi agent chọn riêng Provider (`mock`, `gemini`, `openai`, `openrouter`, `anthropic`, `custom`/Ollama/LM Studio local), Base URL, Model, API Key, Temperature và System Prompt.
- **Chế độ kiểm soát:** hỗ trợ cả chạy tự động (`auto_mode`) lẫn **Duyệt tay** từng bước (`Approve` / `Request Rework`).

---

## 2. Lựa chọn kiến trúc UI bằng Python

| Tiêu chí | FastAPI + WebSocket + Canvas 2.5D (Khuyến nghị) | Desktop Native (`PySide6` / Qt) |
| --- | --- | --- |
| **Cách dựng UI 2.5D** | Tái sử dụng ngay `agent_office.html` chạy tại `localhost` | Vẽ trực tiếp bằng `QGraphicsScene` / `QPainter` |
| **Tốc độ phát triển** | Rất nhanh, UI linh hoạt & cập nhật realtime qua WebSocket | Trung bình, mất công dựng animation/layout thủ công |
| **Gọi API local / Ollama** | Chạy từ backend Python (`httpx`), không vướng CORS | Chạy từ worker thread Python (`httpx`), không vướng CORS |
| **Bảo mật API Key** | Lưu qua `keyring` (Windows Credential Manager / OS Keychain) | Lưu qua `keyring` (Windows Credential Manager / OS Keychain) |
| **Đóng gói phát hành** | Chạy bằng `uvicorn` hoặc đóng gói thành `.exe` bằng `PyInstaller` | Đóng gói `.exe` bằng `PyInstaller` |

> **Thiết kế chuẩn:** Tách hoàn toàn logic thành package `core/` (thuần Python `asyncio`, không phụ thuộc UI) để dù chạy qua **FastAPI + trình duyệt** hay nhúng vào **PySide6**, toàn bộ engine điều phối và gọi LLM vẫn dùng nguyên vẹn.

---

## 3. Cấu trúc dự án

```text
agent-office-py/
├── pyproject.toml              # Metadata & dependencies (hoặc requirements.txt)
├── .env.example                # Biến môi trường tùy chọn (không commit key thật)
├── app/
│   ├── main.py                 # Entrypoint FastAPI + static UI + WebSocket
│   ├── api_routes.py           # REST API cho cấu hình agent, lịch sử, export
│   ├── ws_bridge.py            # Nhận UiCommand -> Core; đẩy CoreEvent -> UI
│   └── core/
│       ├── __init__.py
│       ├── models.py           # Pydantic v2 models: AgentId, AgentApiConfig, Artifact
│       ├── events.py           # Schema UiCommand & CoreEvent
│       ├── llm/
│       │   ├── __init__.py
│       │   ├── base.py         # Abstract class LlmProvider
│       │   ├── mock.py         # Chế độ mô phỏng offline
│       │   ├── openai_compat.py# OpenAI, OpenRouter, Ollama, LM Studio
│       │   ├── gemini.py       # Google Gemini REST API
│       │   └── anthropic.py    # Anthropic Messages API
│       ├── workflow.py         # State machine 7 bước + QA bug-fix loop
│       ├── storage.py          # SQLite (aiosqlite) + OS keyring (API Key)
│       ├── notifier.py         # Thông báo Telegram Voice Call (CallMeBot) & Bot
│       ├── skills.py           # Bộ Skill/Plugin preset theo vai trò từ GitHub
│       └── exporter.py         # Xuất toàn bộ artifact ra thư mục dự án thật
├── ui/
│   └── agent_office.html       # Giao diện 2.5D Isometric hiện có
└── tests/
    ├── test_models.py
    ├── test_llm_mock.py
    └── test_workflow.py
```

---

## 4. Bộ thư viện (`requirements.txt`)

```txt
fastapi>=0.115.0
uvicorn[standard]>=0.32.0
websockets>=13.0
httpx>=0.28.0
pydantic>=2.10.0
aiosqlite>=0.20.0
keyring>=25.5.0
python-dotenv>=1.0.1
pytest>=8.3.0
pytest-asyncio>=0.24.0
```

*(Nếu chọn Desktop Native thay vì Web UI: thêm `PySide6>=6.8.0` và có thể bỏ `fastapi` / `uvicorn`.)*

---

## 5. Mô hình dữ liệu cốt lõi (`models.py` & `events.py`)

### 5.1. Enum & Pydantic Model

```python
from enum import Enum
from pydantic import BaseModel, Field

class AgentId(str, Enum):
    PM = "pm"
    UX = "ux"
    ARCH = "arch"
    BE = "be"
    FE = "fe"
    QA = "qa"
    DEVOPS = "devops"

class ProjectType(str, Enum):
    BOTH = "both"
    WEBAPP = "webapp"
    APP = "app"

class ProviderKind(str, Enum):
    MOCK = "mock"
    GEMINI = "gemini"
    OPENAI = "openai"
    OPENROUTER = "openrouter"
    ANTHROPIC = "anthropic"
    CUSTOM = "custom"

class AgentApiConfig(BaseModel):
    provider: ProviderKind = ProviderKind.MOCK
    base_url: str = ""
    model: str = "simulation-local"
    temperature: float = Field(default=0.4, ge=0.0, le=1.5)
    max_tokens: int = Field(default=1200, ge=64, le=8192)
    system_prompt: str = ""
    # API Key KHÔNG nằm trong model này khi ghi SQLite hay xuất JSON chia sẻ
```

### 5.2. Hợp đồng giao tiếp UI ↔ Core (WebSocket JSON)

- **`UiCommand` (UI → Core):**
  - `start_project`: `{ name, project_type, auto_mode }`
  - `approve_step`: `{}`
  - `request_rework`: `{ note }`
  - `send_user_message`: `{ target, text }`
  - `update_agent_config`: `{ agent_id, config, api_key }`
  - `test_agent_connection`: `{ agent_id }`
  - `cancel_run`: `{}`
  - `export_project`: `{ target_dir }`
- **`CoreEvent` (Core → UI):**
  - `step_changed`: `{ step_index, status, agent_id, progress }`
  - `packet_transferred`: `{ from_agent, to_agent, label }`
  - `artifact_ready`: `{ step_index, file_name, content }`
  - `qa_bug_detected`: `{ back_to, reason }`
  - `chat_message`: `{ sender, color, text, timestamp }`
  - `connection_test_result`: `{ agent_id, ok, message }`

---

## 6. Thiết kế tầng LLM đa Provider (`app/core/llm/`)

```python
from abc import ABC, abstractmethod

class LlmProvider(ABC):
    @abstractmethod
    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        max_tokens: int = 1200,
    ) -> str:
        ...
```

- **`openai_compat.py`:** dùng `httpx.AsyncClient` gọi `POST {base_url}/chat/completions`, phục vụ OpenAI, OpenRouter, **Ollama local** (`http://localhost:11434/v1`), **LM Studio** (`http://localhost:1234/v1`) và mọi API tương thích OpenAI.
- **`gemini.py`:** gọi `POST {base_url}/models/{model}:generateContent` với `systemInstruction` và `generationConfig`.
- **`anthropic.py`:** gọi `POST {base_url}/messages` với header `x-api-key` và `anthropic-version: 2023-06-01`.
- **`mock.py`:** sinh tài liệu Markdown/code mẫu offline để test luồng 7 bước không tốn token.
- **Độ tin cậy:** đặt timeout `45s`, retry tối đa 2 lần (exponential backoff) khi gặp HTTP `429`/`5xx`, bắt `httpx.HTTPError` gọn gàng để UI hiện rõ nguyên nhân lỗi.

---

## 7. State Machine Quy Trình 7 Bước & Vòng Lặp QA (`workflow.py`)

```text
[1. PRD (Atlas)]
      ↓
[2. UI/UX (Pixel)]
      ↓
[3. Kiến trúc & DB (Nova)]
      ↓
[4. Backend & API (Cipher)] ←──────┐
      ↓                            │ (QA báo bug, tối đa max_qa_loops = 2)
[5. Client App/Web (Lyra)]         │
      ↓                            │
[6. QA & Bảo mật (Vega)] ──────────┘
      ↓ (PASS)
[7. CI/CD & Deploy (Orion)] → [Hoàn tất & Xuất thư mục dự án]
```

- **Truyền ngữ cảnh (Context Chaining):** đầu ra `artifact` của bước trước được ghép vào prompt bước sau (giới hạn độ dài hoặc tóm tắt nhanh nếu vượt ngưỡng token).
- **Cổng duyệt tay (Human-in-the-loop):** khi `auto_mode=False`, coroutine `workflow.py` chờ `asyncio.Future` (chứa quyết định `approve` hoặc `rework(note)`) được giải phóng khi người dùng bấm nút trên UI.
- **Hủy chạy an toàn:** giữ `asyncio.Task` hiện tại và hỗ trợ `task.cancel()` khi người dùng bấm **Dừng / Hủy**.

---

## 8. Lưu trữ & Bảo mật (`storage.py`)

- **SQLite (`aiosqlite`):** 4 bảng chính:
  - `projects (id, name, project_type, status, created_at)`
  - `artifacts (id, project_id, step_key, file_name, content, created_at)`
  - `chat_logs (id, project_id, sender, color, text, created_at)`
  - `agent_configs (agent_id PRIMARY KEY, provider, base_url, model, temperature, max_tokens, system_prompt)`
- **OS Keyring (`keyring`):** lưu API Key theo service `"agent-office-py"` và key `"api_key_{agent_id}"`:
  - `keyring.set_password("agent-office-py", f"api_key_{agent_id}", api_key)`
  - `keyring.get_password("agent-office-py", f"api_key_{agent_id}")`
- **Quy tắc bắt buộc:** không bao giờ ghi API Key dạng plain text vào SQLite hay file JSON export.

---

## 9. Lộ trình triển khai 5 chặng (7–8 ngày làm việc)

- [ ] **Chặng 1 — Khởi tạo dự án & `models.py` (Ngày 1)**
  - Tạo venv (`python -m venv .venv`), cài `requirements.txt`.
  - Viết `models.py`, `events.py` và unit test validate Pydantic (`pytest`).
  - **Nghiệm thu:** `pytest tests/test_models.py` pass 100%.
- [ ] **Chặng 2 — Tầng `storage.py` & `keyring` (Ngày 2)**
  - Khởi tạo schema `aiosqlite` và CRUD cho `agent_configs`, `projects`, `artifacts`.
  - Tích hợp `keyring` để lưu/đọc API Key theo từng `agent_id`.
  - **Nghiệm thu:** tắt mở lại server vẫn giữ config; kiểm tra file `.db` không chứa API Key.
- [ ] **Chặng 3 — Tầng `llm/` đa Provider (Ngày 3–4)**
  - Hoàn thiện `base.py`, `mock.py`, `openai_compat.py`, `gemini.py`, `anthropic.py`.
  - Viết hàm `test_connection(agent_id)` có timeout + retry.
  - **Nghiệm thu:** `pytest tests/test_llm_mock.py` pass và test thành công ít nhất 1 provider thật hoặc Ollama local.
- [ ] **Chặng 4 — `workflow.py` State Machine 7 bước (Ngày 5–6)**
  - Triển khai pipeline 7 bước, nối artifact, vòng lặp QA (`max_qa_loops=2`) và cổng duyệt tay (`asyncio.Future`).
  - **Nghiệm thu:** chạy script CLI end-to-end từ PRD → Deploy YAML, xác nhận event phát ra đủ thứ tự.
- [ ] **Chặng 5 — Kết nối FastAPI/WebSocket + UI 2.5D & Đóng gói (Ngày 7–8)**
  - Serve `ui/agent_office.html` bằng FastAPI, gắn WebSocket `/ws` tại `ws_bridge.py`.
  - Trong HTML, khi có server Python thì gửi command qua `/ws` thay vì `fetch` trực tiếp (dùng được cả model local không lỗi CORS).
  - Thêm `exporter.py` xuất 7 artifact ra thư mục dự án thật.
  - Tùy chọn đóng gói `.exe` bằng `pyinstaller` nếu muốn chia sẻ không cần cài Python.
  - **Nghiệm thu:** mở trình duyệt `http://127.0.0.1:8000`, cấu hình API riêng từng agent và chạy trọn vẹn 1 dự án mẫu.

---

## 10. Checklist kỹ thuật trước khi sử dụng thực tế

- Chạy toàn bộ gọi LLM và ghi DB bằng `async/await` để không làm đơ WebSocket/UI.
- Đặt `max_tokens` và `max_qa_loops` rõ ràng để tránh lặp vô hạn gây tốn chi phí API.
- Khi xuất JSON cấu hình chia sẻ cho team, tự động lọc bỏ API Key.
- Dùng `try/finally` đóng `httpx.AsyncClient` sạch sẽ khi tắt server (`FastAPI lifespan`).

---

## 11. Thông báo qua Telegram bằng cuộc gọi (Voice Call) khi hoàn tất

Do **Telegram Bot API chính thức không hỗ trợ khởi tạo cuộc gọi thoại 1-1** từ bot token, hệ thống sử dụng kết hợp an toàn và nhẹ nhất:

1. **Gọi thoại Telegram qua CallMeBot API (`notifier.py`):**
   - Dùng `httpx.AsyncClient` gọi bất đồng bộ `GET https://api.callmebot.com/start.php` với `user` (`@username` hoặc SĐT), `text` (tối đa 256 ký tự, đọc bằng TTS), `lang` (vd `vi-VN-Standard-A` hoặc `en-GB-Standard-B`), `rpt=2`.
   - Kích hoạt tự động khi `workflow.py` phát sự kiện `run_finished` (hoàn tất 7 bước) hoặc tùy chọn khi dừng ở cổng duyệt tay (`waiting_approval`).
   - Người dùng cần kích hoạt 1 lần với `@CallMeBot_txtbot` trên Telegram để cấp quyền nhận cuộc gọi.
2. **Gửi tóm tắt chi tiết qua Telegram Bot API (tùy chọn bổ sung):**
   - Song song với cuộc gọi, gọi `POST https://api.telegram.org/bot{token}/sendMessage` gửi danh sách 7 artifact đã xuất và trạng thái QA.
3. **Bảo mật:** `callmebot_user` và `telegram_bot_token` được lưu trong `keyring` (cùng cơ chế với LLM API Key), không ghi plain text vào SQLite.

---

## 12. Kiến trúc & Skill/Plugin tham khảo từ GitHub

Qua tìm kiếm trên GitHub các dự án **2.5D Multi-Agent Office (Python + FastAPI + WebSocket)**, kế hoạch áp dụng các mẫu thiết kế đã được kiểm chứng sau:

| Dự án GitHub | Điểm mạnh áp dụng vào `agent-office-py` |
| --- | --- |
| `aqkprogrammer/ai-software-factory` | Mô hình FastAPI + WebSocket đẩy event realtime cho sàn Isometric thực thi luồng `plan → code → test → fix → review`. |
| `weixijia/mas-office` | Bổ sung **"Needs You" Inbox** trên UI để gom các bước đang chờ duyệt tay (`waiting_approval`) hoặc QA báo lỗi cần người dùng quyết định. |
| `bilkamal/agentorium` | Cấu trúc Supervisor/Worker tách biệt hoàn toàn engine điều phối khỏi tầng hiển thị Isometric. |
| `lzhzzzzwill/dsh-napoli` | Trạng thái nhân vật sinh động trên canvas (đang gõ code, đang review, hoặc di chuyển ra khu vực nghỉ/bàn họp khi `idle`). |

### Áp dụng Skill & Plugin theo vai trò (`app/core/skills.py`)
- Mỗi agent được gắn danh sách **Skill Presets** (có thể bật/tắt trong cấu hình agent):
  - **Atlas (PM):** `prd-template`, `user-story-mapper`
  - **Pixel (UX):** `design-tokens`, `a11y-wcag-checklist`
  - **Nova (Architect):** `openapi-schema`, `erd-mermaid`
  - **Cipher (Backend):** `rest-auth-jwt`, `rate-limit-security`
  - **Lyra (Frontend):** `responsive-ui`, `state-management`
  - **Vega (QA):** `owasp-top10-audit`, `e2e-test-matrix`
  - **Orion (DevOps):** `docker-multistage`, `github-actions-ci`
- Hỗ trợ tích hợp **GitHub Plugin / `gh` CLI** ở bước cuối (Orion) để tạo repo hoặc mở Pull Request nếu người dùng bật tùy chọn đẩy code lên GitHub.
