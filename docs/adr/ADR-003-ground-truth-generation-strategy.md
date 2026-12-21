# ADR-003: Ground Truth Generation Strategy (Multi-method QA)

## Status
Implemented (v2 — local Python services)

## Context
The patent describes a Q/A Generation Subsystem that employs multiple methods to produce comprehensive ground truth: rule-based generation, Seq2Seq models, graph-based extraction, and LLM-based generation. The system must generate question-answer pairs from a corpus, validate them for quality, and allow iterative refinement through user review. Ground truth serves as the reference dataset for evaluating RAG system outputs.

**v1 (seal-dev):** Rule-based and LLM-based Q/A generation triggered from the DataStudio UI and executed via Databricks notebook jobs (`Jobs/topic_modelling_rule_llm_QnA_dspy.ipynb`).

**v2 (current):** Generation runs as a local Python service (`services/qna_generation_service.py`) with BERTopic topic modeling, DSPy LLM generation, and spaCy rule-based generation. Files read from MongoDB GridFS. No Spark or Databricks cluster required.

## Decision
Implement a multi-method ground truth generation strategy:

1. **Rule-based Generation**: Use spaCy NLP pipeline to extract entities and generate template-based questions. Filter using subject-verb-object validation (`logical_question_filtering.py`).
2. **LLM-based Generation**: Use Databricks-hosted LLMs (Llama 3.3 70B, Mixtral 8x7B) to generate contextually rich questions and answers via ChatDatabricks.
3. **BERT-based Answer Extraction**: Use `deepset/bert-base-cased-squad2` model for extractive QA with confidence thresholds (score > 0.5).
4. **LLM Answer Extraction**: Batch processing of questions against context using ChatDatabricks with temperature=0.2 for consistent answers.
5. **LLM Question Validation**: Validate generated questions for relevance and quality using LLM-based batch validation (batch_size=20, temperature=0.1).

Generation types are selectable per collection from the UI: `LLM`, `Rule`, or both. Question types include `Q&A` (accuracy), `Bias`, and `Toxic`.

## Patent Reference
- Claims: 4 (rule-based QA generation), 5 (Seq2Seq generation), 6 (graph-based generation), 8 (LLM-based generation), 15 (generating ground truth)
- Figures: FIG 4 (QA generation subsystem), FIG 5 (multi-method pipeline)

## Implementation Status
- [x] Rule-based question generation with spaCy NER (`QnAGenerationService._generate_rule_based_qna()`)
- [x] LLM-based question generation via DSPy + Databricks LLM serving (`QnAGenerationService._generate_llm_qna()`)
- [x] BERTopic topic modeling pipeline (`QnAGenerationService._run_topic_modeling()`) — OpenAIBackend (Databricks bge-large-en) + UMAP + HDBSCAN + CountVectorizer + ClassTfidfTransformer
- [x] LLM-based answer extraction with batch processing (`llm_based_answer_extraction.py`)
- [x] BERT-based answer extraction with confidence scoring (`bert_based_answer_extraction.py`)
- [x] LLM question validation with batch processing (`llm_question_validator.py`)
- [x] UI for selecting generation type (LLM/Rule/Graph) and question type (Q&A/Bias/Toxic)
- [x] QnA generation endpoint (`/qna_generation`) — calls `QnAGenerationService.generate()` via background `submit_task()`
- [x] Deduplication check - skip generation if data exists and no documents changed
- [x] Question set identification and tracking (`question_set_id`)
- [x] Text extraction from GridFS-stored files (`_extract_text()` with GridFS fallback to local paths)
- [x] Graph-based Q/A generation via `KnowledgeGraphService` + NetworkX (`QnAGenerationService._generate_graph_qna()`) — LLM entity/relationship extraction, graph analytics (PageRank, betweenness, community detection, anomaly detection), 6 question strategies (multi-hop, relationship, central concept, comparative, anomaly, community). See ADR-016.
- [ ] Seq2Seq model integration
- [ ] Iterative refinement loop with coverage feedback
- [ ] Ground truth versioning

## Domain Model (DDD)
- **Bounded Context**: Ground Truth Generation
- **Aggregates**:
  - `QuestionSet` (question_set_id, collection_id, questions[], generation_type, request_type)
  - `GroundTruthPair` (question, answer, context, topic_name, quality_scores)
- **Entities**:
  - `GeneratedQuestion` (text, type, generation_method, validation_status)
  - `GeneratedAnswer` (text, source_method, confidence_score)
  - `GenerationTask` (task_id, state, result) — local background task (replaces DatabricksJob)
- **Value Objects**:
  - `GenerationType` (enum: llm_based, rule_based, seq2seq, graph_based)
  - `RequestType` (enum: Q&A, bias, toxic)
  - `ConfidenceScore` (score, threshold)
  - `ValidationResult` (is_valid, reason)
- **Domain Events**:
  - `QnAGenerationRequested`, `QnAGenerationCompleted`
  - `QuestionsValidated`, `AnswersExtracted`
  - `GroundTruthApproved`, `GroundTruthRejected`

## Consequences
**Benefits:**
- Multiple generation methods increase coverage and diversity of ground truth
- BERT extractive QA provides high-precision factual answers
- LLM generation provides broader, more natural Q/A pairs
- Validation pipeline filters low-quality questions before user review
- Smart regeneration check avoids unnecessary compute when data hasn't changed

**Tradeoffs:**
- BERTopic requires umap-learn, hdbscan, scikit-learn as heavy local dependencies
- Rule-based filtering depends on spaCy `en_core_web_trf` model quality
- BERT confidence threshold (0.5) is hardcoded and may not suit all domains
- Batch processing sizes (5 for answers, 20 for validation) are not configurable via UI
- No A/B comparison between generation methods for quality assessment
- Graceful degradation: BERTopic/DSPy/spaCy failures fall back to simpler approaches

## Technical Details
- **Service**: `services/qna_generation_service.py` — `QnAGenerationService` class
- **Topic Modeling**: BERTopic with OpenAIBackend (Databricks `bge-large-en` embeddings via OpenAI-compatible API) + UMAP + HDBSCAN + CountVectorizer + ClassTfidfTransformer. Runs locally on CPU except embedding API call.
- **LLM Generation**: DSPy `Predict(GenerateQnA)` calling Databricks-served LLM (Llama 3.3 70B) via `openai/` prefix, max_tokens=4096
- **Rule-based Generation**: spaCy `en_core_web_trf` entity-based question generation (PERSON, ORG, GPE, DATE, MONEY, PERCENT entities)
- **Text Extraction**: `_extract_text()` reads from GridFS via `MongoFileStore.get_to_tempfile()`, parses with PyPDF2/pandas/markitdown
- **Storage**: MongoDB `generated_qna` collection with fields: collection_id, question_set_id, question_type, request_type, user_name, creation_date, topic_name
- **Task Orchestration**: `submit_task()` → `ThreadPoolExecutor` background execution → `task_store` dict for status polling
- **File Input**: Documents read from MongoDB GridFS (v2) with fallback to local filesystem paths (backward compat)
