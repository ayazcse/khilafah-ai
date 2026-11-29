"""Civilization Knowledge Graph endpoints with a curated fallback dataset."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.deps import require_admin
from backend.app.models import User
from backend.app.schemas import GraphResponse
from knowledge_graph.seed_data import ENTITIES, RELATIONSHIPS

router = APIRouter(prefix="/graph", tags=["graph"])


def _sample_graph(entity_type: str | None = None, limit: int = 100) -> dict:
    """Return the bundled, clearly identified sample graph when Neo4j is offline."""
    entities = [item for item in ENTITIES if not entity_type or item["type"] == entity_type][:limit]
    ids = {item["id"] for item in entities}
    nodes = [{"id": item["id"], "label": item["name"], "type": item["type"]} for item in entities]
    edges = [
        {"source": rel["source"], "target": rel["target"], "type": rel["type"]}
        for rel in RELATIONSHIPS
        if rel["source"] in ids and rel["target"] in ids
    ]
    return {"nodes": nodes, "edges": edges}


def _neo4j_available() -> bool:
    try:
        from knowledge_graph.neo4j_client import is_available
        return is_available()
    except Exception:  # noqa: BLE001
        return False


@router.get("/graph", response_model=GraphResponse)
def get_graph(entity_type: str | None = None, limit: int = 100) -> GraphResponse:
    if _neo4j_available():
        try:
            from knowledge_graph.queries import fetch_graph
            data = fetch_graph(entity_type=entity_type, limit=limit)
            if data.get("nodes"):
                return GraphResponse(nodes=data["nodes"], edges=data["edges"], degraded=False)
        except Exception:  # noqa: BLE001
            pass

    sample = _sample_graph(entity_type=entity_type, limit=max(1, min(limit, 500)))
    return GraphResponse(
        nodes=sample["nodes"],
        edges=sample["edges"],
        degraded=True,
        message="Showing the curated sample graph because the live Neo4j database is unavailable. Configure NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD and NEO4J_ENABLED in the backend environment to load the full graph.",
    )


@router.get("/entity/{entity_id}")
def get_entity(entity_id: str) -> dict:
    if _neo4j_available():
        try:
            from knowledge_graph.queries import fetch_entity
            entity = fetch_entity(entity_id)
            if entity is not None:
                return {"degraded": False, "entity": entity}
        except Exception:  # noqa: BLE001
            pass

    item = next((entity for entity in ENTITIES if entity["id"] == entity_id), None)
    if item is None:
        return {"degraded": True, "message": "Entity details are unavailable while the live graph database is offline.", "entity": None}
    relationships = []
    for rel in RELATIONSHIPS:
        if rel["source"] == entity_id:
            related_id, direction = rel["target"], "outgoing"
        elif rel["target"] == entity_id:
            related_id, direction = rel["source"], "incoming"
        else:
            continue
        related = next((candidate for candidate in ENTITIES if candidate["id"] == related_id), None)
        if related:
            relationships.append({
                "relationship": rel["type"],
                "related_entity_id": related_id,
                "related_entity_name": related["name"],
                "related_entity_type": related["type"],
                "direction": direction,
            })
    return {
        "degraded": True,
        "message": "Showing sample-data details; live Neo4j is currently unavailable.",
        "entity": {
            "id": item["id"], "name": item["name"], "type": item["type"],
            "period": item.get("period"), "relationships": relationships,
        },
    }


@router.get("/search")
def search_graph(q: str) -> dict:
    term = q.strip().casefold()
    if not term:
        return {"degraded": False, "results": []}
    if _neo4j_available():
        try:
            from knowledge_graph.queries import search_entities
            results = search_entities(q)
            if results:
                return {"degraded": False, "results": results}
        except Exception:  # noqa: BLE001
            pass
    results = [
        {"id": item["id"], "name": item["name"], "type": item["type"]}
        for item in ENTITIES if term in item["name"].casefold() or term in item["type"].casefold()
    ]
    return {"degraded": True, "results": results, "message": "Search is using the curated sample dataset while Neo4j is unavailable."}


@router.get("/status")
def graph_status() -> dict:
    """Operational status and entity counts; does not expose graph records."""
    if _neo4j_available():
        try:
            from knowledge_graph.queries import graph_stats
            return graph_stats()
        except Exception:  # noqa: BLE001
            pass
    return {"available": False, "mode": "sample", "nodes": len(ENTITIES), "relationships": len(RELATIONSHIPS)}


@router.post("/seed")
def seed_graph(admin: User = Depends(require_admin)) -> dict:
    """Idempotently load the curated demo dataset. Admin-only by design."""
    try:
        from knowledge_graph.ingest import run_seed
        result = run_seed()
        if result.get("status") != "ok":
            return {"status": "unavailable", "detail": result.get("reason", "Neo4j unavailable")}
        return {"status": "ok", **result}
    except Exception:  # noqa: BLE001
        return {"status": "error", "detail": "Graph ingestion failed. Check backend logs."}
