"""Reparse must invalidate source links before removing their chunks."""
from unittest.mock import Mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.chunk import DocumentChunk
from app.models.knowledge_point import KnowledgePoint, KnowledgePointSource
from app.services.ingest import IngestService


def test_reparse_clears_deleted_source_links_and_unpublishes_affected_points(monkeypatch):
    engine=create_engine('sqlite:///:memory:')
    for model in (DocumentChunk,KnowledgePoint,KnowledgePointSource):
        model.__table__.create(engine)
    delete_vectors=Mock()
    monkeypatch.setattr('app.services.ingest.indexer.delete_by_document',delete_vectors)
    with Session(engine) as db:
        db.add_all([
            DocumentChunk(id=11,document_id=5,kb_id=1,chunk_index=0,raw_content='原始条文',content='原始条文'),
            KnowledgePoint(id=21,kb_id=1,code='AUDIT-21',title='测试来源',content='一条已审核知识点',category='banking',
                primary_document_id=5,primary_chunk_id=11,status='published',verify_status='passed',embedding_status=1),
            KnowledgePointSource(id=31,knowledge_point_id=21,document_id=5,chunk_id=11,is_primary=1),
        ])
        db.commit()
        IngestService()._purge_chunks(db,5)
        db.flush()
        db.expire_all()
        assert db.scalars(select(KnowledgePointSource)).all()==[]
        kp=db.get(KnowledgePoint,21)
        assert kp.primary_chunk_id is None
        assert kp.primary_document_id is None
        assert kp.verify_status=='doubted'
        assert kp.status=='draft'
        assert kp.embedding_status==0
        assert db.scalars(select(DocumentChunk)).all()==[]
        delete_vectors.assert_called_once_with(5)


def test_reparse_invalidates_vector_when_only_secondary_source_changes(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    for model in (DocumentChunk, KnowledgePoint, KnowledgePointSource):
        model.__table__.create(engine)
    monkeypatch.setattr('app.services.ingest.indexer.delete_by_document', Mock())
    delete_kp = Mock()
    monkeypatch.setattr('app.services.ingest.indexer.delete_kp', delete_kp)
    with Session(engine) as db:
        db.add_all([
            DocumentChunk(id=11, document_id=5, kb_id=1, chunk_index=0,
                          raw_content='辅助条文', content='辅助条文'),
            DocumentChunk(id=12, document_id=6, kb_id=1, chunk_index=0,
                          raw_content='主来源条文', content='主来源条文'),
            KnowledgePoint(id=21, kb_id=1, code='AUDIT-21', title='多来源知识点',
                           content='一条包含多个来源的知识点', category='banking',
                           primary_document_id=6, primary_chunk_id=12,
                           status='published', verify_status='passed', embedding_status=1),
            KnowledgePointSource(id=31, knowledge_point_id=21, document_id=5, chunk_id=11, is_primary=0),
            KnowledgePointSource(id=32, knowledge_point_id=21, document_id=6, chunk_id=12, is_primary=1),
        ])
        db.commit()
        IngestService()._purge_chunks(db, 5)
        db.flush()
        kp = db.get(KnowledgePoint, 21)
        assert kp.primary_document_id == 6
        assert kp.primary_chunk_id == 12
        assert kp.status == 'draft'
        assert kp.verify_status == 'doubted'
        assert kp.embedding_status == 0
        delete_kp.assert_called_once_with(21)
        assert [s.document_id for s in db.scalars(select(KnowledgePointSource))] == [6]


def test_vector_delete_failure_keeps_sql_sources_intact(monkeypatch):
    import pytest

    engine = create_engine('sqlite:///:memory:')
    for model in (DocumentChunk, KnowledgePoint, KnowledgePointSource):
        model.__table__.create(engine)
    monkeypatch.setattr('app.services.ingest.indexer.delete_by_document',
                        Mock(side_effect=RuntimeError('vector service unavailable')))
    with Session(engine) as db:
        db.add(DocumentChunk(id=11, document_id=5, kb_id=1, chunk_index=0,
                             raw_content='原始条文', content='原始条文'))
        db.commit()
        with pytest.raises(RuntimeError):
            IngestService()._purge_chunks(db, 5)
        assert db.get(DocumentChunk, 11) is not None
