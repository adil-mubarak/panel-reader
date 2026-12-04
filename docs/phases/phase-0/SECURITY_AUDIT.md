# Security Audit

**Run date:** 2026-12-04
**Mode:** Read-only review. No source or secret files were changed.

## Confirmed findings

| Severity | Finding and evidence | Proportionate follow-up |
|---|---|---|
| High | The Go API has no authentication/authorization layer and defaults to `:8080`, which listens on all interfaces. Routes include archive upload/deletion, frame changes, approvals, and training export. See `backend/cmd/server/main.go` and `backend/internal/app/app.go` router registration. | Default local use to loopback; require an access-control design before LAN or shared deployment. CORS is not authentication. |
| High | Uploads allow up to 1 GiB and use multipart parsing; the handler does not explicitly remove multipart temporary files on all exits. Repeated large uploads may exhaust temp storage. See `backend/internal/app/app.go` upload handler. | Ensure `MultipartForm.RemoveAll()` is called on every path or stream to managed temporary storage with cleanup. |
| High | Image import checks encoded size and reads dimensions, but does not enforce a total pixel/dimension limit before full decode. The structural detector decodes before downsampling. A small compressed image with extreme dimensions can exhaust memory/CPU. See `backend/internal/app/importers.go` and `detector.go`. | Set decoded width, height, and pixel-count limits before full decode; apply equivalent limits to AI preprocessing. |
| Medium | If PDF page-count inspection is missing or fails, the importer can render before the later page/output checks. A crafted PDF may consume disk and CPU before rejection. See `backend/internal/app/importers.go`. | Fail closed on unknown page counts or render incrementally with time/page/output-size limits. |
| Medium | The internal AI endpoint accepts caller-supplied paths and is unauthenticated within its reachable boundary. It correctly checks paths against allowed roots; Compose publishes it on loopback and mounts storage read-only. A local caller who can reach it can request inference for files under that root and consume provider quota/send data to a hosted provider. See `ai-service/app/main.py` and `compose.yaml`. | Keep it private to Go; add authentication or a stronger network boundary if other local processes/containers are untrusted. |

## Secrets review

The security agent found nonempty provider credential settings in the local `.env`; values were withheld and are not reproduced here. Git metadata confirms `.env` is ignored by `.gitignore` and is not in the Git index. This audit did not inspect or print values and did not examine remote Git history. Keep the file local; rotate credentials if they were ever shared or committed.

## Hardening opportunities (no specific vulnerable dependency confirmed)

- **Dependency reproducibility:** frontend package entries include floating `latest`; the Python inference SDK allows a range; the Python base image uses a floating tag. No vulnerability scan was run. Pin/lock resolution and scan dependencies as a separate maintenance task.
- **Container limits:** the AI image runs non-root and data/model mounts are read-only, but Compose does not declare CPU/memory limits or read-only root filesystem. Evaluate limits and writable temp paths.
- **Local overlay environment:** the base Compose file can still pass a configured Gemini key into the local-provider overlay container even though local inference does not need it; reduce unused secret exposure.
- **Host binding:** DevOps review found the Go API and Vite dev server bind beyond loopback by default. Confirm intended local-only boundary and bind accordingly.

## Scope limits

No dependency vulnerability scan, live endpoint penetration test, archive fuzzing, image decompression stress test, or external-provider request was run. Findings describe source/configuration paths, not exploit demonstrations. Security review remains read-only; remediations require explicit assignment and should be independently tested.
