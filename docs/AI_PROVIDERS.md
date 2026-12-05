# AI Provider Strategy

Last reviewed: 2026-12-04

open-mechanic implements three providers: Anthropic Claude (the default when a key is set, through `ANTHROPIC_API_KEY`), a local OpenAI-compatible server, and an offline rule-based lookup that sends nothing. Beyond the zero-config case below, the provider is chosen explicitly, never detected from whichever key happens to be present.

## Current State

- `DiagnosticEngine` owns provider setup, structured output requests, response mapping, cache behavior, and disclaimer injection.
- Three providers are implemented: `anthropic` (default when a key is set), `local` and `offline`. Select one with the `provider` argument or `OPEN_MECHANIC_AI_PROVIDER`; any other value raises a `ValueError` naming the valid ones.
- The model providers return a `DiagnosisAIOutput`, which the engine maps to the normalized `DiagnosisResult`; `offline` builds the `DiagnosisResult` directly.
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

### offline

Rule-based diagnosis from the offline DTC database. It never sends anything anywhere: no Anthropic client, no HTTP request, no prompt, no cache, and no settings.

- Zero-config rule: when neither the `provider` argument nor `OPEN_MECHANIC_AI_PROVIDER` is set and there is no `ANTHROPIC_API_KEY` (argument or environment), the engine resolves to `offline` instead of raising. This is the no-setup case, not a choice between keys: with a key present and no provider set, the default stays `anthropic`. An explicit `anthropic` without a key still raises.
- Set `OPEN_MECHANIC_AI_PROVIDER=offline` to stay offline even when a key is present.
- `DiagnosticEngine.provider` returns the resolved provider, and `sends_data` is `False` for `offline` and `True` for `anthropic` and `local`.
- Severity is the highest of the codes' database severities (info < warning < critical); a missing or unknown value counts as warning, and no codes gives info. It never reports `do_not_drive`, since fixed rules can't judge that. Urgency follows: critical is `immediate`, warning is `soon`, info is `monitor`.
- The summary lists the codes, the likely causes are the database descriptions, and the repair steps are the same cautious list every time. Cost is `0` to `0`, DIY is not feasible, and the disclaimer is always attached.
- It does not look at sensor data, the vehicle, or the code combination, and it does not estimate costs. Treat it as a lookup, not a diagnosis.

## Near-Term Direction

1. Keep Anthropic as the supported production provider.
2. Extract a provider protocol before adding another backend.
3. Preserve the normalized `DiagnosisResult` shape across providers.
4. Require every provider path to include the safety disclaimer.
5. Keep provider tests mocked. CI must never require live API credentials.

## Candidate Future Providers

- OpenAI Responses API for cloud-hosted diagnosis.
- [x] Local OpenAI-compatible servers for offline experiments (implemented as `local`).
- [x] Rule-based fallback for common DTCs when no API key is configured (implemented as `offline`).

Provider selection stays explicit through environment variables or config. The only automatic choice is `offline` when nothing is configured and no key exists; a key never switches the provider away from an explicit setting.
