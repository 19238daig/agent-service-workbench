"""LLM Wiki core tables: versioned topics, claims, evidence, terms, links, audit.

Rollback notes: wiki revisions and audit events are append-only evidence. An
application rollback should set RAG_WIKI_MODE=off and stop new wiki_compile
jobs while leaving these tables and audit rows intact. Only after archiving,
clearing queued wiki_compile jobs and handling foreign keys should an operator
explicitly drop the tables in a separate maintenance migration.
"""
from alembic import op
import sqlalchemy as sa

revision = '0020_wiki_core'
down_revision = '0019_usage_and_tool_ledger'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('wiki_topics',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('domain', sa.String(60), nullable=False),
        sa.Column('topic_key', sa.String(120), nullable=False),
        sa.Column('scope', sa.String(16), nullable=False, server_default='public'),
        sa.Column('selector_json', sa.JSON(), nullable=False),
        sa.Column('active_revision_id', sa.String(32), nullable=True),
        sa.Column('lock_version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('domain', 'scope', 'topic_key', name='uq_wiki_topic_identity'),
        sa.CheckConstraint("scope = 'public'", name='ck_wiki_topic_scope'),
        sa.CheckConstraint('lock_version >= 1', name='ck_wiki_topic_lock_version'))
    op.create_index('ix_wiki_topics_domain_updated', 'wiki_topics', ['domain', 'updated_at'])
    op.create_table('wiki_revisions',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('topic_id', sa.String(32), sa.ForeignKey('wiki_topics.id'), nullable=False),
        sa.Column('revision_no', sa.Integer(), nullable=False),
        sa.Column('base_revision_id', sa.String(32), sa.ForeignKey('wiki_revisions.id'), nullable=True),
        sa.Column('base_revision_key', sa.String(128), nullable=False),
        sa.Column('revision_kind', sa.String(16), nullable=False, server_default='compiled'),
        sa.Column('index_id', sa.String(80), sa.ForeignKey('retrieval_indexes.id'), nullable=True),
        sa.Column('input_hash', sa.String(64), nullable=False),
        sa.Column('compiler_hash', sa.String(64), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('title', sa.String(300), nullable=False),
        sa.Column('body_json', sa.JSON(), nullable=False),
        sa.Column('input_manifest_json', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('job_id', sa.String(32), sa.ForeignKey('background_jobs.id'), nullable=True),
        sa.Column('manual_request_id', sa.String(100), nullable=True),
        sa.Column('request_hash', sa.String(64), nullable=True),
        sa.Column('review_note', sa.String(500), nullable=False, server_default=''),
        sa.Column('created_by', sa.String(128), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('topic_id', 'revision_no', name='uq_wiki_revision_number'),
        sa.UniqueConstraint('topic_id', 'input_hash', 'compiler_hash', 'base_revision_key', name='uq_wiki_revision_dedupe'),
        sa.UniqueConstraint('topic_id', 'manual_request_id', name='uq_wiki_revision_manual_request'),
        sa.CheckConstraint('revision_no >= 1', name='ck_wiki_revision_number'),
        sa.CheckConstraint("revision_kind IN ('compiled','manual')", name='ck_wiki_revision_kind'),
        sa.CheckConstraint("status IN ('draft','in_review','published','blocked','stale','withdrawn','superseded')", name='ck_wiki_revision_status'),
        sa.CheckConstraint('length(input_hash) = 64 AND length(compiler_hash) = 64 AND length(content_hash) = 64', name='ck_wiki_revision_hashes'))
    op.create_index('ix_wiki_revisions_topic_id', 'wiki_revisions', ['topic_id'])
    op.create_index('ix_wiki_revision_topic_status', 'wiki_revisions', ['topic_id', 'status'])
    op.create_index('ix_wiki_revision_index', 'wiki_revisions', ['index_id'])
    op.create_table('wiki_claims',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('revision_id', sa.String(32), sa.ForeignKey('wiki_revisions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('claim_key', sa.String(80), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('statement', sa.Text(), nullable=False),
        sa.Column('conditions_json', sa.JSON(), nullable=False),
        sa.Column('exceptions_json', sa.JSON(), nullable=False),
        sa.Column('conflict_state', sa.String(16), nullable=False),
        sa.UniqueConstraint('revision_id', 'claim_key', name='uq_wiki_claim_key'),
        sa.CheckConstraint('position >= 0', name='ck_wiki_claim_position'),
        sa.CheckConstraint("conflict_state IN ('none','conflict','resolved')", name='ck_wiki_claim_conflict'),
        sa.CheckConstraint('length(trim(statement)) > 0', name='ck_wiki_claim_statement'))
    op.create_index('ix_wiki_claims_revision_id', 'wiki_claims', ['revision_id'])
    op.create_table('wiki_evidence',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('claim_id', sa.String(32), sa.ForeignKey('wiki_claims.id', ondelete='CASCADE'), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.String(80), sa.ForeignKey('knowledge_documents.id'), nullable=False),
        sa.Column('chunk_id', sa.String(100), sa.ForeignKey('knowledge_chunks.id'), nullable=False),
        sa.Column('document_version', sa.String(32), nullable=False),
        sa.Column('document_fingerprint', sa.String(64), nullable=False),
        sa.Column('chunk_hash', sa.String(64), nullable=False),
        sa.Column('quote', sa.Text(), nullable=False),
        sa.Column('start_offset', sa.Integer(), nullable=False),
        sa.Column('end_offset', sa.Integer(), nullable=False),
        sa.Column('locator_json', sa.JSON(), nullable=False),
        sa.CheckConstraint('position >= 0', name='ck_wiki_evidence_position'),
        sa.CheckConstraint('start_offset >= 0 AND end_offset > start_offset', name='ck_wiki_evidence_offsets'),
        sa.CheckConstraint('length(quote) > 0', name='ck_wiki_evidence_quote'),
        sa.CheckConstraint('length(document_fingerprint) = 64 AND length(chunk_hash) = 64', name='ck_wiki_evidence_hashes'))
    op.create_index('ix_wiki_evidence_claim_id', 'wiki_evidence', ['claim_id'])
    op.create_index('ix_wiki_evidence_document', 'wiki_evidence', ['document_id'])
    op.create_index('ix_wiki_evidence_chunk', 'wiki_evidence', ['chunk_id'])
    op.create_table('wiki_terms',
        sa.Column('revision_id', sa.String(32), sa.ForeignKey('wiki_revisions.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('normalized_term', sa.String(200), primary_key=True),
        sa.Column('term_type', sa.String(16), nullable=False),
        sa.CheckConstraint("term_type IN ('term','alias','title')", name='ck_wiki_term_type'),
        sa.CheckConstraint('length(normalized_term) >= 3', name='ck_wiki_term_length'))
    op.create_index('ix_wiki_terms_lookup', 'wiki_terms', ['normalized_term'])
    op.create_table('wiki_links',
        sa.Column('revision_id', sa.String(32), sa.ForeignKey('wiki_revisions.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('target_topic_id', sa.String(32), sa.ForeignKey('wiki_topics.id'), primary_key=True),
        sa.Column('relation', sa.String(16), primary_key=True),
        sa.CheckConstraint("relation IN ('related','prerequisite')", name='ck_wiki_link_relation'))
    op.create_index('ix_wiki_links_target', 'wiki_links', ['target_topic_id'])
    op.create_table('wiki_events',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('topic_id', sa.String(32), sa.ForeignKey('wiki_topics.id'), nullable=False),
        sa.Column('revision_id', sa.String(32), sa.ForeignKey('wiki_revisions.id'), nullable=True),
        sa.Column('actor_id', sa.String(128), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('event_type', sa.String(40), nullable=False),
        sa.Column('reason_code', sa.String(64), nullable=True),
        sa.Column('request_id', sa.String(100), nullable=True),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('topic_id', 'event_type', 'request_id', name='uq_wiki_event_request'),
        sa.CheckConstraint("event_type IN ('topic_created','compile_started','compile_deduplicated','compile_draft_created','compile_blocked','compile_rejected','compile_cancelled','compile_stale','manual_revision_created','published','reactivated','withdrawn','stale_marked','rolled_back')", name='ck_wiki_event_type'))
    op.create_index('ix_wiki_events_topic_id', 'wiki_events', ['topic_id'])
    op.create_index('ix_wiki_events_topic_created', 'wiki_events', ['topic_id', 'created_at'])
    # Active pointer constraint is added after both tables exist to avoid a cycle.
    op.create_foreign_key('fk_wiki_topic_active_revision', 'wiki_topics', 'wiki_revisions', ['active_revision_id'], ['id'])
    # Extend background job kinds without changing existing ingest/index/evaluation rows.
    op.drop_constraint('ck_job_kind', 'background_jobs', type_='check')
    op.create_check_constraint('ck_job_kind', 'background_jobs', "kind IN ('ingest','index','retrieval_evaluation','wiki_compile')")
    if op.get_bind().dialect.name == 'postgresql':
        # Reviewed revision content is immutable; only status/review metadata may change.
        op.execute('''CREATE FUNCTION wiki_revision_guard() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF OLD.status NOT IN ('draft','blocked') AND (
                    NEW.topic_id IS DISTINCT FROM OLD.topic_id OR
                    NEW.revision_no IS DISTINCT FROM OLD.revision_no OR
                    NEW.index_id IS DISTINCT FROM OLD.index_id OR
                    NEW.input_hash IS DISTINCT FROM OLD.input_hash OR
                    NEW.compiler_hash IS DISTINCT FROM OLD.compiler_hash OR
                    NEW.content_hash IS DISTINCT FROM OLD.content_hash OR
                    NEW.title IS DISTINCT FROM OLD.title OR
                    NEW.body_json IS DISTINCT FROM OLD.body_json OR
                    NEW.input_manifest_json IS DISTINCT FROM OLD.input_manifest_json
                ) THEN
                    RAISE EXCEPTION 'reviewed wiki revision content is immutable';
                END IF;
                RETURN NEW;
            END $$''')
        op.execute('''CREATE TRIGGER trg_wiki_revision_immutable BEFORE UPDATE ON wiki_revisions
            FOR EACH ROW EXECUTE FUNCTION wiki_revision_guard()''')
        op.execute('''CREATE FUNCTION wiki_link_no_self() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF EXISTS (SELECT 1 FROM wiki_revisions r WHERE r.id = NEW.revision_id AND r.topic_id = NEW.target_topic_id) THEN
                    RAISE EXCEPTION 'wiki links cannot reference their own topic';
                END IF;
                RETURN NEW;
            END $$''')
        op.execute('''CREATE TRIGGER trg_wiki_link_no_self BEFORE INSERT OR UPDATE ON wiki_links
            FOR EACH ROW EXECUTE FUNCTION wiki_link_no_self()''')


def downgrade():
    raise RuntimeError('Preserve wiki revisions, evidence and audit records through an application rollback; set RAG_WIKI_MODE=off first')
