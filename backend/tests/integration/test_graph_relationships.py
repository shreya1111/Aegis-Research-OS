"""Knowledge-graph behaviour with real nodes in the database.

The older graph tests all run on an empty graph, so they never loaded a node and never
exercised relationship creation. These do, and they pin three bugs found by acceptance
testing:

* a relationship to a node that does not exist was a 500, not a 404;
* a relationship from a node to itself was accepted;
* a relationship could point at a node of *another project*: the foreign key only proves
  the node exists somewhere, so another tenant's node name could later be read back
  through node details;
* ``%`` and ``_`` in the search box acted as wildcards.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from paper_support import auth, create_project, register, sessions
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models.graph_node import GraphNode, NodeType

pytestmark = pytest.mark.integration


async def _node(
    db_engine: AsyncEngine, project_id: str, name: str, kind: NodeType = NodeType.TOPIC
) -> str:
    async with sessions(db_engine)() as session:
        node = GraphNode(project_id=uuid.UUID(project_id), node_type=kind, name=name)
        session.add(node)
        await session.commit()
        return str(node.id)


def _body(source: str, target: str, **extra: object) -> dict[str, object]:
    return {
        "sourceNodeId": source,
        "targetNodeId": target,
        "relationshipType": "citation",
        **extra,
    }


async def _post(client: AsyncClient, project_id: str, token: str, body: dict[str, object]):  # type: ignore[no-untyped-def]
    return await client.post(
        f"/api/v1/projects/{project_id}/graph/relationships", json=body, headers=auth(token)
    )


async def test_two_nodes_of_a_project_can_be_related(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "Attention")
    b = await _node(db_engine, project, "Transformers")

    created = await _post(client, project, token, _body(a, b, weight=2.5))

    assert created.status_code == 201, created.text
    edge = created.json()["data"]
    assert (edge["source_node_id"], edge["target_node_id"]) == (a, b)
    assert edge["edge_type"] == "citation" and edge["weight"] == 2.5
    data = (await client.get(f"/api/v1/projects/{project}/graph/data", headers=auth(token))).json()[
        "data"
    ]
    assert len(data["edges"]) == 1 and {n["id"] for n in data["nodes"]} == {a, b}


async def test_a_relationship_to_a_missing_node_is_not_found(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "Attention")

    response = await _post(client, project, token, _body(a, str(uuid.uuid4())))

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_a_node_cannot_be_related_to_itself(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "Attention")

    response = await _post(client, project, token, _body(a, a))

    assert response.status_code == 422
    graph = await client.get(f"/api/v1/projects/{project}/graph/data", headers=auth(token))
    assert graph.json()["data"]["edges"] == []


async def test_a_relationship_cannot_reach_into_another_projects_graph(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    mine = await register(client, "mine@example.com", "Mine")
    theirs = await register(client, "theirs@example.com", "Theirs")
    my_project = await create_project(client, mine)
    their_project = await create_project(client, theirs)
    my_node = await _node(db_engine, my_project, "Mine")
    their_node = await _node(db_engine, their_project, "Their secret topic")

    response = await _post(client, my_project, mine, _body(my_node, their_node))

    assert response.status_code == 404
    details = await client.get(
        f"/api/v1/projects/{my_project}/graph/nodes/{my_node}", headers=auth(mine)
    )
    assert "Their secret topic" not in details.text, "another tenant's data must not leak"
    assert details.json()["data"]["neighbors"] == []


async def test_node_details_list_the_neighbours_across_a_relationship(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "Attention", NodeType.TOPIC)
    b = await _node(db_engine, project, "Ada Lovelace", NodeType.AUTHOR)
    assert (await _post(client, project, token, _body(a, b))).status_code == 201

    details = await client.get(f"/api/v1/projects/{project}/graph/nodes/{a}", headers=auth(token))

    assert details.status_code == 200, details.text
    data = details.json()["data"]
    assert data["node"]["type"] == "topic"
    assert [(n["name"], n["type"]) for n in data["neighbors"]] == [("Ada Lovelace", "author")]
    assert len(data["connections"]) == 1


async def test_relationships_and_nodes_can_be_deleted(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "A")
    b = await _node(db_engine, project, "B")
    edge = (await _post(client, project, token, _body(a, b))).json()["data"]["id"]

    removed_edge = await client.delete(
        f"/api/v1/projects/{project}/graph/relationships/{edge}", headers=auth(token)
    )
    removed_node = await client.delete(
        f"/api/v1/projects/{project}/graph/nodes/{b}", headers=auth(token)
    )
    gone = await client.get(f"/api/v1/projects/{project}/graph/nodes/{b}", headers=auth(token))

    assert removed_edge.status_code == 200 and removed_node.status_code == 200
    assert gone.status_code == 404


async def test_deleting_a_node_removes_its_relationships(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "A")
    b = await _node(db_engine, project, "B")
    await _post(client, project, token, _body(a, b))

    await client.delete(f"/api/v1/projects/{project}/graph/nodes/{b}", headers=auth(token))

    graph = (
        await client.get(f"/api/v1/projects/{project}/graph/data", headers=auth(token))
    ).json()["data"]
    assert graph["edges"] == [] and [n["id"] for n in graph["nodes"]] == [a]


async def test_the_same_relationship_is_not_stored_twice(
    client: AsyncClient, db_engine: AsyncEngine
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    a = await _node(db_engine, project, "A")
    b = await _node(db_engine, project, "B")

    first = await _post(client, project, token, _body(a, b))
    second = await _post(client, project, token, _body(a, b))

    assert first.status_code == second.status_code == 201
    graph = (
        await client.get(f"/api/v1/projects/{project}/graph/data", headers=auth(token))
    ).json()["data"]
    assert len(graph["edges"]) == 1


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("100%", ["100% accuracy"]),
        ("%", ["100% accuracy"]),
        ("_", ["snake_case"]),
        ("accuracy", ["100% accuracy"]),
        ("ACCURACY", ["100% accuracy"]),
        ("zzz", []),
    ],
)
async def test_search_treats_wildcard_characters_literally(
    client: AsyncClient, db_engine: AsyncEngine, query: str, expected: list[str]
) -> None:
    token = await register(client, "g@example.com", "G")
    project = await create_project(client, token)
    for name in ("100% accuracy", "snake_case", "Plain"):
        await _node(db_engine, project, name)

    response = await client.get(
        f"/api/v1/projects/{project}/graph/search", params={"q": query}, headers=auth(token)
    )

    assert response.status_code == 200
    assert [n["name"] for n in response.json()["data"]] == expected
