# BFA Gateway (IRC-A Protocol Gateway Server)

> Standalone semantic registry, capability broker, and PASETO token minter for autonomous agents and FastMCP tool servers.

## 1. Overview

The **BFA Gateway** is a domain-agnostic capability directory and token broker. It maintains a FAISS vector index of registered agent and tool metadata (descriptions, tags, examples) to resolve natural-language queries to the appropriate capability and mint short-lived cryptographically signed **Delegated Execution Tokens (DET)**.

### Features
- **Semantic Discovery**: FAISS vector search with L2 distance to confidence score mapping.
- **Asymmetric Handshake**: Ed25519 challenge-response dynamic registration (`POST /register/init`, `POST /register/verify`).
- **Token Minting**: PASETO v4.public token minting (`POST /discover`, `POST /mint`).
- **Per-Tool / Per-Capability Channel Masking**: Fine-grained ACLs allowing mixed MCP servers and `/register` payloads to restrict individual tools to private channels (`channels` / `annotations.channels`).
- **Native Web Console & Observability**: Built-in HTML Web Console served directly at `http://localhost:8000/` featuring live connected A2A Agents, FastMCP Tool Servers, System Trace Logs (`/gateway-logs`), and Token Usage metrics.
- **Persistence**: Supports local JSON persistence (`bfa_registry_db.json`) and AWS DynamoDB with optimistic locking.
- **Deployment**: Single container (`Dockerfile`), `docker-compose.yml`, Terraform GCP Cloud Run, and Serverless AWS Lambda (Mangum adapter).

## 2. Quickstart

### Run Gateway Server

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
bfa-gateway
```
Access the native **IRC-A Gateway Web Console** by opening `http://localhost:8000/` in your browser.

### Run with Docker

```bash
docker build -t sandrog77/bfa-gateway:latest .
docker run -p 8000:8000 sandrog77/bfa-gateway:latest
```

## 3. Per-Tool / Per-Capability Channel Masking (ACLs)

Individual MCP tools (`GET /tools`) and capabilities registered via `POST /register` may declare an explicit `channels` list (top-level or under `annotations.channels`):

- Tools **without** per-tool `channels` inherit the parent MCP server's `channels` parameter (`IRCA_CHANNELS`).
- Tools **with** per-tool `channels` (e.g., `["#management", "#employee"]`) are visible and authorizable **only** to callers sharing at least one normalized channel (case-insensitive, leading `#` ignored).
- Callers holding only `#public` cannot discover (directed or semantic) or mint DETs for private capabilities.

## 4. License

AGPLv3 / Dual Commercial License. Copyright (c) 2026 Sandro G.
