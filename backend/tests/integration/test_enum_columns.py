"""Enum-valued columns must load back as enum members, not bare strings.

Found by acceptance testing: ``GET /graph/data`` returned 500 against a real database
because ``node.node_type.value`` was called on a ``str``. The column was annotated as an
enum but declared ``String``, so a row *loaded* from the database held a plain string
while any object built in memory (as every unit test does) held the enum.

These tests load each row in a **fresh session**. Reading back in the session that wrote
the row returns the very same Python object, enum and all, which is how the bug hid.
"""

from __future__ import annotations

import io
import uuid
from typing import Any

import pytest
from docx import Document as DocxDocument
from httpx import AsyncClient
from paper_support import auth, create_project, register, sessions
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models.conversation import Conversation
from app.db.models.document import Document, DocumentStatus
from app.db.models.graph_edge import EdgeType, GraphEdge
from app.db.models.graph_node import GraphNode, NodeType
from app.db.models.message import Message, MessageRole
from app.db.models.project import Project
from app.db.models.report import Report, ReportStatus, ReportType
from app.db.models.user import User

pytestmark = pytest.mark.integration

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def _seed(db_engine: AsyncEngine) -> dict[str, uuid.UUID]:
    async with sessions(db_engine)() as session:
        user = User(email="enum@example.com", hashed_password="x", name="E")
        session.add(user)
        await session.flush()
        project = Project(owner_id=user.id, title="Enums")
        session.add(project)
        await session.flush()
        a = GraphNode(project_id=project.id, node_type=NodeType.AUTHOR, name="A")
        b = GraphNode(project_id=project.id, node_type=NodeType.TOPIC, name="B")
        session.add_all([a, b])
        await session.flush()
        edge = GraphEdge(
            project_id=project.id,
            source_node_id=a.id,
            target_node_id=b.id,
            edge_type=EdgeType.TOPIC_MEMBERSHIP,
        )
        document = Document(
            project_id=project.id,
            filename="d.pdf",
            status=DocumentStatus.READY,
            metadata_={},
        )
        conversation = Conversation(project_id=project.id)
        report = Report(
            project_id=project.id,
            type=ReportType.SURVEY,
            status=ReportStatus.COMPLETED,
            title="T",
        )
        session.add_all([edge, document, conversation, report])
        await session.flush()
        message = Message(conversation_id=conversation.id, role=MessageRole.ASSISTANT, content="x")
        session.add(message)
        await session.commit()
        return {
            "node": a.id,
            "edge": edge.id,
            "document": document.id,
            "report": report.id,
            "message": message.id,
        }


async def test_every_enum_column_loads_back_as_an_enum_member(db_engine: AsyncEngine) -> None:
    ids = await _seed(db_engine)

    async with sessions(db_engine)() as fresh:  # a new session: nothing cached
        node = await fresh.get(GraphNode, ids["node"])
        edge = await fresh.get(GraphEdge, ids["edge"])
        document = await fresh.get(Document, ids["document"])
        report = await fresh.get(Report, ids["report"])
        message = await fresh.get(Message, ids["message"])

        assert node is not None and isinstance(node.node_type, NodeType)
        assert edge is not None and isinstance(edge.edge_type, EdgeType)
        assert document is not None and isinstance(document.status, DocumentStatus)
        assert report is not None and isinstance(report.type, ReportType)
        assert report is not None and isinstance(report.status, ReportStatus)
        assert message is not None and isinstance(message.role, MessageRole)
        # ...so the calls the services make on them work.
        assert node.node_type.value == "author"
        assert edge.edge_type.value == "topic_membership"


async def test_the_stored_values_are_the_same_plain_strings_as_before(
    db_engine: AsyncEngine,
) -> None:
    """No migration was needed: the column still holds exactly the enum's value."""
    await _seed(db_engine)

    async with sessions(db_engine)() as session:
        stored: dict[str, Any] = {}
        for table, column in (
            ("graph_nodes", "node_type"),
            ("graph_edges", "edge_type"),
            ("documents", "status"),
            ("reports", "type"),
            ("reports", "status"),
            ("messages", "role"),
        ):
            stored[f"{table}.{column}"] = (
                await session.execute(text(f"SELECT {column} FROM {table} LIMIT 1"))  # noqa: S608
            ).scalar_one()
        column_types = {
            row[0] + "." + row[1]: row[2]
            for row in (
                await session.execute(
                    text(
                        "SELECT table_name, column_name, data_type FROM information_schema.columns "
                        "WHERE (table_name, column_name) IN (('graph_nodes','node_type'),"
                        "('graph_edges','edge_type'),('documents','status'),('reports','type'),"
                        "('reports','status'),('messages','role'))"
                    )
                )
            ).all()
        }

    assert stored == {
        "graph_nodes.node_type": "author",
        "graph_edges.edge_type": "topic_membership",
        "documents.status": "ready",
        "reports.type": "survey",
        "reports.status": "completed",
        "messages.role": "assistant",
    }
    assert set(column_types.values()) == {"character varying"}, "must stay VARCHAR, not a PG enum"


async def test_an_unknown_value_in_the_database_is_reported_not_silently_accepted(
    db_engine: AsyncEngine,
) -> None:
    ids = await _seed(db_engine)
    async with sessions(db_engine)() as session:
        await session.execute(
            text("UPDATE graph_nodes SET node_type = 'banana' WHERE id = :id"), {"id": ids["node"]}
        )
        await session.commit()

    async with sessions(db_engine)() as fresh:
        with pytest.raises(LookupError):
            await fresh.get(GraphNode, ids["node"])


async def test_the_graph_endpoints_work_on_rows_loaded_from_the_database(
    client: AsyncClient,
) -> None:
    """The user-visible symptom: /graph/data, node details and search all returned 500."""
    token = await register(client, "graph@example.com", "Graph")
    project_id = await create_project(client, token)
    document = DocxDocument()
    document.core_properties.title = "Deep learning at scale"
    document.core_properties.author = "Ada Lovelace"
    document.add_heading("Introduction", level=1)
    document.add_paragraph(
        "This paper studies machine learning, carried out at the University of Oxford."
    )
    buffer = io.BytesIO()
    document.save(buffer)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("graph.docx", buffer.getvalue(), DOCX_MIME)},
        headers=auth(token),
    )
    assert uploaded.status_code == 201, uploaded.text

    data = await client.get(f"/api/v1/projects/{project_id}/graph/data", headers=auth(token))

    assert data.status_code == 200, data.text
    nodes = data.json()["data"]["nodes"]
    assert nodes, "the uploaded document should have produced entities"
    assert {node["type"] for node in nodes} <= {"author", "topic", "institution"}

    detail = await client.get(
        f"/api/v1/projects/{project_id}/graph/nodes/{nodes[0]['id']}", headers=auth(token)
    )
    assert detail.status_code == 200, detail.text
    found = await client.get(
        f"/api/v1/projects/{project_id}/graph/search?q={nodes[0]['data']['label'][:3]}",
        headers=auth(token),
    )
    assert found.status_code == 200, found.text
