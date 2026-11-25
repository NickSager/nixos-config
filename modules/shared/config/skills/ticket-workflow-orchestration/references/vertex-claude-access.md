# Checking and unblocking Claude on Vertex AI before a model card runs

Use before releasing any card that calls a hosted Claude model through Vertex AI, and when a model call fails with 403/404/429.

## Probe (user's gcloud login)

```sh
P=<project>; T=$(gcloud auth print-access-token)
curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
  "https://aiplatform.googleapis.com/v1/projects/$P/locations/global/publishers/anthropic/models/<model>:rawPredict" \
  -d '{"anthropic_version":"vertex-2023-10-16","max_tokens":300,"messages":[{"role":"user","content":"Reply with exactly: ok"}]}'
```

- Give `max_tokens` a few hundred: reasoning models spend tokens thinking, and a 5-token cap returns no text block.
- Regional hosts are `<region>-aiplatform.googleapis.com`; check `global` first.
- List the real model IDs instead of guessing names: `GET https://aiplatform.googleapis.com/v1beta1/publishers/anthropic/models?pageSize=200` with header `x-goog-user-project: <project>`.

## Reading the answer

| Answer | Meaning | Fix |
|---|---|---|
| 403 "data sharing" | Not enabled for that model at that location; it is per model version and per location | `POST .../v1beta1/projects/<p>/locations/<loc>/publishers/anthropic/models/<model>:setPublisherModelConfig` body `{"publisherModelConfig":{"loggingConfig":{},"dataSharingEnabledProvider":"ANTHROPIC"}}`; read back with `:fetchPublisherModelConfig`. Vertex AI admin is enough. Ask first: it is the user's sign-off on sharing data. The Model Garden Enable button does not set it. |
| 429 "quota exceeded" on one tiny request | The per-base-model limit is zero, not used up | Confirm: `gcloud alpha services quota list --service=aiplatform.googleapis.com --consumer=projects/<p> --filter=metric:global_online_prediction_requests_per_base_model --format=json`; a bucket with no `effectiveLimit` is zero. Only a Google-approved increase fixes it. |
| 404 on a `-fast` model name | Fast mode is not a model ID | Send `"speed":"fast"` in the body to the normal model (latest version only, global/us/eu). It uses its own quota bucket (`<base>-fast`), costs 2x per token, same model quality. |

## Quota increase

```sh
gcloud beta quotas preferences create --preference-id=<id> --service=aiplatform.googleapis.com --project=<p> \
  --quota-id=GlobalOnlinePredictionRequestsPerMinutePerProjectPerBaseModel \
  --dimensions=base_model=<base, e.g. anthropic-claude-fable> --preferred-value=<n> \
  --justification="<why>" --email=<user>
```

Needs `cloudquotas.quotas.update` (owner or Quota Administrator). Vertex AI admin is not enough. Read the IAM policy to name who can run it, and draft the ask for the user to send. Size it from the workload: sequential calls per run x runs in parallel, plus headroom; ~50/min covers dev plus a six-plan evaluation.

## Past usage

To answer "it worked before, why not now": query Cloud Monitoring `aiplatform.googleapis.com/publisher/online_serving/model_invocation_count` filtered on `resource.labels.publisher="anthropic"`, daily `ALIGN_SUM`, grouped by model, location and response code. No 429s in the old window means the limit changed since.

## Worker access

A cross-project grant of `roles/aiplatform.user` to the worker's service account is applied by hand, not by Terraform. Check with `gcloud projects get-iam-policy <p>` filtered on the account.

## When the model is blocked

Do not hold the build. Develop against a model that answers today (keep the model ID in configuration), add a final ticket step "swap to <target>, re-record test responses, re-run tests" that blocks on the named quota owner, and hold only the evaluation card until the swap, since scoring a stand-in says nothing about the target.
