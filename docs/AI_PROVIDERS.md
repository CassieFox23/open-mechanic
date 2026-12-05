# AI Provider Strategy

Last reviewed: 2026-12-04

open-mechanic implements two providers: Anthropic Claude (the default, through `ANTHROPIC_API_KEY`) and a local OpenAI-compatible server. The provider is always chosen explicitly, never detected from whichever key happens to be present.

## Current State

- `DiagnosticEngine` owns provider setup, structured output requests, response mapping, cache behavior, and disclaimer injection.
- Two providers are implemented: `anthropic` (default) and `local`. Select one with the `provider` argument or `OPEN_MECHANIC_AI_PROVIDER`; any other value raises a `ValueError` naming the valid ones.
- Both providers return a `DiagnosisAIOutput`, which the engine maps to the normalized `DiagnosisResult`.
- The application always injects the safety disclaimer; it is not taken from the model response.
- A declined, truncated or malformed answer gives the disclaimer-bearing fallback diagnosis, which is not cached.
- The cache key includes the provider and model, so switching either never serves an older answer.
- API and CLI callers should depend on `DiagnosticEngine` behavior instead of calling an LLM SDK directly.

### anthropic (default)

- Requested through `client.beta.messages.parse(..., output_format=DiagnosisAIOutput)` with server-side fallback (`fallbacks="default"`).
- Needs `ANTHROPIC_API_KEY`. `ANTHROPIC_MODEL` can override the default model.

### local

An OpenAI-compatible chat-completions server on your own machine or network, such as llama.cpp's `llama-server`, LM Studio or Ollama. No Anthropic client is built and no `ANTHROPIC_API_KEY` is needed.

| Variable | Required | Description |
|----------|----------|-------------|
| `OPEN_MECHANIC_AI_PROVIDER` | No | `anthropic` (default) or `local` |
| `OPEN_MECHANIC_LOCAL_URL` | Yes | Server base URL starting with `http://` or `https://`, for example `http://127.0.0.1:8080/v1` (a trailing slash is dropped) |
| `OPEN_MECHANIC_LOCAL_MODEL` | Yes | Model name the server expects; the `model` argument (`--model`) overrides it |
| `OPEN_MECHANIC_LOCAL_API_KEY` | No | Sent as `Authorization: Bearer <key>` when set |
| `OPEN_MECHANIC_LOCAL_TIMEOUT` | No | Request timeout in seconds, default `120`; must be a positive number |

Example with a `llama-server` on the same machine:

```bash
OPEN_MECHANIC_AI_PROVIDER=local
OPEN_MECHANIC_LOCAL_URL=http://127.0.0.1:8080/v1
OPEN_MECHANIC_LOCAL_MODEL=my-model
```

The engine POSTs to `{url}/chat/completions` using only the standard library. The server must support `response_format` with `json_schema`; the schema sent is the `DiagnosisAIOutput` schema without numeric and string-length keywords, with `additionalProperties: false` on every object. Pydantic still validates the reply. An unreachable server or HTTP error raises `DiagnosticError`; a reply that is not JSON, lacks `choices[0].message.content`, or fails validation gives the non-cached fallback diagnosis.

## Near-Term Direction

1. Keep Anthropic as the supported production provider.
2. Extract a provider protocol if a third backend is added.
3. Preserve the normalized `DiagnosisResult` shape across providers.
4. Require every provider path to include the safety disclaimer.
5. Keep provider tests mocked. CI must never require live API credentials.

## Candidate Future Providers

- OpenAI Responses API for cloud-hosted diagnosis.
- [x] Local OpenAI-compatible servers for offline experiments (implemented as `local`).
- Rule-based fallback for common DTCs when no API key is configured.

Provider selection stays explicit through environment variables or config, not auto-detected from whichever key happens to be present.
