# ADR-010: Model Training & Deployment Pipeline

## Status
Implemented

## Context
The patent describes a Model Training and Deployment Service that manages the lifecycle of ML models used within the platform, from training on evaluation data to deployment as serving endpoints. This includes the evaluation models themselves (e.g., DeepEval metrics model), the LLM models used for Q/A generation and validation, and potentially fine-tuned models for domain-specific evaluation tasks.

The current platform leverages Databricks as the compute and model serving infrastructure. Multiple pre-trained models are configured (Llama 3.3 70B, Mixtral 8x7B, Claude 3.5 Sonnet, BGE-Large-EN), and a DeepEval metrics serving endpoint is deployed for evaluation score computation.

## Decision
Implement a model management and deployment strategy:

1. **Model Configuration**: Centralize model configuration (names, endpoints, API keys) in `config.py` with environment-specific settings.
2. **Pre-trained Model Usage**: Leverage Databricks-hosted foundation models for Q/A generation and validation rather than training custom models.
3. **Metrics Model Serving**: Deploy DeepEval metrics as a Databricks serving endpoint for standardized evaluation score computation.
4. **Embedding Model**: Use BGE-Large-EN for vector embeddings in coverage computation and semantic similarity.
5. **Model Versioning**: Track which models were used for each generation/evaluation run (currently implicit in config).
6. **Compute Orchestration**: Use Databricks Jobs for training and batch inference, Serving Endpoints for real-time inference.

## Patent Reference
- Claims: 25 (model training service), 26 (model deployment), 27 (model versioning), 28 (serving endpoint management)
- Figures: FIG 1 (Model Training & Deployment Service within 110)

## Implementation Status
- [x] Model configuration in `config.py` (generic_model_name, llm_model, faithful_model, embedding_model)
- [x] Databricks-hosted LLM integration via ChatDatabricks (Llama 3.3 70B, Mixtral 8x7B)
- [x] DeepEval metrics serving endpoint (`deepeval_metrics/invocations`)
- [x] BGE-Large-EN embedding model configuration
- [x] Anthropic Claude model configuration (`us-anthropic-claude-3-5-sonnet-20241022-v2-0`)
- [x] Databricks Jobs for batch processing (Q/A generation, evaluation, suite runs)
- [x] OAuth2 token management for Databricks API authentication
- [x] Model selection — switchable via UI in Model Registry (`ModelManagementService` in `services/model_management_service.py`)
- [x] Model versioning — `ModelVersion` Pydantic model with `model_name`, `version`, `status` (active/deprecated/testing), stored in `model_registry` collection
- [x] A/B testing — `ABTestConfig` model, create/list/get/complete endpoints at `/models/ab_test*`
- [ ] Fine-tuning pipeline for domain-specific models
- [x] Model performance comparison — `compare_models()` compares metrics across model versions
- [x] Model registry — full CRUD at `/models/*` (12 endpoints), `model_registry` MongoDB collection
- [ ] Automated model retraining triggers
- [x] Model health monitoring — `get_model_health()` at `GET /models/{model_name}/health`

## Domain Model (DDD)
- **Bounded Context**: Model Management
- **Aggregates**:
  - `ModelRegistry` (models[], active_versions{}, deployment_status{})
  - `DeploymentConfiguration` (endpoint_name, model_version, serving_config)
- **Entities**:
  - `Model` (model_id, name, version, type, endpoint, status)
  - `ServingEndpoint` (endpoint_url, model_name, auth_config)
  - `TrainingJob` (job_id, model_id, dataset_id, hyperparameters, status)
- **Value Objects**:
  - `ModelType` (enum: llm, embedding, metrics, classifier)
  - `ModelConfig` (temperature, max_tokens, stream)
  - `EndpointAuth` (api_key, token_url, client_id)
- **Domain Events**:
  - `ModelDeployed`, `ModelRetired`
  - `EndpointHealthChanged`, `ModelVersionUpdated`
  - `TrainingCompleted`, `TrainingFailed`

## Implementation Details (v2, April 2026)

### ModelManagementService (`services/model_management_service.py`)
- `ModelVersion` Pydantic model: `model_name`, `version`, `endpoint`, `provider`, `parameters`, `description`, `tags`, `status` (active/deprecated/testing)
- `ABTestConfig` Pydantic model: `test_name`, `model_a`, `model_b`, `traffic_split`, `question_set_id`, `metrics`, `status` (pending/running/completed/cancelled)
- MongoDB collections: `model_registry`, `ab_tests`

### API Endpoints (12)
| Method | Path | Description |
|--------|------|-------------|
| POST | `/models/register` | Register model version |
| GET | `/models/list` | List all models |
| GET | `/models/{model_name}` | Get model details |
| GET | `/models/{model_name}/versions` | List model versions |
| PUT | `/models/{model_name}/{version}/deprecate` | Deprecate version |
| GET | `/models/{model_name}/health` | Model health metrics |
| POST | `/models/compare` | Compare models |
| POST | `/models/ab_test` | Create A/B test |
| GET | `/models/ab_tests/list` | List A/B tests |
| GET | `/models/ab_test/{test_name}` | Get A/B test details |
| POST | `/models/ab_test/{test_name}/complete` | Complete A/B test |

### Frontend
- Model Registry page at `/models` (`ModelRegistry.jsx`) with tabs: Registered Models, Versions, A/B Tests, Connections
- Redux slice: `frontend/src/Redux/Slice/ModelSlice.js`

## Consequences
**Benefits:**
- Databricks-managed serving provides scalable, enterprise-grade model hosting
- Multiple model options (Llama, Mixtral, Claude) enable flexibility in generation quality vs. cost
- DeepEval metrics endpoint standardizes evaluation across all runs
- OAuth2 with auto-refresh ensures reliable API authentication

**Tradeoffs:**
- Strong coupling to Databricks platform limits portability
- ~~No model versioning per run~~ — Now tracked via `model_registry` collection
- ~~Model configuration is code-level~~ — Now also manageable via API/registry (config.py remains as defaults)
- ~~No model comparison capabilities~~ — Now provided by `compare_models()` endpoint
- API key management in config.py is a security concern (values are environment variables but referenced in code)

## Technical Details
- **LLM Models**:
  - Generation: `databricks-meta-llama-3-3-70b-instruct` (generic_model_name)
  - Evaluation: `databricks-mixtral-8x7b-instruct` (llm_model, faithful_model)
  - Alternative: `us-anthropic-claude-3-5-sonnet-20241022-v2-0` (antropic_llm)
- **Embedding Model**: `databricks-bge-large-en`
- **Metrics Endpoint**: `{DATABRICKS_HOST}/serving-endpoints/deepeval_metrics/invocations` (override with `DEEPEVAL_METRICS_ENDPOINT`)
- **Authentication**: OAuth2 client credentials flow via `/oidc/v1/token`, token cached in `app.state` with auto-refresh 1 minute before expiry
- **ChatDatabricks Config**: temperature=0.2/0.1, max_tokens=2000, stream=False
