/** AUTO-GENERATED from docs/openapi.json via scripts/generate-openapi-types.mjs. Do not edit manually. */

export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: unknown;
  request_id?: string;
  timestamp?: string;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export interface components {
  schemas: {
    "AblationVariantCatalogItem": {
      ablation_axis: string;
      description: string;
      display_name: string;
      kept_components?: string[];
      removed_component: string;
      spec_version: string;
      state_applicable?: boolean;
      system_type: "aura" | "s1" | "s2" | "s3" | "s4" | "aura_no_update" | "aura_no_conflict_resolution" | "aura_no_state_planning";
    };
    "AnswerReviewImportRequest": {
      allow_synthetic_test?: boolean;
      judgments: components['schemas']["AnswerReviewJudgmentSchema"][];
    };
    "AnswerReviewImportResponse": {
      adjudicated_count: number;
      contains_synthetic_test_labels?: boolean;
      disagreement_count: number;
      disagreements_pending_adjudication_count: number;
      experiment_id: string;
      imported_count: number;
      pending_count: number;
      rubric_review_status: string;
      skipped_duplicates: number;
    };
    "AnswerReviewJudgmentSchema": {
      completeness?: "complete" | "partial" | "insufficient" | "na" | null;
      correct_abstention?: boolean | null;
      factually_grounded?: boolean | null;
      is_synthetic_test?: boolean;
      manifest_config_hash?: string | null;
      notes?: string;
      opaque_response_id: string;
      preference_adhered?: boolean | null;
      response_content_sha256: string;
      reviewed_at: string;
      reviewer_id: string;
      revision?: number;
      role?: "reviewer" | "adjudicator";
      rubric_version?: string;
      style_adherence?: "adhered" | "partially_adhered" | "violated" | "na" | null;
      verdict: "correct" | "partially_correct" | "incorrect" | "unscorable";
    };
    "AnswerReviewSummaryResponse": {
      adjudicated_count: number;
      agreement_count: number;
      contains_synthetic_test_labels?: boolean;
      disagreement_count: number;
      disagreements?: Record<string, unknown>[];
      disagreements_pending_adjudication_count: number;
      dual_reviewed_count: number;
      eligible_responses: number;
      experiment_id: string;
      judgments_history?: Record<string, unknown>[];
      pending_count: number;
      per_system?: Record<string, unknown>;
      rubric_review_status: string;
      rubric_version: string;
    };
    "ApiReadinessCheck": {
      required?: boolean;
      status?: "ok";
    };
    "AuthSessionResponse": {
      csrf_token: string;
      session_expires_at: string;
      session_idle_expires_at: string;
      user: components['schemas']["UserResponse"];
    };
    "Body_post_import_answer_reviews_file_api_evaluation_experiments__experiment_id__answer_reviews_import_file_post": {
      allow_synthetic_test?: boolean;
      file: string;
    };
    "Body_upload_document_api_documents_post": {
      file: string;
    };
    "CalculatorDiagnosticRequest": {
      expression: string;
    };
    "CalculatorDiagnosticResponse": {
      calculator: components['schemas']["CalculatorResult"];
      tool_record: components['schemas']["ToolExecutionRecord"];
    };
    "CalculatorResult": {
      error_code?: string | null;
      error_message?: string | null;
      expression: string;
      formatted_value?: string | null;
      precision_note?: string;
      value?: number | null;
    };
    "CaseRunInspectionResponse": {
      assistant_message_text?: string | null;
      case_run: components['schemas']["CaseRunItem"];
      dataset_version: string;
      evaluation_annotations?: Record<string, unknown> | null;
      is_truncated?: boolean;
      model_calls?: components['schemas']["CaseRunModelCallItem"][];
      split: "dev" | "validation" | "held_out_candidate";
      truncation_reason?: string | null;
      user_message_text?: string | null;
    };
    "CaseRunItem": {
      attempt_count?: number;
      case_id: string;
      conversation_id?: string | null;
      created_at: string;
      error_message?: string | null;
      eval_principal_user_id?: string | null;
      execution_order?: number | null;
      experiment_id: string;
      finished_at?: string | null;
      id: string;
      is_warmup?: boolean;
      primary_category?: string | null;
      repetition: number;
      results?: Record<string, unknown> | null;
      run_id?: string | null;
      started_at?: string | null;
      status: "pending" | "running" | "completed" | "failed" | "blocked" | "cancelled";
      system_type: "aura" | "s1" | "s2" | "s3" | "s4" | "aura_no_update" | "aura_no_conflict_resolution" | "aura_no_state_planning";
      turn_number: number;
    };
    "CaseRunModelCallItem": {
      accounting_complete?: boolean;
      attempt_number: number;
      completion_tokens?: number | null;
      done_reason?: string | null;
      duration_ms?: number | null;
      error_message?: string | null;
      id: string;
      model_name: string;
      prompt_tokens?: number | null;
      purpose: string;
      status: string;
      total_tokens?: number | null;
    };
    "ChatTurnAcceptedResponse": {
      attempt_count: number;
      conversation: components['schemas']["ConversationSummary"];
      idempotent_replay?: boolean;
      job_id?: string | null;
      last_event_seq?: number;
      run_id: string;
      run_status: "pending" | "running" | "completed" | "failed" | "cancelled";
      user_message: components['schemas']["MessageSummary"];
    };
    "ChatTurnCreateRequest": {
      content: string;
      conversation_id?: string | null;
      idempotency_key?: string | null;
      selected_document_ids?: string[];
      system_type?: "aura" | "s1" | "s2" | "s3" | "s4";
      task_id?: string | null;
      title?: string | null;
    };
    "ChatTurnSubmitRequest": {
      content: string;
      idempotency_key?: string | null;
      selected_document_ids?: string[];
      task_id?: string | null;
    };
    "ClearPreferencesResponse": {
      memory_embeddings_deleted: number;
      memory_generation: number;
      messages_marked_ineligible: number;
      preferences_cleared_at: string;
      run_snapshots_cleared: number;
      state_events_deleted: number;
      state_items_deleted: number;
    };
    "ConversationCreateRequest": {
      system_type?: "aura" | "s1" | "s2" | "s3" | "s4";
      title?: string | null;
    };
    "ConversationDetailResponse": {
      conversation: components['schemas']["ConversationSummary"];
      has_older_messages?: boolean;
      messages: components['schemas']["MessageSummary"][];
      newest_loaded_seq?: number | null;
      oldest_loaded_seq?: number | null;
      runs?: components['schemas']["ConversationRunSummary"][];
      total_messages?: number;
    };
    "ConversationRunSummary": {
      accounting_complete?: boolean;
      assistant_message_id?: string | null;
      attempt_count?: number;
      attempts?: components['schemas']["DiagnosticAttemptSummary"][];
      completion_tokens?: number | null;
      context_budget?: Record<string, unknown> | null;
      created_at: string;
      current_stage?: string | null;
      done_reason?: string | null;
      effective_state_snapshot?: Record<string, unknown> | null;
      error_code?: string | null;
      error_message?: string | null;
      finished_at?: string | null;
      is_truncated?: boolean;
      last_event_seq?: number;
      latency_ms?: number | null;
      model_digest?: string | null;
      model_name: string;
      plan_record?: Record<string, unknown> | null;
      prompt_bundle_version: string;
      prompt_tokens?: number | null;
      retrieval_result?: Record<string, unknown> | null;
      run_id: string;
      selected_document_ids?: string[];
      status: "pending" | "running" | "completed" | "failed" | "cancelled";
      system_type: string;
      task_id?: string | null;
      tool_results?: Record<string, unknown>[] | null;
      total_tokens?: number | null;
      user_message_id?: string | null;
    };
    "ConversationSummary": {
      archived_at: string | null;
      created_at: string;
      id: string;
      s4_profile_snapshot?: Record<string, unknown> | null;
      s4_profile_version_hash?: string | null;
      system_type: "aura" | "s1" | "s2" | "s3" | "s4";
      title: string | null;
      updated_at: string;
    };
    "CsrfBootstrapResponse": {
      csrf_token: string;
    };
    "DatabaseReadinessCheck": {
      connectivity: "ok" | "unavailable";
      current_revision?: string | null;
      detail: string;
      head_revision?: string | null;
      migrations: "up_to_date" | "pending" | "uninitialized" | "not_checked";
      pgvector: "ok" | "missing" | "not_checked";
      required?: boolean;
      status: "ok" | "degraded" | "unavailable";
    };
    "DatasetCaseSummary": {
      case_id: string;
      description: string;
      has_documents?: boolean;
      primary_category: string;
      scenario_family_id: string;
      split: "dev" | "validation" | "held_out_candidate";
      turn_count: number;
    };
    "DatasetCasesResponse": {
      cases: components['schemas']["DatasetCaseSummary"][];
      dataset_version: string;
      split: "dev" | "validation" | "held_out_candidate";
    };
    "DatasetCatalogEntry": {
      allowed_modes: ("development_smoke" | "validation" | "research")[];
      counts_by_category?: Record<string, number>;
      counts_by_split?: Record<string, number>;
      created_at?: string | null;
      dataset_version: string;
      human_reviewed: boolean;
      notes?: string;
      release_version?: string | null;
      review_status: string;
      status: string;
      turns_by_split?: Record<string, number>;
    };
    "DatasetCatalogResponse": {
      ablation_variants?: components['schemas']["AblationVariantCatalogItem"][];
      datasets: components['schemas']["DatasetCatalogEntry"][];
      default_generation_config?: Record<string, unknown>;
      default_model?: string;
      experiment_model?: string;
      prompt_bundle_version?: string;
      scorer_version?: string;
      smoke_max_cases?: number;
      supported_models?: string[];
    };
    "DeleteAccountRequest": {
      password: string;
    };
    "DeleteAccountResponse": {
      csrf_token: string;
      deleted?: boolean;
      deleted_user_id: string;
      deleted_username: string;
    };
    "DeleteConversationResponse": {
      conversation_id: string;
      deleted?: boolean;
      memory_embeddings_deleted: number;
      messages_deleted: number;
      persistent_state_items_unlinked: number;
      runs_deleted: number;
      scoped_state_items_deleted: number;
      tasks_deleted: number;
    };
    "DiagnosticAppliedOutcomeOut": {
      field_key: "answer_length" | "language" | "example_style" | "knowledge_level" | "current_goal" | "urgency";
      outcome: "applied" | "superseded" | "ignored" | "rejected";
      reason: string;
      reason_code: string;
      state_item_id?: string | null;
    };
    "DiagnosticAttemptSummary": {
      accounting_complete: boolean;
      attempt_number: number;
      completion_tokens?: number | null;
      done_reason?: string | null;
      error_code?: string | null;
      error_message?: string | null;
      finished_at?: string | null;
      id: string;
      is_retry: boolean;
      latency_ms?: number | null;
      model_digest?: string | null;
      model_name: string;
      ollama_eval_duration_ms?: number | null;
      ollama_load_duration_ms?: number | null;
      ollama_prompt_eval_duration_ms?: number | null;
      ollama_total_duration_ms?: number | null;
      partial_output_chars?: number;
      prompt_tokens?: number | null;
      purpose: string;
      queue_wait_ms?: number | null;
      schema_or_prompt_version?: string | null;
      started_at?: string | null;
      status: "completed" | "failed" | "timed_out" | "cancelled";
      token_source: "measured" | "unknown";
      total_tokens?: number | null;
      ttft_ms?: number | null;
    };
    "DiagnosticExtractionProposalOut": {
      classification: "explicit" | "inferred";
      confidence: number;
      field_key: "answer_length" | "language" | "example_style" | "knowledge_level" | "current_goal" | "urgency";
      reason: string;
      scope: "persistent" | "task" | "turn";
      source_span: string;
      span_end: number;
      span_start: number;
      value: string;
    };
    "DiagnosticExtractionRequest": {
      conversation_id?: string | null;
      has_prior_assistant_turn?: boolean | null;
      message_text: string;
      previous_turn_applied_preferences?: Record<string, string> | null;
      task_id?: string | null;
    };
    "DiagnosticExtractionResponse": {
      batch_outcomes?: components['schemas']["DiagnosticAppliedOutcomeOut"][];
      clarification_question?: string | null;
      conversation_id?: string | null;
      effective_state?: components['schemas']["StateOverviewResponse"] | null;
      method: "model" | "repaired_model" | "fallback" | "no_op";
      mode: "preview" | "apply";
      outcome: "proposed" | "no_op" | "clarification_needed" | "skipped";
      prompt_version: string;
      proposals?: components['schemas']["DiagnosticExtractionProposalOut"][];
      run?: components['schemas']["DiagnosticRunSummary"] | null;
      schema_version: string;
      skipped_reason?: string | null;
      source_message_id?: string | null;
      stage_trace?: components['schemas']["ExtractionStageTraceOut"] | null;
      state_capture_enabled: boolean;
      validation_warnings?: string[];
      would_skip_if_applied?: boolean;
    };
    "DiagnosticRunSummary": {
      accounting_complete: boolean;
      attempts?: components['schemas']["DiagnosticAttemptSummary"][];
      completion_tokens?: number | null;
      error_code?: string | null;
      error_message?: string | null;
      finished_at?: string | null;
      generation_config: Record<string, unknown>;
      latency_ms?: number | null;
      model_digest?: string | null;
      model_name: string;
      prompt_tokens?: number | null;
      queue_wait_ms?: number | null;
      reply_preview?: string | null;
      run_id: string;
      started_at?: string | null;
      status: "pending" | "running" | "completed" | "failed" | "cancelled";
      total_tokens?: number | null;
    };
    "DocumentAskRequest": {
      document_ids?: string[] | null;
      max_tokens?: number | null;
      min_similarity?: number | null;
      query: string;
      top_k?: number | null;
    };
    "DocumentAskResponse": {
      result: components['schemas']["DocumentDiagnosticAnswerResult"];
    };
    "DocumentChunkSourceResponse": {
      char_end?: number | null;
      char_start?: number | null;
      chunk_id: string;
      chunk_index: number;
      chunk_text: string;
      chunking_version?: string | null;
      document_id: string;
      document_title: string;
      embedding_model?: string | null;
      embedding_revision?: string | null;
      ingestion_version: number;
      line_end?: number | null;
      line_start?: number | null;
      mime_type: string;
      original_file_url: string;
      page_number?: number | null;
      page_numbering_note: string;
      printed_page_label?: string | null;
      section_title?: string | null;
      source_id: string;
      token_count?: number | null;
    };
    "DocumentDeleteResponse": {
      chunks_deleted: number;
      cleanup_error?: string | null;
      cleanup_status: "completed" | "pending_retry";
      deleted?: boolean;
      document_id: string;
      file_deleted: boolean;
      jobs_cancelled: number;
    };
    "DocumentDiagnosticAnswerResult": {
      answer: string;
      citation_granularity?: "answer_level";
      citation_repair_attempted?: boolean;
      citation_repair_succeeded?: boolean;
      cited_source_ids?: string[];
      completion_tokens?: number | null;
      failure_reason_code?: string | null;
      insufficient_evidence: boolean;
      invalid_citations_detected?: string[];
      latency_ms: number;
      model_name: string;
      prompt_tokens?: number | null;
      query: string;
      rag_outcome?: "answered_with_citations" | "no_relevant_evidence_retrieved" | "evidence_insufficient_for_question" | "citation_validation_failed" | "generation_failed" | null;
      rag_result: components['schemas']["DocumentRagResult"];
      run_id: string;
      tool_record: components['schemas']["ToolExecutionRecord"];
      total_tokens?: number | null;
    };
    "DocumentJobSummaryOut": {
      attempts: number;
      error_message?: string | null;
      finished_at?: string | null;
      job_id: string;
      max_attempts: number;
      stage?: string | null;
      started_at?: string | null;
      status: string;
    };
    "DocumentListResponse": {
      allowed_extensions: string[];
      documents: components['schemas']["DocumentResponse"][];
      max_upload_bytes: number;
      retrieval_config: components['schemas']["RetrievalConfig"];
    };
    "DocumentRagMatch": {
      chunk_id: string;
      chunk_index: number;
      chunking_version: string;
      cosine_distance: number;
      cosine_similarity: number;
      document_id: string;
      document_title: string;
      embedding_model: string;
      embedding_revision: string;
      excerpt: string;
      line_end?: number | null;
      line_start?: number | null;
      page_number?: number | null;
      printed_page_label?: string | null;
      section_title?: string | null;
      source_id: string;
      token_count: number;
    };
    "DocumentRagResult": {
      insufficient_evidence: boolean;
      insufficient_reason?: string | null;
      matches?: components['schemas']["DocumentRagMatch"][];
      query: string;
      retrieval_config: components['schemas']["RetrievalConfig"];
      selected_document_ids: string[];
      total_tokens_returned?: number;
    };
    "DocumentResponse": {
      active_version: number;
      chunk_count?: number | null;
      chunking_version?: string | null;
      content_hash: string;
      created_at: string;
      duplicate_of_document_id?: string | null;
      embedding_model?: string | null;
      embedding_revision?: string | null;
      error_message?: string | null;
      filename: string;
      has_custom_page_labels?: boolean;
      id: string;
      latest_job?: components['schemas']["DocumentJobSummaryOut"] | null;
      mime_type: string;
      page_count?: number | null;
      page_numbering_note?: string | null;
      preview_excerpt?: string | null;
      size_bytes: number;
      status: "uploading" | "processing" | "ready" | "failed" | "cancelled";
      target_version: number;
      updated_at: string;
    };
    "DocumentSearchRequest": {
      document_ids?: string[] | null;
      max_tokens?: number | null;
      min_similarity?: number | null;
      query: string;
      top_k?: number | null;
    };
    "DocumentSearchResponse": {
      rag_result: components['schemas']["DocumentRagResult"];
      tool_record: components['schemas']["ToolExecutionRecord"];
    };
    "EffectiveFieldValue": {
      confidence?: number | null;
      decision_reason: string;
      field_key: "answer_length" | "language" | "example_style" | "knowledge_level" | "current_goal" | "urgency";
      origin: "explicit" | "inferred" | "manual";
      overridden_persistent?: components['schemas']["OverriddenPersistentSummary"] | null;
      priority: number;
      revision: number;
      scope: "persistent" | "task" | "turn";
      value: string;
      winning_item_id: string;
    };
    "EmbeddingReadinessCheck": {
      chunking_version?: string;
      detail?: string;
      device?: string;
      dimension: number;
      model_name: string;
      required?: boolean;
      revision?: string | null;
      status: "not_checked" | "not_configured" | "ok" | "degraded" | "unavailable";
    };
    "EndTaskResponse": {
      expired_items_count: number;
      task: components['schemas']["TaskResponse"];
    };
    "EvaluationSourceResponse": {
      chunk_id: string;
      chunk_index: number;
      chunk_text: string;
      document_id: string;
      document_title: string;
      line_end?: number | null;
      line_start?: number | null;
      mime_type: string;
      page_number?: number | null;
      page_numbering_note: string;
      printed_page_label?: string | null;
      section_title?: string | null;
      source_id: string;
      token_count?: number | null;
    };
    "ExperimentCreateRequest": {
      case_ids?: string[] | null;
      dataset_release_version?: string | null;
      dataset_version?: string;
      execution_seed?: number;
      idempotency_key?: string | null;
      max_cases?: number | null;
      mode?: "development_smoke" | "validation" | "research";
      model_name?: string | null;
      name: string;
      num_ctx?: number | null;
      num_predict?: number | null;
      repetitions?: number;
      seed?: number | null;
      split?: "dev" | "validation" | "held_out_candidate";
      start_immediately?: boolean;
      systems?: ("aura" | "s1" | "s2" | "s3" | "s4" | "aura_no_update" | "aura_no_conflict_resolution" | "aura_no_state_planning")[];
      temperature?: number | null;
      warmup_enabled?: boolean;
    };
    "ExperimentDetailResponse": {
      active_execution?: Record<string, unknown> | null;
      cancellation_requested_at?: string | null;
      config_hash: string;
      coverage?: Record<string, number>;
      created_at: string;
      dataset_hash: string;
      dataset_release_version?: string | null;
      dataset_version: string;
      error_message?: string | null;
      execution_seed: number;
      finished_at?: string | null;
      generation_config?: Record<string, unknown>;
      id: string;
      idempotent_replay?: boolean;
      manifest?: Record<string, unknown> | null;
      mode: "development_smoke" | "validation" | "research";
      model_digest?: string | null;
      model_name: string;
      name: string;
      prompt_bundle_version: string;
      repetitions: number;
      split: "dev" | "validation" | "held_out_candidate";
      started_at?: string | null;
      status: "pending" | "running" | "completed" | "failed" | "cancelled";
      summary?: Record<string, unknown> | null;
      systems: ("aura" | "s1" | "s2" | "s3" | "s4" | "aura_no_update" | "aura_no_conflict_resolution" | "aura_no_state_planning")[];
      user_id: string;
      worker_warning?: string | null;
    };
    "ExperimentListResponse": {
      experiments: components['schemas']["ExperimentSummaryItem"][];
      total: number;
    };
    "ExperimentResultsPageResponse": {
      experiment_id: string;
      items: components['schemas']["CaseRunItem"][];
      limit: number;
      offset: number;
      total: number;
    };
    "ExperimentSummaryItem": {
      cancellation_requested_at?: string | null;
      config_hash: string;
      coverage?: Record<string, number>;
      created_at: string;
      dataset_hash: string;
      dataset_release_version?: string | null;
      dataset_version: string;
      error_message?: string | null;
      execution_seed: number;
      finished_at?: string | null;
      id: string;
      idempotent_replay?: boolean;
      mode: "development_smoke" | "validation" | "research";
      model_digest?: string | null;
      model_name: string;
      name: string;
      prompt_bundle_version: string;
      repetitions: number;
      split: "dev" | "validation" | "held_out_candidate";
      started_at?: string | null;
      status: "pending" | "running" | "completed" | "failed" | "cancelled";
      systems: ("aura" | "s1" | "s2" | "s3" | "s4" | "aura_no_update" | "aura_no_conflict_resolution" | "aura_no_state_planning")[];
      user_id: string;
    };
    "ExtractionStageTraceOut": {
      deterministic_corrections_applied?: string[];
      deterministic_fallback_used?: boolean;
      final_method: string;
      final_outcome: string;
      repair_attempted?: boolean;
      repair_succeeded?: boolean;
      validated_repaired_count?: number;
      validated_repaired_outcome?: string | null;
    };
    "ForgetPreferenceResponse": {
      deleted_items_count: number;
      field_key: "answer_length" | "language" | "example_style" | "knowledge_level" | "current_goal" | "urgency";
      forgotten?: boolean;
      key_generation: number;
      memory_generation: number;
      runs_scrubbed_count: number;
    };
    "HTTPValidationError": {
      detail?: components['schemas']["ValidationError"][];
    };
    "HealthChecks": {
      api?: "running";
      database?: "not_checked";
      ollama?: "not_checked";
    };
    "HealthResponse": {
      checks: components['schemas']["HealthChecks"];
      config: components['schemas']["HealthRuntimeConfig"];
      environment: string;
      liveness_only?: true;
      service: string;
      status?: "ok";
      timestamp: string;
      version: string;
    };
    "HealthRuntimeConfig": {
      active_model: string;
      default_model: string;
      experiment_model: string;
      ollama_base_url: string;
    };
    "InstalledModelMetadataResponse": {
      capabilities?: string[];
      context_length?: number | null;
      digest?: string | null;
      families?: string[];
      family?: string | null;
      format?: string | null;
      modified_at?: string | null;
      name: string;
      parameter_size?: string | null;
      quantization_level?: string | null;
      size_bytes?: number | null;
    };
    "LoginRequest": {
      password: string;
      username: string;
    };
    "LogoutResponse": {
      csrf_token: string;
      ok?: boolean;
    };
    "ManualPreferenceCreateRequest": {
      change_reason?: string;
      conversation_id?: string | null;
      expiry?: string | null;
      field_key: "answer_length" | "language" | "example_style" | "knowledge_level" | "current_goal" | "urgency";
      scope?: "persistent" | "task" | "turn";
      task_id?: string | null;
      turn_id?: string | null;
      value: string;
    };
    "ManualPreferenceUpdateRequest": {
      change_reason?: string;
      conversation_id?: string | null;
      expected_revision: number;
      scope?: "persistent" | "task" | "turn" | null;
      task_id?: string | null;
      turn_id?: string | null;
      value?: string | null;
    };
    "MessageSummary": {
      content: string;
      conversation_id: string;
      created_at: string;
      error_code?: string | null;
      error_message?: string | null;
      id: string;
      is_truncated?: boolean;
      role: "user" | "assistant" | "system" | "tool";
      run_id?: string | null;
      sequence_num: number;
      state_extraction_eligible: boolean;
      status: "completed" | "pending" | "error" | "cancelled";
    };
    "ModelConnectionTestRequest": {
      mode?: "complete" | "stream";
    };
    "ModelConnectionTestResponse": {
      label?: "Model connection test";
      reply: string;
      run: components['schemas']["DiagnosticRunSummary"];
    };
    "ModelStatusResponse": {
      active_model: string;
      chat_availability_detail: string;
      chat_ready?: boolean;
      detail: string;
      dev_model: string;
      dev_model_installed: boolean;
      experiment_model: string;
      experiment_model_installed: boolean;
      generation_verified: boolean;
      installed_models?: string[];
      last_diagnostic_run?: components['schemas']["DiagnosticRunSummary"] | null;
      last_probe_at: string;
      model_installed: boolean;
      model_metadata?: components['schemas']["InstalledModelMetadataResponse"] | null;
      ollama_base_url: string;
      service_reachable: boolean;
    };
    "OllamaReadinessCheck": {
      active_model: string;
      detail: string;
      model_installed?: boolean;
      reachable?: boolean;
      required?: boolean;
      status: "not_checked" | "not_configured" | "ok" | "degraded" | "unavailable";
    };
    "OverriddenPersistentSummary": {
      origin: "explicit" | "inferred" | "manual";
      revision: number;
      scope?: "persistent";
      state_item_id: string;
      value: string;
    };
    "ReadinessChecks": {
      api: components['schemas']["ApiReadinessCheck"];
      database: components['schemas']["DatabaseReadinessCheck"];
      embeddings: components['schemas']["EmbeddingReadinessCheck"];
      ollama: components['schemas']["OllamaReadinessCheck"];
      worker?: components['schemas']["WorkerReadinessCheck"];
    };
    "ReadinessResponse": {
      chat_availability_detail: string;
      chat_ready?: boolean;
      checks: components['schemas']["ReadinessChecks"];
      environment: string;
      service: string;
      status: "ready" | "not_ready";
      timestamp: string;
      version: string;
    };
    "RegisterRequest": {
      password: string;
      username: string;
    };
    "RetrievalConfig": {
      chunking_version: string;
      dedupe_by_message?: boolean;
      distance_operator?: "pgvector_<=>_cosine_distance";
      embedding_dimension: number;
      embedding_model: string;
      embedding_revision: string;
      max_tokens?: number;
      min_similarity?: number;
      namespace_policy?: "owner_and_system" | "owner_and_conversation";
      similarity_metric?: "cosine";
      top_k?: number;
    };
    "RunCancelResponse": {
      cancellation_requested: boolean;
      message: string;
      run_id: string;
      status: "pending" | "running" | "completed" | "failed" | "cancelled";
    };
    "RunSnapshotResponse": {
      accounting_complete?: boolean;
      assistant_message?: components['schemas']["MessageSummary"] | null;
      assistant_message_id?: string | null;
      attempt_count?: number;
      attempts?: components['schemas']["DiagnosticAttemptSummary"][];
      cancellation_requested?: boolean;
      completion_tokens?: number | null;
      context_budget?: Record<string, unknown> | null;
      conversation_id?: string | null;
      created_at: string;
      current_stage?: string | null;
      done_reason?: string | null;
      effective_state_snapshot?: Record<string, unknown> | null;
      error_code?: string | null;
      error_message?: string | null;
      extraction_result?: Record<string, unknown> | null;
      finished_at?: string | null;
      generation_config?: Record<string, unknown>;
      is_truncated?: boolean;
      last_event_seq?: number;
      latency_ms?: number | null;
      model_digest?: string | null;
      model_name: string;
      plan_record?: Record<string, unknown> | null;
      prompt_bundle_version: string;
      prompt_tokens?: number | null;
      queue_wait_ms?: number | null;
      retrieval_result?: Record<string, unknown> | null;
      run_id: string;
      selected_document_ids?: string[];
      started_at?: string | null;
      status: "pending" | "running" | "completed" | "failed" | "cancelled";
      system_type: string;
      task_id?: string | null;
      tool_results?: Record<string, unknown>[] | null;
      total_tokens?: number | null;
      user_message_id?: string | null;
    };
    "SettingsControlsResponse": {
      memory_generation: number;
      memory_retention_enabled: boolean;
      preferences_cleared_at: string | null;
      s4_profile_json: Record<string, unknown> | null;
      state_capture_enabled: boolean;
      user_id: string;
      username: string;
    };
    "SettingsControlsUpdateRequest": {
      memory_retention_enabled?: boolean | null;
      s4_profile_json?: Record<string, unknown> | null;
      state_capture_enabled?: boolean | null;
    };
    "StateEventResponse": {
      created_at: string;
      field_key?: string | null;
      id: string;
      memory_generation: number;
      new_value?: unknown | null;
      old_value?: unknown | null;
      operation: string;
      outcome: string;
      reason: string;
      reason_code?: string | null;
      request_id?: string | null;
      run_id?: string | null;
      source: string;
      state_item_id?: string | null;
    };
    "StateEventsPageResponse": {
      items: components['schemas']["StateEventResponse"][];
      limit: number;
      offset: number;
      total: number;
    };
    "StateItemResponse": {
      active_status: "active" | "overridden" | "superseded" | "expired" | "disabled" | "deleted";
      change_reason?: string | null;
      confidence?: number | null;
      conversation_id?: string | null;
      created_at: string;
      expiry?: string | null;
      field_key: "answer_length" | "language" | "example_style" | "knowledge_level" | "current_goal" | "urgency";
      id: string;
      key_generation: number;
      memory_generation: number;
      origin: "explicit" | "inferred" | "manual";
      overridden_by_scope?: "persistent" | "task" | "turn" | null;
      overridden_by_value?: string | null;
      priority: number;
      revision: number;
      scope: "persistent" | "task" | "turn";
      source_message_id?: string | null;
      source_sequence_num?: number | null;
      superseded_by_id?: string | null;
      task_id?: string | null;
      turn_id?: string | null;
      updated_at: string;
      user_id: string;
      value: string;
    };
    "StateOverviewResponse": {
      active_task?: components['schemas']["TaskResponse"] | null;
      items: components['schemas']["StateItemResponse"][];
      memory_generation: number;
      memory_retention_enabled: boolean;
      resolved: Record<string, components['schemas']["EffectiveFieldValue"]>;
      state_capture_enabled: boolean;
    };
    "TaskResponse": {
      conversation_id: string;
      created_at: string;
      ended_at?: string | null;
      goal: string;
      id: string;
      started_at: string;
      status: "active" | "completed" | "expired";
      updated_at: string;
      user_id: string;
    };
    "TaskStartRequest": {
      goal: string;
    };
    "ToolExecutionRecord": {
      duration_ms: number;
      error_code?: string | null;
      error_message?: string | null;
      result?: Record<string, unknown> | null;
      run_id?: string | null;
      source_references?: components['schemas']["ToolSourceReference"][];
      status: "success" | "error";
      tool_name: "calculator" | "document_rag";
      validated_arguments?: Record<string, unknown>;
    };
    "ToolSourceReference": {
      chunk_id?: string | null;
      chunk_index?: number | null;
      cosine_distance: number;
      cosine_similarity: number;
      document_id?: string | null;
      embedding_model: string;
      embedding_revision: string;
      excerpt: string;
      line_end?: number | null;
      line_start?: number | null;
      page_number?: number | null;
      printed_page_label?: string | null;
      section_title?: string | null;
      source_id: string;
      source_message_id?: string | null;
      source_type: "document" | "conversation_memory";
      title: string;
    };
    "UserResponse": {
      created_at: string;
      id: string;
      last_login_at: string | null;
      memory_generation: number;
      memory_retention_enabled: boolean;
      preferences_cleared_at: string | null;
      s4_profile_json: Record<string, unknown> | null;
      state_capture_enabled: boolean;
      updated_at: string;
      username: string;
    };
    "ValidationError": {
      ctx?: Record<string, unknown>;
      input?: unknown;
      loc: (string | number)[];
      msg: string;
      type: string;
    };
    "WorkerReadinessCheck": {
      active_workers?: number;
      detail?: string;
      oldest_queued_seconds?: number | null;
      queued_jobs?: number;
      required?: boolean;
      stale_queued_jobs?: number;
      status: "not_checked" | "not_configured" | "ok" | "degraded" | "unavailable";
    };
  };
}

export type ApiPath =
  | "/api/auth/csrf"
  | "/api/auth/login"
  | "/api/auth/logout"
  | "/api/auth/me"
  | "/api/auth/register"
  | "/api/chat/turns"
  | "/api/conversations"
  | "/api/conversations/{conversation_id}"
  | "/api/conversations/{conversation_id}/messages"
  | "/api/conversations/{conversation_id}/tasks"
  | "/api/documents"
  | "/api/documents/ask"
  | "/api/documents/search"
  | "/api/documents/{document_id}"
  | "/api/documents/{document_id}/cancel"
  | "/api/documents/{document_id}/chunks/{chunk_id}"
  | "/api/documents/{document_id}/file"
  | "/api/documents/{document_id}/retry"
  | "/api/evaluation/datasets"
  | "/api/evaluation/datasets/{dataset_version}/cases"
  | "/api/evaluation/experiments"
  | "/api/evaluation/experiments/{experiment_id}"
  | "/api/evaluation/experiments/{experiment_id}/answer-reviews"
  | "/api/evaluation/experiments/{experiment_id}/answer-reviews/import"
  | "/api/evaluation/experiments/{experiment_id}/answer-reviews/import-file"
  | "/api/evaluation/experiments/{experiment_id}/answer-reviews/packet"
  | "/api/evaluation/experiments/{experiment_id}/cancel"
  | "/api/evaluation/experiments/{experiment_id}/case-runs/{case_run_id}"
  | "/api/evaluation/experiments/{experiment_id}/case-runs/{case_run_id}/sources/{source_id}"
  | "/api/evaluation/experiments/{experiment_id}/export"
  | "/api/evaluation/experiments/{experiment_id}/export.csv"
  | "/api/evaluation/experiments/{experiment_id}/results"
  | "/api/evaluation/experiments/{experiment_id}/resume"
  | "/api/evaluation/experiments/{experiment_id}/start"
  | "/api/extraction/diagnostic/apply"
  | "/api/extraction/diagnostic/preview"
  | "/api/health"
  | "/api/health/ready"
  | "/api/models/status"
  | "/api/models/test"
  | "/api/models/test/stream"
  | "/api/runs/{run_id}"
  | "/api/runs/{run_id}/cancel"
  | "/api/runs/{run_id}/events"
  | "/api/runs/{run_id}/retry"
  | "/api/settings/account"
  | "/api/settings/controls"
  | "/api/settings/export"
  | "/api/settings/state"
  | "/api/state"
  | "/api/state/events"
  | "/api/state/key/{field_key}"
  | "/api/state/{state_item_id}"
  | "/api/tasks/{task_id}/end"
  | "/api/tools/calculator"
;
