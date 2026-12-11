# Agentic Chatbot

[Live Project](https://agentic-chatbot-f22s.onrender.com/)

A lightweight AI chatbot built with FastAPI, LangGraph, Groq, and Tavily. The app supports streamed responses, web search when needed, and persistent chat history stored in SQLite.

## Features

- FastAPI backend with a simple browser-based chat UI
- LangGraph orchestration for model/tool loops
- Groq-hosted openai/gpt-oss-120b integration for higher-quality chat generation
- Cloudflare Workers AI image generation with inline, SQLite-backed chat history
- Image prompts default to detailed photorealism while preserving explicitly requested styles
- Dynamic current date and time in India Standard Time (Asia/Kolkata)
- Tavily-powered web search for live information
- Conversation-scoped RAG for PDF, Word, Excel, and UTF-8 text uploads
- Local SQLite full-text retrieval; only relevant excerpts are sent to the configured model with a chat request
- Server-sent events (SSE) for streaming tokens to the frontend
- SQLite-backed conversations and message history
- Copy, edit-and-resend, and regenerate actions on messages
- Anonymous browser session tracking with cookies
- Health check and REST endpoints for conversation management

## Tech Stack

- Python 3.12
- FastAPI
- Jinja2 + HTML/CSS/JavaScript
- LangChain + LangGraph
- Groq
- Tavily Search
- SQLAlchemy + SQLite
- SQLite FTS5
- Uvicorn

## Project Structure

- `src/agentic_chatbot/app.py` — FastAPI app, API routes, SSE response streaming, session handling
- `src/agentic_chatbot/agent.py` — LangGraph workflow and streaming logic for Groq responses
- `src/agentic_chatbot/tools.py` — current date/time and external web search tools
- `src/agentic_chatbot/image_generation.py` — Cloudflare image generation and response-local image capture
- `src/agentic_chatbot/documents.py` — document extraction, chunking, and per-chat retrieval
- `src/agentic_chatbot/database.py` — SQLite conversation persistence and message storage
- `src/agentic_chatbot/templates/` — frontend HTML templates
- `src/agentic_chatbot/static/` — CSS and JavaScript for the chat UI
- `uploads/`, `data/`, `chroma_db/` — local app data directories

## Architecture

The current flow is intentionally simple and effective:

1. User sends a message from the web UI.
2. The FastAPI app stores the user message in SQLite.
3. The LangGraph agent calls the configured Groq model with recent conversation history.
4. For current date/time questions or time-sensitive searches, the agent fetches the current IST date/time dynamically.
5. If the model decides a live fact is needed, it invokes the Tavily search tool.
6. Relevant excerpts from documents attached to the current chat are added to the model context.
7. When requested, the image-generation tool stores image bytes separately from model messages; only a short tool confirmation is sent back to the LLM.
8. Tool results and document excerpts are fed back into the agent for a final answer.
9. The assistant response and image references are streamed back to the browser with SSE.

Attach PDF, DOCX, XLSX, XLS, or UTF-8 TXT files using the paperclip button in the chat composer. Each file is limited to 10 MB, and files are indexed only for the conversation where they are attached. Retrieval uses SQLite FTS5 and does not require an external embedding service. Scanned PDFs need OCR before upload.

## Local Setup

### 1. Clone the repository

```bash
git clone https://github.com/geetanshukushwaha/Agentic-Chatbot.git
cd Agentic-Chatbot
```

### 2. Create and activate a virtual environment

Make sure Python 3.12 and `uv` are installed.

```bash
uv venv --python 3.12
```

Activate it:

Windows:

```powershell
.venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
source .venv/bin/activate
```

### 3. Install dependencies

```bash
uv sync
```

### 4. Configure environment variables

Copy `.env.example` to `.env` in the project root and fill in the required keys:

```env
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b
TAVILY_API_KEY=your_tavily_key

# Optional, for image generation
CLOUDFLARE_ACCOUNT_ID=your_cloudflare_account_id
CLOUDFLARE_API_TOKEN=your_cloudflare_api_token

# Optional, for LangSmith tracing
LANGSMITH_API_KEY=your_langsmith_key
LANGSMITH_TRACING=true
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_PROJECT=agentic-chatbot

# Optional; defaults to ./data relative to the working directory
AGENTIC_CHATBOT_DATA_DIR=./data
```

> `GROQ_API_KEY` is required for Groq access and `TAVILY_API_KEY` for live web search.
> Set both Cloudflare variables to enable image generation. Generated image bytes are stored in the chat database, not in local image files, and are excluded from later LLM conversation history.
> Keep `.env.example` synchronized with any environment-variable additions or changes.

### 5. Run the app

```bash
uv run agentic-chatbot
```

Open the app in your browser:

```text
http://localhost:8000
```

## API Overview

The application exposes a few simple endpoints:

- `GET /` — homepage UI
- `GET /health` — app health check
- `GET /api/conversations` — list conversations for the current visitor
- `POST /api/conversations` — create a new chat conversation
- `GET /api/conversations/{conversation_id}` — fetch conversation history
- `POST /api/conversations/{conversation_id}/messages` — send a message and stream the response
- `POST /api/conversations/{conversation_id}/messages/{message_id}/edit` — edit a user message, truncate later history, and stream a replacement response
- `POST /api/conversations/{conversation_id}/messages/{message_id}/regenerate` — remove an assistant reply and later history, then stream a new reply
- `GET /api/conversations/{conversation_id}/documents` — list documents attached to a conversation
- `POST /api/conversations/{conversation_id}/documents` — upload and index conversation documents (`multipart/form-data`, repeated `files` fields)
- `DELETE /api/conversations/{conversation_id}/documents/{document_id}` — remove an attached document and its indexed chunks

## Current Status

This project is in active development and already includes the core workflow needed for a working chat assistant:

- chat history persistence
- agentic model/tool orchestration
- web search enablement
- streaming chat responses
- local browser-based frontend

Planned improvements include richer memory, more modular service boundaries, stronger RAG features, and more production-oriented reliability improvements.

---

Built with Python, FastAPI, LangChain, and LangGraph.
