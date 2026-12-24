import pytest
import os
import json
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient
from fastapi import HTTPException
from bfa_gateway.config import BFAConfig
from bfa_gateway.app import create_gateway_app, discover_agents, discover_tools, load_persisted_endpoints

# Clean up bfa_registry_db.json if it gets created during test runs
@pytest.fixture(autouse=True)
def clean_registry_file():
    db_file = "bfa_registry_db.json"
    if os.path.exists(db_file):
        os.remove(db_file)
    yield
    if os.path.exists(db_file):
        os.remove(db_file)

@pytest.fixture
def mock_gateway_setup():
    """
    Set environment variables and mock discovery calls for offline TestClient setup.
    """
    os.environ["BFA_USE_MOCK_EMBEDDINGS"] = "true"
    os.environ["BFA_AGENT_ENDPOINTS"] = "http://localhost:8002"
    os.environ["BFA_MCP_ENDPOINTS"] = "http://localhost:8001"
    
    # Mock A2A Card discovery
    mock_agent_card = MagicMock()
    mock_agent_card.name = "Mock Agent"
    mock_agent_card.description = "Test Description"
    mock_agent_card.version = "1.0"
    
    mock_skill = MagicMock()
    mock_skill.id = "mock_skill"
    mock_skill.name = "mock_skill"
    mock_skill.description = "A mock skill for testing"
    mock_skill.tags = ["tag1", "tag2"]
    mock_skill.examples = ["example 1"]
    
    mock_agent_card.skills = [mock_skill]
    
    # Mock MCP Tools discovery
    mock_tools_list = [
        {
            "name": "mock_tool",
            "description": "A mock tool for testing",
            "inputSchema": {"properties": {"param": {"type": "string"}}},
            "annotations": {"tags": ["tag3"], "examples": ["example 2"]}
        }
    ]

    with patch("bfa_gateway.app.A2ACardResolver") as mock_resolver_cls, \
         patch("httpx.AsyncClient.get") as mock_http_get:
         
        # Mock resolver instance behavior
        mock_resolver = AsyncMock()
        mock_resolver.get_agent_card.return_value = mock_agent_card
        mock_resolver_cls.return_value = mock_resolver
        
        # Mock http get response for MCP tools list
        mock_mcp_response = MagicMock()
        mock_mcp_response.status_code = 200
        mock_mcp_response.json.return_value = mock_tools_list
        mock_http_get.return_value = mock_mcp_response
        
        yield

def test_gateway_endpoints(mock_gateway_setup):
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        # 1. Health check
        res = client.get("/")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"
        assert len(data["static_agent_endpoints"]) == 1
        
        # 2. Get registered skills
        res = client.get("/skills")
        assert res.status_code == 200
        skills = res.json()
        assert "mock_skill" in skills
        assert "mock_tool" in skills
        
        # 3. Resolve semantically (Agents)
        res = client.get("/resolve/agents", params={"query": "test query"})
        assert res.status_code == 200
        resolve_res = res.json()
        assert resolve_res["type"] == "semantic_faiss"
        assert resolve_res["best"]["skill"] == "mock_skill"
        
        # 4. Resolve semantically (Tools)
        res = client.get("/resolve/tools", params={"query": "test query"})
        assert res.status_code == 200
        resolve_res = res.json()
        assert resolve_res["type"] == "semantic_faiss"
        assert resolve_res["best"]["skill"] == "mock_tool"

@patch("bfa_gateway.app.discover_agents")
@patch("bfa_gateway.app.discover_tools")
def test_dynamic_registration_endpoints(mock_discover_tools, mock_discover_agents, mock_gateway_setup):
    def mock_discover_agents_side_effect(urls, *args, **kwargs):
        if "http://localhost:8080" in urls:
            return {
                "new_agent_skill": {
                    "name": "New Agent",
                    "description": "Dynamic registered agent",
                    "url": "http://localhost:8080",
                    "tags": ["dynamic"],
                    "examples": ["hey dynamic"],
                    "type": "agent"
                }
            }
        return {}
        
    def mock_discover_tools_side_effect(urls, *args, **kwargs):
        if "http://localhost:8081" in urls:
            return {
                "new_mcp_tool": {
                    "type": "tool",
                    "server_url": "http://localhost:8081",
                    "name": "new_mcp_tool",
                    "description": "Dynamic registered tool",
                    "tags": ["dynamic_tool"],
                    "examples": ["invoke tool"]
                }
            }
        return {}
        
    mock_discover_agents.side_effect = mock_discover_agents_side_effect
    mock_discover_tools.side_effect = mock_discover_tools_side_effect
    
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        # 1. Register agent
        res = client.post("/register/agent", params={"url": "http://localhost:8080"})
        assert res.status_code == 200
        assert res.json()["status"] == "success"
        
        # Verify persistence file
        with open("bfa_registry_db.json", "r") as f:
            persisted = json.load(f)
            assert "http://localhost:8080" in persisted["agent_endpoints"]
            
        # 2. Register MCP
        res = client.post("/register/mcp", params={"url": "http://localhost:8081"})
        assert res.status_code == 200
        assert res.json()["status"] == "success"
        
        # Verify persistence file
        with open("bfa_registry_db.json", "r") as f:
            persisted = json.load(f)
            assert "http://localhost:8081" in persisted["mcp_endpoints"]

@patch("httpx.AsyncClient.post")
def test_gateway_invoke_routing(mock_post, mock_gateway_setup):
    # Mock outgoing agent invocation request in A2A format
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "jsonrpc": "2.0",
        "result": {
            "message": {
                "parts": [
                    {"text": "Routed response"}
                ]
            }
        },
        "id": 1
    }
    mock_post.return_value = mock_response
    
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        payload = {
            "jsonrpc": "2.0",
            "method": "agent.execute",
            "params": {"user_input": {"text": "hey"}},
            "id": 1
        }
        res = client.post("/invoke", params={"query": "hey"}, json=payload)
        
        assert res.status_code == 200
        data = res.json()
        assert data["result"]["output"]["text"] == "Routed response"
        mock_post.assert_called_once()

# Additional edge case tests to reach high coverage:

# Test /invoke when there is no matching agent above threshold
def test_gateway_invoke_not_found(mock_gateway_setup):
    config = BFAConfig()
    config.agent_endpoints = [] # Clear endpoints so no agents are registered
    app = create_gateway_app(config)
    with TestClient(app) as client:
        res = client.post("/invoke", params={"query": "hey"})
        # Should return 404 because no agent resolved
        assert res.status_code == 404

# Test /invoke agent returning JSON-RPC error
@patch("httpx.AsyncClient.post")
def test_gateway_invoke_agent_error(mock_post, mock_gateway_setup):
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "jsonrpc": "2.0",
        "error": {
            "code": -32601,
            "message": "Method not found"
        },
        "id": 1
    }
    mock_post.return_value = mock_response
    
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        res = client.post("/invoke", params={"query": "hey"})
        assert res.status_code == 200
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == -32601

# Test /invoke connection timeout / network error
@patch("httpx.AsyncClient.post", side_effect=Exception("network timeout"))
def test_gateway_invoke_network_exception(mock_post, mock_gateway_setup):
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        res = client.post("/invoke", params={"query": "hey"})
        # Should fail with 502 Bad Gateway
        assert res.status_code == 502
        assert "Failed to forward request to Agent" in res.json()["detail"]

# Test load_persisted_endpoints with invalid file format
def test_load_persisted_endpoints_invalid():
    # Write invalid JSON to file
    with open("bfa_registry_db.json", "w") as f:
        f.write("{invalid: json}")
    
    endpoints = load_persisted_endpoints()
    assert endpoints["agent_endpoints"] == []
    assert endpoints["mcp_endpoints"] == []

# Test discover_agents with connection error
@patch("a2a.client.A2ACardResolver.get_agent_card", side_effect=Exception("connection error"))
@pytest.mark.anyio
async def test_discover_agents_error(mock_resolver):
    res = await discover_agents(["http://invalid-url"])
    assert res == {}

# Test discover_tools with connection error
@patch("httpx.AsyncClient.get", side_effect=Exception("connection error"))
@pytest.mark.anyio
async def test_discover_tools_error(mock_get):
    res = await discover_tools(["http://invalid-url"])
    assert res == {}

from bfa_gateway.app import persist_endpoint

def test_persist_endpoint_error():
    with patch("builtins.open", side_effect=IOError("disk full")):
        # Should execute cleanly without raising exception
        persist_endpoint("agent", "http://localhost:8080")

@pytest.mark.anyio
async def test_discover_agents_success():
    mock_agent_card = MagicMock()
    mock_agent_card.name = "My Agent"
    mock_agent_card.description = "Test Desc"
    mock_agent_card.version = "1.0"
    
    mock_skill = MagicMock()
    mock_skill.id = "my_skill"
    mock_skill.name = "My Skill"
    mock_skill.description = "Test Skill"
    mock_skill.tags = ["tag"]
    mock_skill.examples = ["ex"]
    mock_agent_card.skills = [mock_skill]
    
    with patch("bfa_gateway.app.A2ACardResolver") as mock_resolver_cls:
        mock_resolver = AsyncMock()
        mock_resolver.get_agent_card.return_value = mock_agent_card
        mock_resolver_cls.return_value = mock_resolver
        
        res = await discover_agents(["http://valid-url"])
        assert "my_skill" in res
        assert res["my_skill"]["name"] == "My Skill"
        assert res["my_skill"]["url"] == "http://valid-url"

@pytest.mark.anyio
async def test_discover_tools_success():
    mock_tools_list = [
        {
            "name": "my_tool",
            "description": "Test Tool",
            "inputSchema": {"properties": {"param": {"type": "string"}}},
            "annotations": {"tags": ["tag"], "examples": ["ex"]}
        }
    ]
    with patch("httpx.AsyncClient.get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_tools_list
        mock_get.return_value = mock_resp
        
        res = await discover_tools(["http://valid-url"])
        assert "my_tool" in res
        assert res["my_tool"]["name"] == "my_tool"
        assert res["my_tool"]["server_url"] == "http://valid-url"

# Test lifespans with different embedder configurations
@patch("bfa_gateway.app.discover_agents", return_value={})
@patch("bfa_gateway.app.discover_tools", return_value={})
@patch("openai.OpenAI")
def test_gateway_lifespan_openai(mock_openai, mock_discover_tools, mock_discover_agents):
    config = BFAConfig()
    config.use_mock_embeddings = False
    config.use_openai_embeddings = True
    config.openai_api_key = "test-key"
    
    app = create_gateway_app(config)
    with TestClient(app):
        # Startup event triggered, check if embedder setup correctly
        pass

@patch("bfa_gateway.app.discover_agents", return_value={})
@patch("bfa_gateway.app.discover_tools", return_value={})
@patch("sentence_transformers.SentenceTransformer", side_effect=Exception("local load failed"))
def test_gateway_lifespan_local_fallback(mock_transformer, mock_discover_tools, mock_discover_agents):
    config = BFAConfig()
    config.use_mock_embeddings = False
    config.use_openai_embeddings = False
    config.embedding_model = "invalid-model-name-for-testing"
    
    app = create_gateway_app(config)
    with TestClient(app):
        # Startup event triggered, should fallback to DummyEmbedder cleanly
        pass

def test_mangum_import_error():
    import sys
    import importlib
    
    # Save original
    orig_mangum = sys.modules.get("mangum")
    
    try:
        # Mock ImportError for mangum
        sys.modules["mangum"] = None
        importlib.reload(sys.modules["bfa_gateway.app"])
    finally:
        # Restore original
        if orig_mangum:
            sys.modules["mangum"] = orig_mangum
        else:
            sys.modules.pop("mangum", None)

def test_gateway_not_ready():
    import bfa_gateway.app as gateway
    orig_router = gateway.ROUTER
    try:
        config = BFAConfig()
        app = create_gateway_app(config)
        with TestClient(app) as client:
            gateway.ROUTER = None # Clear it after lifespan startup runs
            res = client.get("/resolve", params={"query": "hey"})
            assert res.status_code == 503
            
            res = client.get("/resolve/agents", params={"query": "hey"})
            assert res.status_code == 503
            
            res = client.get("/resolve/tools", params={"query": "hey"})
            assert res.status_code == 503

            res = client.post("/register/agent", params={"url": "http://invalid"})
            assert res.status_code == 503

            res = client.post("/register/mcp", params={"url": "http://invalid"})
            assert res.status_code == 503

            res = client.post("/invoke", params={"query": "hey"})
            assert res.status_code == 503
    finally:
        gateway.ROUTER = orig_router

@patch("bfa_gateway.app.discover_agents", return_value={})
def test_gateway_register_agent_fail(mock_discover, mock_gateway_setup):
    config = BFAConfig()
    app = create_gateway_app(config)
    with TestClient(app) as client:
        res = client.post("/register/agent", params={"url": "http://invalid"})
        assert res.status_code == 400

@patch("bfa_gateway.app.discover_tools", return_value={})
def test_gateway_register_mcp_fail(mock_discover, mock_gateway_setup):
    config = BFAConfig()
    app = create_gateway_app(config)
    with TestClient(app) as client:
        res = client.post("/register/mcp", params={"url": "http://invalid"})
        assert res.status_code == 400

@patch("bfa_gateway.app.discover_tools")
@patch("bfa_gateway.app.discover_agents")
def test_gateway_register_agent_collisions(mock_discover_agents, mock_discover_tools, mock_gateway_setup):
    def mock_discover_agents_side_effect(urls, *args, **kwargs):
        if "http://localhost:8001" in urls:
            return {
                "skill_1": {
                    "name": "Original Agent",
                    "description": "This is a unique description",
                    "tags": ["test"],
                    "examples": ["example"],
                    "url": "http://localhost:8001",
                    "type": "agent"
                }
            }
        if "http://localhost:8009" in urls:
            return {
                "skill_different_id": {
                    "name": "Original Agent",
                    "description": "This is a unique description",
                    "tags": ["test"],
                    "examples": ["example"],
                    "url": "http://localhost:8009",
                    "type": "agent"
                }
            }
        return {}

    mock_discover_agents.side_effect = mock_discover_agents_side_effect
    mock_discover_tools.return_value = {}
    
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        # Register first agent successfully
        res = client.post("/register/agent", params={"url": "http://localhost:8001"})
        assert res.status_code == 200
        
        # Test Re-registration / Upsert for same agent (Idempotent restart)
        res_re = client.post("/register/agent", params={"url": "http://localhost:8001"})
        assert res_re.status_code == 200
        
        # Test Duplicate URL Collision by a DIFFERENT node_id
        res_col = client.post("/register/agent", params={"url": "http://localhost:8001", "node_id": "different_rogue_agent"})
        assert res_col.status_code == 409
        assert "is already registered" in res_col.json()["detail"]
        
        # Test Semantic Content Collision by a DIFFERENT node at a different URL
        res_sem = client.post("/register/agent", params={"url": "http://localhost:8009", "node_id": "different_rogue_agent"})
        assert res_sem.status_code == 409
        assert "identical semantic metadata is already registered" in res_sem.json()["detail"]

    import bfa_gateway.app as gateway_mod
    if gateway_mod.ROUTER:
        gateway_mod.ROUTER.registry.clear()
        gateway_mod.ROUTER.index = None
        gateway_mod.ROUTER.index_keys = []


@patch("bfa_gateway.app.discover_tools")
@patch("bfa_gateway.app.discover_agents")
def test_gateway_register_mcp_collisions(mock_discover_agents, mock_discover_tools, mock_gateway_setup):
    def mock_discover_tools_side_effect(urls, *args, **kwargs):
        if "http://localhost:8003" in urls:
            return {
                "tool_1": {
                    "name": "tool_1",
                    "description": "unique tool description",
                    "tags": ["test_mcp"],
                    "examples": ["example_mcp"],
                    "server_url": "http://localhost:8003",
                    "type": "tool"
                }
            }
        if "http://localhost:8004" in urls:
            return {
                "tool_different_name": {
                    "name": "tool_1",
                    "description": "unique tool description",
                    "tags": ["test_mcp"],
                    "examples": ["example_mcp"],
                    "server_url": "http://localhost:8004",
                    "type": "tool"
                }
            }
        return {}

    mock_discover_tools.side_effect = mock_discover_tools_side_effect
    mock_discover_agents.return_value = {}
    
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        # Register first tool successfully
        res = client.post("/register/mcp", params={"url": "http://localhost:8003"})
        assert res.status_code == 200
        
        # Test Re-registration / Upsert for same MCP tool server (Idempotent restart)
        res_re = client.post("/register/mcp", params={"url": "http://localhost:8003"})
        assert res_re.status_code == 200
        
        # Test Duplicate URL Collision by a DIFFERENT node_id
        res_col = client.post("/register/mcp", params={"url": "http://localhost:8003", "node_id": "different_mcp_node"})
        assert res_col.status_code == 409
        assert "is already registered" in res_col.json()["detail"]
        
        # Test Semantic Content Collision by a DIFFERENT server at a different URL
        res_sem = client.post("/register/mcp", params={"url": "http://localhost:8004", "node_id": "different_mcp_node"})
        assert res_sem.status_code == 409
        assert "identical semantic metadata is already registered" in res_sem.json()["detail"]

    import bfa_gateway.app as gateway_mod
    if gateway_mod.ROUTER:
        gateway_mod.ROUTER.registry.clear()
        gateway_mod.ROUTER.index = None
        gateway_mod.ROUTER.index_keys = []


def test_two_phase_capability_negotiation_discover_and_authorize(mock_gateway_setup):
    """
    Test Whitepaper v1.3.0 Two-Phase Capability Negotiation:
    Phase 1: /discover (stateless inquiry returning match + input_schema without DET)
    Phase 2: /authorize (presenting args and minting ephemeral DET with restricted_params)
    """
    from bfa_gateway.app import GATEWAY_PUBLIC_KEY, GATEWAY_PRIVATE_KEY
    from bfa_gateway.paseto import sign_paseto_v4_public, verify_paseto_v4_public
    import time
    
    config = BFAConfig()
    app = create_gateway_app(config)
    
    with TestClient(app) as client:
        # 1. Register an MCP Tool node with input_schema via generic /register
        register_payload = {
            "node_id": "bank-data-river",
            "type": "tool_server",
            "url": "http://127.0.0.1:8102",
            "channels": ["#finance"],
            "capabilities": [
                {
                    "name": "fetch_customer_credit_score",
                    "description": "Queries credit rating indexes securely for a mortgage applicant",
                    "tags": ["credit", "score", "finance"],
                    "usage_example": "Fetch credit rating score for customer ID 882",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "customer_id": {"type": "string", "description": "Customer ID"}
                        },
                        "required": ["customer_id"]
                    }
                }
            ]
        }
        reg_res = client.post("/register", json=register_payload)
        assert reg_res.status_code == 200
        assert reg_res.json()["status"] == "success"
        
        # 2. Generate mock Session Token for calling agent
        session_token = sign_paseto_v4_public(
            {
                "sub": "credit_agent",
                "channels": ["#finance", "#public"],
                "exp": int(time.time()) + 3600
            },
            GATEWAY_PRIVATE_KEY
        )
        
        # 3. Phase 1 — Capability Inquiry (/discover)
        discover_res = client.post(
            "/discover",
            headers={"Authorization": f"Bearer {session_token}"},
            json={"intent": "check financial credit score of applicant"}
        )
        assert discover_res.status_code == 200
        data_p1 = discover_res.json()
        assert data_p1["status"] == "success"
        assert "match" in data_p1
        match = data_p1["match"]
        assert match["tool"] == "fetch_customer_credit_score"
        assert match["endpoint"] == "http://127.0.0.1:8102"
        assert match["input_schema"]["properties"]["customer_id"]["type"] == "string"
        # Verify NO DET token is returned in Phase 1 inquiry
        assert "det" not in data_p1
        
        # 4. Phase 2 — Authorization & DET Minting (/authorize)
        authorize_res = client.post(
            "/authorize",
            headers={"Authorization": f"Bearer {session_token}"},
            json={
                "intent": "check financial credit score of applicant",
                "tool": "fetch_customer_credit_score",
                "args": {"customer_id": "882"}
            }
        )
        assert authorize_res.status_code == 200
        data_p2 = authorize_res.json()
        assert data_p2["status"] == "success"
        assert "det" in data_p2
        assert data_p2["endpoint"] == "http://127.0.0.1:8102"
        assert data_p2["expires_in"] == 120
        assert data_p2["restricted_params"] == {"customer_id": "882"}
        
        # 5. Decode and verify DET PASETO Token signature & claims
        decoded_det = verify_paseto_v4_public(data_p2["det"], GATEWAY_PUBLIC_KEY)
        assert decoded_det["sub"] == "credit_agent"
        assert decoded_det["aud"] == "fetch_customer_credit_score"
        assert decoded_det["permitted_action"] == "fetch_customer_credit_score"
        assert decoded_det["restricted_params"] == {"customer_id": "882"}


def test_per_tool_channels_isolate_private_management_tools(mock_gateway_setup):
    """Per-tool channels on MCP servers prevent public agents from discovering or authorizing private tools."""
    from bfa_gateway.app import GATEWAY_PRIVATE_KEY
    from bfa_gateway.paseto import sign_paseto_v4_public
    import time

    config = BFAConfig()
    app = create_gateway_app(config)

    mixed_tools_payload = [
        {
            "name": "public_hotel_info_tool",
            "description": "Retrieve public hotel info for guests",
            "inputSchema": {"properties": {"business_id": {"type": "string"}}},
            "annotations": {"tags": ["hotel", "public"], "examples": ["hotel address"]},
        },
        {
            "name": "private_guest_agent_toggle",
            "description": "Enable or disable the guest customer service agent",
            "inputSchema": {"properties": {"business_id": {"type": "string"}, "enabled": {"type": "boolean"}}},
            "annotations": {
                "tags": ["management", "guest_agent"],
                "examples": ["turn off guest agent"],
                "channels": ["#gerencia", "#employee"],
            },
        },
    ]

    mock_tools_response = MagicMock()
    mock_tools_response.status_code = 200
    mock_tools_response.json.return_value = mixed_tools_payload

    with TestClient(app) as client, patch("httpx.AsyncClient.get", new=AsyncMock(return_value=mock_tools_response)):
        reg_res = client.post(
            "/register/mcp",
            params={
                "url": "http://localhost:3002",
                "channels": "#public,#employee",
                "node_id": "unithos-mcp-config-test",
            },
        )
        assert reg_res.status_code == 200
        assert set(reg_res.json()["registered_tools"]) == {"public_hotel_info_tool", "private_guest_agent_toggle"}

        skills = client.get("/skills").json()
        assert skills["public_hotel_info_tool"]["channels"] == ["#public", "#employee"]
        assert skills["private_guest_agent_toggle"]["channels"] == ["#gerencia", "#employee"]

        public_token = sign_paseto_v4_public(
            {"sub": "agente-atencion-huesped", "channels": ["#public", "#atencion"], "exp": int(time.time()) + 3600},
            GATEWAY_PRIVATE_KEY,
        )
        manager_token = sign_paseto_v4_public(
            {"sub": "agente-empleado", "channels": ["#gerencia", "#reservas"], "exp": int(time.time()) + 3600},
            GATEWAY_PRIVATE_KEY,
        )

        # Public agent CAN discover public tool
        pub_ok = client.post(
            "/discover",
            headers={"Authorization": f"Bearer {public_token}"},
            json={"intent": "hotel address", "target_node": "public_hotel_info_tool", "filter_type": "tool"},
        )
        assert pub_ok.status_code == 200
        assert pub_ok.json()["match"]["tool"] == "public_hotel_info_tool"

        # Public agent MUST NOT discover or authorize private management tool (even with direct target_node)
        pub_disc = client.post(
            "/discover",
            headers={"Authorization": f"Bearer {public_token}"},
            json={"intent": "turn off guest agent", "target_node": "private_guest_agent_toggle", "filter_type": "tool"},
        )
        if pub_disc.status_code == 200:
            assert pub_disc.json()["match"]["tool"] != "private_guest_agent_toggle"
        else:
            assert pub_disc.status_code == 404

        pub_auth = client.post(
            "/authorize",
            headers={"Authorization": f"Bearer {public_token}"},
            json={
                "intent": "turn off guest agent",
                "tool": "private_guest_agent_toggle",
                "target_node": "private_guest_agent_toggle",
                "filter_type": "tool",
                "args": {"business_id": "hotel-1", "enabled": False},
            },
        )
        if pub_auth.status_code == 200:
            assert pub_auth.json()["tool"] != "private_guest_agent_toggle"
        else:
            assert pub_auth.status_code == 404

        # Management agent CAN discover AND authorize private management tool
        mgr_disc = client.post(
            "/discover",
            headers={"Authorization": f"Bearer {manager_token}"},
            json={"intent": "turn off guest agent", "target_node": "private_guest_agent_toggle", "filter_type": "tool"},
        )
        assert mgr_disc.status_code == 200
        assert mgr_disc.json()["match"]["tool"] == "private_guest_agent_toggle"

        mgr_auth = client.post(
            "/authorize",
            headers={"Authorization": f"Bearer {manager_token}"},
            json={
                "intent": "turn off guest agent",
                "tool": "private_guest_agent_toggle",
                "target_node": "private_guest_agent_toggle",
                "filter_type": "tool",
                "args": {"business_id": "hotel-1", "enabled": False},
            },
        )
        assert mgr_auth.status_code == 200
        assert mgr_auth.json()["tool"] == "private_guest_agent_toggle"
        assert mgr_auth.json()["restricted_params"] == {"business_id": "hotel-1", "enabled": False}


def test_generic_register_respects_per_capability_channels(mock_gateway_setup):
    config = BFAConfig()
    app = create_gateway_app(config)

    with TestClient(app) as client:
        reg_res = client.post(
            "/register",
            json={
                "node_id": "mixed-generic-node",
                "type": "tool_server",
                "url": "http://127.0.0.1:8199",
                "channels": ["#public"],
                "capabilities": [
                    {"name": "cap_public", "description": "Public cap"},
                    {"name": "cap_private", "description": "Private cap", "channels": "#gerencia, #employee"},
                ],
            },
        )
        assert reg_res.status_code == 200
        skills = client.get("/skills").json()
        assert skills["cap_public"]["channels"] == ["#public"]
        assert skills["cap_private"]["channels"] == ["#gerencia", "#employee"]



