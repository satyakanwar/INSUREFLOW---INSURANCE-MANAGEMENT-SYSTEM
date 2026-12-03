# ADR-016: Azure OpenAI and Azure Blob Storage for the help assistant

Status: Accepted (2026-12-02). Extends ADR-015.

## Context
InsureFlow runs on Azure. The team wants the assistant to use an Azure OpenAI model deployment, and to keep the help articles
in Azure Blob Storage so they can be updated without redeploying the service.

## Decision
- New generator adapter `AzureOpenAIGenerator` (OpenAI Python SDK, `AzureOpenAI` client, Chat Completions), configured by
  `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT` and `AZURE_OPENAI_API_VERSION`. Auth: `AZURE_OPENAI_API_KEY` if set,
  otherwise Microsoft Entra ID through `DefaultAzureCredential` (managed identity on Azure, `az login` locally).
- `ASSISTANT_PROVIDER=auto` now prefers Azure OpenAI, then Claude, then extractive. Every provider gets the same system prompt
  and passages and falls back to extractive on errors; an Azure content-filter block returns a polite decline.
- New article source `KNOWLEDGE_SOURCE=azure_blob`: every `*.md` blob under `KNOWLEDGE_PREFIX` in `KNOWLEDGE_CONTAINER`,
  reached by account URL + `DefaultAzureCredential` (as in document-service) or by a connection string. Articles are re-read on
  the same 5-minute schedule as plans; on a storage error the last good copy is kept. The bundled folder stays the source of
  truth in Git; `python -m assistant_service.knowledge_source upload` copies it to the container.

## Consequences
- With Azure OpenAI enabled, the question and the retrieved public help text go to the Azure OpenAI resource in your own
  subscription. No customer records are sent.
- Articles edited directly in Blob Storage drift from Git; prefer editing the repo files and re-running the upload command.
- Roles: "Cognitive Services OpenAI User" on the OpenAI resource (when not using a key); "Storage Blob Data Reader" for the
  service and "Storage Blob Data Contributor" for whoever runs the upload, on the storage account.
