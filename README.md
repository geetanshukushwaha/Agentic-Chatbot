# Agentic Chatbot

A browser-based AI chatbot built with FastAPI, LangGraph, Groq, and SQLite. It streams assistant responses, can search the web and retrieve information from documents, and can generate images with Cloudflare Workers AI.

[Open the live demo](https://agentic-chatbot-f22s.onrender.com/)

## Features

- **Streaming conversations:** responses are streamed to the browser using Server-Sent Events (SSE).
- **Groq chat model:** uses `openai/gpt-oss-120b` by default; override it with `GROQ_MODEL`.
- **Agent tools:** fetches the current date and time in India Standard Time, searches the live web with Tavily, and generates images when requested.
- **Image generation:** uses Cloudflare Workers AI `@cf/black-forest-labs/flux-1-schnell`. Prompts default to detailed photorealism while preserving a style explicitly requested by the user.
- **Persistent image history:** generated image bytes are stored in SQLite, not as image files. The chat history contains image references and assistant text; image bytes are not sent back to the LLM on later turns.
- **Document Q&A:** attach PDF, DOCX, XLSX, XLS, or TXT files to a conversation. Text is indexed with SQLite FTS5, and relevant excerpts are provided to the model when useful.
- **Message actions:** copy messages, edit and resend a user message, or regenerate an assistant response. Later messages are removed when a message is edited or regenerated.
- **Conversation history:** conversations, messages, generated images, and document indexes are stored in SQLite.
- **Anonymous browser sessions:** a cookie associates conversations with a browser; there is no user account or sign-in system.
- **Responsive browser UI:** supports mobile and desktop layouts, Markdown responses, document management, and chat export.

## Technology

- Python 3.12+
- FastAPI, Uvicorn, and Jinja2
- LangChain and LangGraph
- Groq for chat completions
- Tavily for web search
- Cloudflare Workers AI for image generation
- LangSmith for optional observability and tracing
- `uv` for dependency and environment management
- SQLAlchemy and SQLite (including FTS5)
- Vanilla JavaScript, HTML, and CSS

## How it works

1. The browser sends a message to the FastAPI app. The app associates the request with the visitor's anonymous cookie and stores the user message in SQLite.
2. The app builds model context from recent text messages and, when relevant, matching excerpts from documents indexed for that conversation.
3. LangGraph sends the context to the configured Groq model and runs tools selected by the model. The date/time tool uses `Asia/Kolkata`; the web-search tool uses Tavily.
4. When image generation is requested, the tool sends a detailed prompt to Cloudflare Workers AI. Image data is kept outside the LLM message history, then stored with the assistant response in SQLite.
5. SSE streams text, status updates, and image references to the browser. The browser retrieves each image through a conversation-scoped endpoint.

## Requirements

- Python 3.12 or newer
- [`uv`](https://docs.astral.sh/uv/)
- A Groq API key to use chat
- A Tavily API key to enable web search
- A Cloudflare account ID and API token with access to Workers AI to enable image generation

Tavily and Cloudflare credentials are only needed for their respective optional tools. LangSmith credentials are optional and used for tracing.

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/geetanshukushwaha/Agentic-Chatbot.git
cd Agentic-Chatbot
```

### 2. Create the virtual environment and install dependencies

```bash
uv venv --python 3.12
uv sync
```

Activate the environment if you want to run commands without the `uv run` prefix:

**Windows PowerShell**

```powershell
.venv\Scripts\Activate.ps1
```

**Linux or macOS**

```bash
source .venv/bin/activate
```

### 3. Configure environment variables

Copy `.env.example` to `.env` in the repository root.

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

**Linux or macOS**

```bash
cp .env.example .env
```

Edit `.env` and replace the placeholders:

| Variable | Required | Purpose |
|---|---|---|
| `GROQ_API_KEY` | Yes | Authenticates chat requests to Groq. |
| `GROQ_MODEL` | No | Chat model name; defaults to `openai/gpt-oss-120b`. |
| `TAVILY_API_KEY` | For web search | Authenticates live web searches. |
| `CLOUDFLARE_ACCOUNT_ID` | For image generation | Selects the Cloudflare account used by Workers AI. |
| `CLOUDFLARE_API_TOKEN` | For image generation | Authenticates Workers AI requests. Configure both Cloudflare variables to enable image generation. |
| `AGENTIC_CHATBOT_DATA_DIR` | No | SQLite data directory; defaults to `./data` relative to the process working directory. |
| `LANGSMITH_TRACING` | No | Enables or disables LangSmith tracing. |
| `LANGSMITH_ENDPOINT` | No | LangSmith API endpoint. |
| `LANGSMITH_API_KEY` | For LangSmith | Authenticates tracing requests. |
| `LANGSMITH_PROJECT` | No | LangSmith project name. |

Keep `.env` private; it contains secrets and is excluded from version control. Update `.env.example` whenever environment-variable requirements change, and include placeholder values only.

### 4. Run the application

From the repository root:

```bash
uv run agentic-chatbot
```

The development server starts at <http://127.0.0.1:8000>. Open that address in a browser. The console entry point binds to localhost and enables reload for development.

## Using the app

### Chat

Enter a message and press **Send**. The assistant streams its reply. The app keeps the latest 16 messages in model context. You can copy any user or assistant message; edit a user message and resend it; or regenerate an assistant response. Editing or regenerating truncates subsequent messages from both the UI and stored history.

### Web search and date/time

The agent can use Tavily for live information. It uses the date/time tool for current-date or time-sensitive questions; the returned time is in `Asia/Kolkata` (IST). Web search requires `TAVILY_API_KEY`.

### Image generation

Ask the assistant to create or generate an image. With Cloudflare credentials configured, the assistant uses `@cf/black-forest-labs/flux-1-schnell`. Prompts default to detailed, photorealistic output unless you request another style.

Image bytes are stored in the SQLite database and served through a visitor-checked endpoint. They are not written to an image directory or included in subsequent LLM conversation history. Each generated image is limited to 10 MB.

### Document Q&A

Use the paperclip button to attach PDF, DOCX, XLSX, XLS, or UTF-8 TXT files. Uploads are scoped to the current conversation and indexed locally with SQLite FTS5; no embedding service is used. Up to five files can be uploaded in one request, each up to 10 MB, with a combined request limit of 25 MB. Only relevant retrieved text excerpts are added to the model context.

Scanned/image-only PDFs need OCR before upload. Unsupported, encrypted, or unreadable files cannot be indexed. Removing a document deletes its index from that conversation.

## API

All conversation endpoints are scoped to the anonymous visitor cookie. Send messages and edit messages with a JSON body such as `{"message":"Hello"}`. Chat endpoints return `text/event-stream`; events include streamed text, status, image references, completion, or an error.

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Serve the chat interface. |
| `GET` | `/health` | Return the application health status. |
| `GET` | `/api/conversations` | List the visitor's conversations. |
| `POST` | `/api/conversations` | Create or reuse an empty conversation. |
| `GET` | `/api/conversations/{conversation_id}` | Get conversation and message history, including image references. |
| `DELETE` | `/api/conversations/{conversation_id}` | Delete a conversation and its associated data. |
| `POST` | `/api/conversations/{conversation_id}/messages` | Save a user message and stream the assistant response. |
| `POST` | `/api/conversations/{conversation_id}/messages/{message_id}/edit` | Edit a user message, remove later history, and stream a replacement response. |
| `POST` | `/api/conversations/{conversation_id}/messages/{message_id}/regenerate` | Remove an assistant response and later history, then regenerate it. |
| `GET` | `/api/conversations/{conversation_id}/images/{image_id}` | Retrieve a generated image belonging to the visitor's conversation. |
| `GET` | `/api/conversations/{conversation_id}/documents` | List documents indexed for a conversation. |
| `POST` | `/api/conversations/{conversation_id}/documents` | Upload documents as multipart form fields named `files`. |
| `DELETE` | `/api/conversations/{conversation_id}/documents/{document_id}` | Remove a document and its indexed chunks. |

## Project layout

```text
src/agentic_chatbot/
├── app.py                 # FastAPI routes, chat streaming, visitor sessions
├── agent.py               # LangGraph workflow and model-facing instructions
├── tools.py               # Date/time, web search, and image-generation tools
├── image_generation.py    # Cloudflare REST client and response-local image capture
├── documents.py           # Document extraction, indexing, and retrieval
├── database.py            # SQLite models and persistence helpers
├── templates/
│   └── index.html         # Chat page
└── static/
    ├── app.js             # Browser interactions and SSE handling
    └── styles.css         # Responsive UI styles
```

The default SQLite database is `data/chatbot.db`. Set `AGENTIC_CHATBOT_DATA_DIR` to use another directory. Conversation records, messages, generated image BLOBs, and document indexes are stored in SQLite; uploaded document contents are extracted and indexed rather than kept as uploaded files.

## Troubleshooting

- **Missing Groq key:** check that `GROQ_API_KEY` is set in the repository-root `.env`, then restart the app.
- **Image-generation credentials error:** set both `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` in `.env`, confirm the token can access Workers AI, and restart the server so it reloads its environment.
- **Web search unavailable:** configure `TAVILY_API_KEY`.
- **Changes to `.env` are not picked up:** restart the running server after changing environment variables.
- **Document upload rejected:** check the file type, per-file 10 MB limit, five-file limit, and 25 MB combined limit. Scanned PDFs require OCR.

## License

This project is distributed under the MIT License. See [LICENSE](./LICENSE).
